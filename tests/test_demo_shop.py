from __future__ import annotations

import asyncio
import re
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from playwright.async_api import Browser, BrowserContext, Locator, Page

from demo_shop import catalog
from demo_shop.app import create_app
from price_monitor.config import Settings
from price_monitor.scrapers import DemoShopScraper


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(api_delay_ms=0, bucket_seconds=180))


def test_html_shell_contains_no_product_data(client: TestClient) -> None:
    """A plain HTTP scraper must not be able to see products or prices."""
    html = client.get("/").text
    assert 'id="product-grid"' in html
    assert not re.search(r"\d+\.\d{2}", html)
    assert not any(item.title in html for item in catalog.CATALOG)
    assert not any(item.sku in html for item in catalog.CATALOG)


def test_api_lists_products_with_pagination(client: TestClient) -> None:
    first = client.get("/api/products", params={"per_page": 8, "at": 1_700_000_000}).json()
    assert first["total"] == len(catalog.CATALOG) == 20
    assert len(first["items"]) == 8
    assert first["has_more"] is True
    last = client.get("/api/products", params={"page": 3, "per_page": 8}).json()
    assert len(last["items"]) == 4
    assert last["has_more"] is False
    item = first["items"][0]
    assert set(item) >= {"sku", "title", "price", "currency", "in_stock", "category", "url"}
    assert Decimal(item["price"]) > 0


def test_api_filters_by_category_and_404s(client: TestClient) -> None:
    data = client.get("/api/products", params={"category": "Audio", "per_page": 50}).json()
    assert data["total"] == 5
    assert {i["category"] for i in data["items"]} == {"Audio"}
    assert client.get("/api/products/NOPE").status_code == 404
    assert client.get("/product/NOPE").status_code == 404
    assert client.get("/api/products/AUD-100").json()["sku"] == "AUD-100"


def test_prices_are_deterministic_per_bucket(client: TestClient) -> None:
    at = 1_700_000_000
    a = client.get("/api/products", params={"at": at, "per_page": 50}).json()["items"]
    b = client.get("/api/products", params={"at": at + 30, "per_page": 50}).json()["items"]
    assert a == b  # same 3-minute bucket -> identical prices
    item = catalog.CATALOG[0]
    assert catalog.price_at(item, 123_456) == catalog.price_at(item, 123_456)


def test_prices_drift_over_time_but_stay_bounded() -> None:
    item = catalog.CATALOG_BY_SKU["HOM-202"]
    prices = [catalog.regular_price(item, b) for b in range(10_000, 10_200)]
    assert len(set(prices)) > 50  # it actually moves
    ratios = [p / item.base_price for p in prices]
    assert min(ratios) > Decimal("0.6")
    assert max(ratios) < Decimal("1.6")


def test_flash_sales_happen_with_10_to_30_percent_discounts() -> None:
    discounts = [
        catalog.sale_discount(item.sku, bucket)
        for item in catalog.CATALOG
        for bucket in range(0, 600, catalog.SALE_WINDOW_BUCKETS)
    ]
    sales = [d for d in discounts if d > 0]
    assert 0.05 < len(sales) / len(discounts) < 0.2
    assert all(Decimal("0.10") <= d <= Decimal("0.30") for d in sales)


def test_sale_price_is_below_regular_price() -> None:
    item = catalog.CATALOG[0]
    bucket = next(b for b in range(0, 10_000) if catalog.sale_discount(item.sku, b) > 0)
    payload = catalog.product_payload(item, bucket)
    assert payload["on_sale"] is True
    assert Decimal(payload["price"]) < Decimal(payload["regular_price"])


def test_robots_and_health(client: TestClient) -> None:
    assert "Allow: /" in client.get("/robots.txt").text
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/img/AUD-100.svg").headers["content-type"].startswith("image/svg+xml")


@pytest.mark.parametrize("path", ["/api/products", "/api/products/AUD-100"])
@pytest.mark.parametrize("at", ["nan", "inf", "-inf", "1e1000"])
def test_api_rejects_nonfinite_timestamps(client: TestClient, path: str, at: str) -> None:
    assert client.get(path, params={"at": at}).status_code == 422


@pytest.mark.parametrize("failure", ["navigation", "listing API", "pagination"])
@pytest.mark.parametrize(("status", "attempts"), [(404, 1), (408, 3), (425, 3), (429, 3), (501, 3)])
async def test_demo_scraper_only_retries_transient_statuses(
    settings: Settings, failure: str, status: int, attempts: int
) -> None:
    browser = MagicMock(spec=Browser)
    context = MagicMock(spec=BrowserContext)
    page = MagicMock(spec=Page)
    button = MagicMock(spec=Locator)
    browser.new_context.return_value = context
    context.new_page.return_value = page
    page.goto.return_value.status = status if failure == "navigation" else 200
    page.locator.return_value = button
    page.evaluate.return_value = []
    button.is_visible.return_value = failure == "pagination"
    button.get_attribute.return_value = None
    button.count.return_value = 0

    def response_event(code: int) -> MagicMock:
        event = MagicMock()
        response = asyncio.get_running_loop().create_future()
        response.set_result(MagicMock(status=code))
        event.__aenter__.return_value.value = response
        return event

    if failure == "pagination":
        page.expect_response.side_effect = [response_event(200), response_event(status)] * attempts
    else:
        page.expect_response.return_value = response_event(status)

    with pytest.raises((ConnectionError, RuntimeError), match=str(status)):
        await DemoShopScraper(settings, browser=browser).scrape()

    assert page.goto.await_count == attempts
    assert context.close.await_count == attempts
