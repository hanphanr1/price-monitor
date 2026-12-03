from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from price_monitor.models import ProductSnapshot, parse_price

BASE = {
    "source": "books",
    "external_id": "a-book_1",
    "title": "A Book",
    "url": "https://books.toscrape.com/catalogue/a-book_1/index.html",
    "price": "£51.77",
    "currency": "gbp",
    "in_stock": True,
}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("£51.77", Decimal("51.77")),
        ("$1,299.00", Decimal("1299.00")),
        (" 9.5 ", Decimal("9.50")),
        (12, Decimal("12.00")),
        (19.999, Decimal("20.00")),
        (Decimal("3.141"), Decimal("3.14")),
        ("Â£51.77", Decimal("51.77")),  # mojibake from a mis-decoded page still parses
    ],
)
def test_parse_price_accepts_common_formats(raw: object, expected: Decimal) -> None:
    assert parse_price(raw) == expected


@pytest.mark.parametrize("raw", ["", "FREE", "10.00 - 12.00", None, True, float("nan")])
def test_parse_price_rejects_garbage(raw: object) -> None:
    with pytest.raises(ValueError, match="price"):
        parse_price(raw)


def test_snapshot_normalizes_fields() -> None:
    snap = ProductSnapshot(**BASE)
    assert snap.price == Decimal("51.77")
    assert snap.currency == "GBP"
    assert snap.scraped_at.tzinfo is not None


def test_snapshot_converts_timezones_to_utc() -> None:
    naive = ProductSnapshot(**BASE, scraped_at=datetime(2026, 1, 1, 12, 0))
    assert naive.scraped_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    plus2 = timezone(timedelta(hours=2))
    aware = ProductSnapshot(**BASE, scraped_at=datetime(2026, 1, 1, 14, 0, tzinfo=plus2))
    assert aware.scraped_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("price", "-4.00"),
        ("price", "0"),
        ("price", Decimal("1e30")),
        ("price", Decimal("NaN")),
        ("price", "£1,99"),
        ("title", "   "),
        ("url", "javascript:alert(1)"),
        ("currency", "pounds"),
        ("rating", 7),
        ("source", "Bad Source!"),
    ],
)
def test_snapshot_rejects_invalid_values(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        ProductSnapshot(**{**BASE, field: value})


def test_snapshot_is_immutable() -> None:
    snap = ProductSnapshot(**BASE)
    with pytest.raises(ValidationError):
        snap.price = Decimal("1")  # type: ignore[misc]
