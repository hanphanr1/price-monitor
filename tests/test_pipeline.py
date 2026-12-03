from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

from price_monitor.alerts import AlertService
from price_monitor.config import Settings
from price_monitor.pipeline import run_cycle
from price_monitor.scrapers.base import Scraper
from price_monitor.storage import Database
from tests.conftest import T0


class FakeScraper(Scraper):
    source = "demo"

    def __init__(self, settings: Settings, records: list[dict[str, Any]]) -> None:
        super().__init__(settings)
        self.records = records

    async def fetch_raw(self) -> list[dict[str, Any]]:
        return self.records


class BrokenScraper(Scraper):
    source = "books"

    async def fetch_raw(self) -> list[dict[str, Any]]:
        raise ConnectionError("site down")


def record(sku: str, price: str, at=T0, **extra: Any) -> dict[str, Any]:
    return {
        "external_id": sku,
        "title": f"Product {sku}",
        "url": f"http://127.0.0.1:8100/product/{sku}",
        "price": price,
        "currency": "USD",
        "in_stock": True,
        "scraped_at": at,
        **extra,
    }


async def test_cycle_is_idempotent_within_a_bucket(settings: Settings, db: Database) -> None:
    records = [record("A", "10.00"), record("B", "20.00")]
    first = await run_cycle(settings, db=db, scrapers=[FakeScraper(settings, records)])
    second = await run_cycle(settings, db=db, scrapers=[FakeScraper(settings, records)])
    assert first[0].history_rows_written == 2
    assert second[0].history_rows_written == 0
    assert db.count("products") == 2
    assert db.count("price_history") == 2
    assert db.count("scrape_runs") == 2  # runs themselves are always logged


async def test_price_drop_creates_alert_and_notifies_once(settings: Settings, db: Database) -> None:
    notifier = MagicMock()
    alerts = AlertService(settings.alert_drop_threshold_pct, [notifier])
    later = T0 + timedelta(minutes=5)

    await run_cycle(
        settings,
        db=db,
        scrapers=[FakeScraper(settings, [record("A", "100.00")])],
        alert_service=alerts,
    )
    drop = [record("A", "80.00", at=later), record("B", "5.00", at=later)]
    summary = (
        await run_cycle(
            settings, db=db, scrapers=[FakeScraper(settings, drop)], alert_service=alerts
        )
    )[0]
    # same bucket again: alert refreshed, not duplicated, and no second notification
    await run_cycle(settings, db=db, scrapers=[FakeScraper(settings, drop)], alert_service=alerts)

    assert summary.price_changes == 1
    assert summary.alerts == 1
    assert db.count("alerts") == 1
    alert = db.list_alerts()[0]
    assert alert["change_pct"] == pytest.approx(-20.0)
    assert alert["notified"] == 1
    notifier.send.assert_called_once()


async def test_small_drop_or_increase_does_not_alert(settings: Settings, db: Database) -> None:
    later = T0 + timedelta(minutes=5)
    await run_cycle(
        settings,
        db=db,
        scrapers=[FakeScraper(settings, [record("A", "100.00"), record("B", "100.00")])],
    )
    summary = (
        await run_cycle(
            settings,
            db=db,
            scrapers=[
                FakeScraper(
                    settings, [record("A", "95.00", at=later), record("B", "150.00", at=later)]
                )
            ],
        )
    )[0]
    assert summary.price_changes == 2
    assert summary.alerts == 0
    assert db.count("alerts") == 0


async def test_reverted_drop_in_same_bucket_removes_alert(settings: Settings, db: Database) -> None:
    later = T0 + timedelta(minutes=5)
    await run_cycle(settings, db=db, scrapers=[FakeScraper(settings, [record("A", "100.00")])])
    await run_cycle(
        settings, db=db, scrapers=[FakeScraper(settings, [record("A", "50.00", at=later)])]
    )
    assert db.count("alerts") == 1
    await run_cycle(
        settings, db=db, scrapers=[FakeScraper(settings, [record("A", "99.00", at=later)])]
    )
    assert db.count("alerts") == 0


async def test_invalid_records_are_counted_and_skipped(settings: Settings, db: Database) -> None:
    records = [record("A", "10.00"), record("B", "not a price"), record("", "3.00")]
    summary = (await run_cycle(settings, db=db, scrapers=[FakeScraper(settings, records)]))[0]
    assert summary.status == "success"
    assert summary.items_scraped == 1
    assert summary.items_invalid == 2
    assert db.list_runs()[0]["items_invalid"] == 2


async def test_failing_source_is_recorded_and_others_still_run(
    settings: Settings, db: Database
) -> None:
    summaries = await run_cycle(
        settings,
        db=db,
        scrapers=[BrokenScraper(settings), FakeScraper(settings, [record("A", "1.00")])],
    )
    assert [s.status for s in summaries] == ["failed", "success"]
    assert "site down" in (summaries[0].error or "")
    runs = {r["source"]: r for r in db.list_runs()}
    assert runs["books"]["status"] == "failed"
    assert db.count("products") == 1


async def test_backfill_reconciles_successor_alert(settings: Settings, db: Database) -> None:
    notifier = MagicMock()
    alerts = AlertService(settings.alert_drop_threshold_pct, [notifier])
    later = T0 + timedelta(minutes=15)

    async def scrape(price: str, at=T0) -> int:
        summaries = await run_cycle(
            settings,
            db=db,
            scrapers=[FakeScraper(settings, [record("A", price, at=at)])],
            alert_service=alerts,
        )
        return summaries[0].run_id

    await scrape("100.00")
    later_run = await scrape("80.00", later)
    original = db.list_alerts()[0]

    await scrape("125.00")
    refreshed = db.list_alerts()[0]
    assert refreshed["id"] == original["id"]
    assert refreshed["notified"] == 1
    assert refreshed["old_price"] == "125.00"
    assert refreshed["change_pct"] == -36.0

    await scrape("88.00")
    assert db.list_alerts() == []

    await scrape("100.00")
    await scrape("100.00")
    (backfilled,) = db.list_alerts()
    assert backfilled["old_price"] == "100.00"
    assert backfilled["new_price"] == "80.00"
    assert backfilled["bucket_start"] == later.isoformat()
    assert backfilled["notified"] == 1
    with db.connect() as conn:
        assert conn.execute("SELECT run_id FROM alerts").fetchone()[0] == later_run
    notifier.send.assert_called_once()


@pytest.mark.parametrize("backfill", [False, True])
async def test_alert_does_not_resend_after_recreation(
    settings: Settings, db: Database, backfill: bool
) -> None:
    notifier = MagicMock()
    alerts = AlertService(18, [notifier])
    later = T0 + timedelta(minutes=15)

    async def scrape(price: str, at=T0) -> None:
        await run_cycle(
            settings,
            db=db,
            scrapers=[FakeScraper(settings, [record("A", price, at=at)])],
            alert_service=alerts,
        )

    await scrape("100.00")
    await scrape("80.00", later)
    if backfill:
        await scrape("85.00", T0 + timedelta(minutes=5))
    else:
        await scrape("100.00", later)
    assert db.list_alerts() == []

    await scrape("69.00", later)

    (alert,) = db.list_alerts()
    assert alert["notified"] == 1
    notifier.send.assert_called_once()
