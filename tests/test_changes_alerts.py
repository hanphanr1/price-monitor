from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from price_monitor.alerts import AlertMessage, AlertService, should_alert
from price_monitor.changes import bucket_start, compute_change


def test_compute_change_abs_and_pct() -> None:
    change = compute_change(Decimal("80.00"), Decimal("60.00"))
    assert change is not None
    assert change.change_abs == Decimal("-20.00")
    assert change.change_pct == Decimal("-25.00")
    assert change.is_drop


def test_compute_change_keeps_pct_precision_and_handles_increase() -> None:
    change = compute_change(Decimal("3.00"), Decimal("4.00"))
    assert change is not None
    assert change.change_pct == Decimal("100") / Decimal("3")
    assert not change.is_drop


@pytest.mark.parametrize("old", [None, Decimal("0")])
def test_compute_change_without_valid_previous_price(old: Decimal | None) -> None:
    assert compute_change(old, Decimal("5.00")) is None


def test_bucket_start_is_epoch_aligned() -> None:
    moment = datetime(2026, 1, 1, 12, 7, 59, tzinfo=UTC)
    assert bucket_start(moment, 5) == datetime(2026, 1, 1, 12, 5, tzinfo=UTC)
    assert bucket_start(moment, 60) == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert bucket_start(datetime(2026, 1, 1, 12, 5), 5) == datetime(2026, 1, 1, 12, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    ("old", "new", "threshold", "expected"),
    [
        ("100.00", "85.00", 10, True),  # -15% vs 10% -> alert
        ("100.00", "90.00", 10, True),  # exactly the threshold -> alert ("at least")
        ("1000.00", "900.01", 10, False),  # -9.999% would display as -10.00%
        ("100.00", "90.01", 10, False),  # -9.99% -> no alert
        ("100.00", "95.00", 10, False),
        ("100.00", "130.00", 10, False),  # increases never alert
        ("100.00", "100.00", 10, False),
        ("100.00", "75.00", 30, False),  # threshold is configurable
    ],
)
def test_alert_threshold(old: str, new: str, threshold: float, expected: bool) -> None:
    change = compute_change(Decimal(old), Decimal(new))
    assert should_alert(change, threshold) is expected


def test_should_alert_ignores_first_observation() -> None:
    assert should_alert(None, 10) is False


def _message() -> AlertMessage:
    change = compute_change(Decimal("100.00"), Decimal("70.00"))
    assert change is not None
    return AlertMessage("Widget", "demo", "http://127.0.0.1:8100/product/X", "USD", change, 10)


def test_alert_message_rendering() -> None:
    text = _message().render()
    assert "-30.00%" in text
    assert "100.00 -> 70.00 USD" in text
    assert "Widget" in text


def test_alert_service_isolates_notifier_failures(caplog: pytest.LogCaptureFixture) -> None:
    broken = MagicMock()
    broken.send.side_effect = RuntimeError("network down")
    working = MagicMock()
    service = AlertService(10, [broken, working])
    assert service.notify(_message()) is True
    working.send.assert_called_once()
    assert "network down" in caplog.text


def test_alert_service_without_notifiers_only_logs(caplog: pytest.LogCaptureFixture) -> None:
    assert AlertService(10).notify(_message()) is False
    assert "ALERT" in caplog.text
