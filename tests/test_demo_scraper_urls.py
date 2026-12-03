"""Stored demo-shop links: scraped via DEMO_SHOP_URL, stored via DEMO_SHOP_PUBLIC_URL (offline)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from price_monitor.config import Settings
from price_monitor.scrapers.demo_shop import build_records

AT = datetime(2026, 1, 1, tzinfo=UTC)
RAW: list[dict[str, Any]] = [
    {
        "external_id": "p1",
        "title": "Lamp",
        "href": "/product/p1?at=123",
        "price": "19.99",
        "currency": "EUR",
        "in_stock": True,
        "image": "/static/img/p1.svg",
        "category": " Home ",
    },
    {
        "external_id": "p2",
        "title": "Mug",
        "href": "",
        "price": "5.00",
        "currency": "EUR",
        "in_stock": False,
        "image": None,
        "category": "",
    },
]


def test_links_use_scrape_url_when_no_public_url(settings: Settings) -> None:
    settings.demo_shop_url = "http://demo-shop:8100"
    first, second = build_records(RAW, settings, AT)
    assert first["url"] == "http://demo-shop:8100/product/p1"
    assert first["image_url"] == "http://demo-shop:8100/static/img/p1.svg"
    assert first["category"] == "Home"
    assert first["scraped_at"] == AT
    assert second["url"] == ""
    assert second["image_url"] is None
    assert second["category"] is None


def test_public_url_rewrites_stored_product_and_image_links(settings: Settings) -> None:
    settings.demo_shop_url = "http://demo-shop:8100"
    settings.demo_shop_public_url = "http://127.0.0.1:8100/"
    first, _ = build_records(RAW, settings, AT)
    assert first["url"] == "http://127.0.0.1:8100/product/p1"
    assert first["image_url"] == "http://127.0.0.1:8100/static/img/p1.svg"


def test_blank_public_url_is_ignored(monkeypatch: Any) -> None:
    monkeypatch.setenv("DEMO_SHOP_PUBLIC_URL", "  ")
    s = Settings(_env_file=None, demo_shop_url="http://demo-shop:8100")  # type: ignore[call-arg]
    assert s.demo_shop_public_url is None
    first, _ = build_records(RAW, s, AT)
    assert first["url"] == "http://demo-shop:8100/product/p1"
