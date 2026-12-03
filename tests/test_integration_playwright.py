"""End-to-end: real headless Chromium against the real demo shop on a random local port.

Runs by default when Chromium is available. Missing Chromium fails CI and skips locally.
Deselect with ``-m "not integration"`` (``make test-fast``).
"""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

import httpx
import pytest
import uvicorn

from demo_shop import catalog
from demo_shop.app import create_app
from price_monitor.config import Settings
from price_monitor.pipeline import run_cycle
from price_monitor.scrapers import DemoShopScraper
from price_monitor.storage import Database

pytestmark = pytest.mark.integration

AT = 1_700_000_000.0  # fixed timestamp -> deterministic prices


@contextmanager
def _running_shop(startup_timeout: float = 10) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        config = uvicorn.Config(
            create_app(api_delay_ms=300, bucket_seconds=180),
            host=host,
            port=port,
            log_level="warning",
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + startup_timeout
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("demo shop did not start")
            yield f"http://{host}:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.fixture(scope="module")
def shop_url() -> Iterator[str]:
    with _running_shop() as url:
        yield url


def test_shop_fixture_fails_when_prebound_server_does_not_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handed_off: list[socket.socket] = []
    bound_address: list[tuple[str, int]] = []

    def failed_run(server: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        if sockets:
            handed_off.extend(sockets)
            bound_address.append(sockets[0].getsockname())

    monkeypatch.setattr(uvicorn.Server, "run", failed_run)

    with (
        pytest.raises(RuntimeError, match="demo shop did not start"),
        _running_shop(startup_timeout=0),
    ):
        pytest.fail("fixture yielded a URL before startup")

    (sock,) = handed_off
    [(host, port)] = bound_address
    assert host == "127.0.0.1"
    assert port > 0
    assert sock.fileno() == -1


@pytest.fixture(scope="module")
def chromium_available() -> None:
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:
        if os.environ.get("CI") == "true":
            raise
        pytest.skip(f"Chromium not available: {exc}")


def test_plain_http_sees_no_prices(shop_url: str) -> None:
    html = httpx.get(shop_url + "/").text
    assert "product-card" not in html
    assert catalog.CATALOG[0].title not in html


async def test_playwright_scraper_renders_all_products(
    shop_url: str, settings: Settings, chromium_available: None
) -> None:
    settings = settings.model_copy(update={"demo_shop_url": shop_url})
    result = await DemoShopScraper(settings, at=AT).scrape()
    assert result.invalid == 0
    assert len(result.snapshots) == len(catalog.CATALOG)  # "Load more" was clicked through
    bucket = catalog.bucket_for(AT, 180)
    for snap in result.snapshots:
        item = catalog.CATALOG_BY_SKU[snap.external_id]
        assert snap.price == catalog.price_at(item, bucket)
        assert snap.currency == "USD"
        assert snap.url == f"{shop_url}/product/{item.sku}"
        assert snap.price > Decimal(0)


async def test_full_cycle_against_demo_shop(
    shop_url: str, settings: Settings, chromium_available: None
) -> None:
    settings = settings.model_copy(update={"demo_shop_url": shop_url})
    db = Database(settings.database_path)
    summaries = await run_cycle(settings, "demo", db=db)
    assert summaries[0].status == "success"
    assert db.count("products") == len(catalog.CATALOG)
