"""Playwright scraper for the self-hosted, JavaScript-rendered demo shop.

The shop's HTML is an empty shell; products appear only after client-side JS calls a (slow) JSON
API. A plain ``httpx`` GET therefore sees no prices, which is exactly why this source uses a real
headless browser. Pagination is a "Load more" button that we click until it disappears.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

from playwright.async_api import Browser, Page, Response, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from price_monitor.config import Settings
from price_monitor.models import utcnow
from price_monitor.reliability import is_retryable_status, with_retries
from price_monitor.scrapers.base import Scraper, resolve_listing_url

logger = logging.getLogger(__name__)

# Runs inside the page: read every rendered product card into plain JSON.
_EXTRACT_JS = """
() => Array.from(document.querySelectorAll('article.product-card')).map(card => {
  const price = card.querySelector('.price');
  const link = card.querySelector('.product-title a');
  const img = card.querySelector('img');
  const stock = card.querySelector('.stock');
  return {
    external_id: card.dataset.sku || '',
    title: link ? link.textContent.trim() : '',
    href: link ? link.getAttribute('href') : '',
    price: price ? (price.dataset.price || price.textContent.trim()) : '',
    currency: price ? (price.dataset.currency || '') : '',
    in_stock: stock ? stock.classList.contains('in') : false,
    image: img ? img.getAttribute('src') : null,
    category: (card.querySelector('.category') || {}).textContent || null,
  };
})
"""


def build_records(
    raw: list[dict[str, Any]], settings: Settings, scraped_at: datetime
) -> list[dict[str, Any]]:
    """Turn extracted cards into records. Links use ``demo_shop_public_url`` when set."""
    base = (settings.demo_shop_public_url or settings.demo_shop_url).rstrip("/") + "/"
    return [
        {
            "external_id": item["external_id"],
            "title": item["title"],
            "url": resolve_listing_url(base, item["href"].split("?")[0])
            if item.get("href")
            else "",
            "price": item["price"],
            "currency": item["currency"],
            "in_stock": item["in_stock"],
            "image_url": resolve_listing_url(base, item["image"]) if item.get("image") else None,
            "category": (item.get("category") or "").strip() or None,
            "scraped_at": scraped_at,
        }
        for item in raw
    ]


def _is_listing_response(response: Response) -> bool:
    return urlsplit(response.url).path == "/api/products"


def _raise_for_status(status: int) -> None:
    if status >= 400:
        error = ConnectionError if is_retryable_status(status) else RuntimeError
        raise error(f"demo shop returned {status}")


class DemoShopScraper(Scraper):
    """Scrapes the demo shop listing with headless Chromium."""

    source = "demo"

    def __init__(
        self,
        settings: Settings,
        *,
        at: float | None = None,
        scraped_at: datetime | None = None,
        browser: Browser | None = None,
    ) -> None:
        """``at``/``scraped_at`` enable deterministic "time travel" (used by the seed script).

        Pass an already-launched ``browser`` to reuse it across many scrapes.
        """
        super().__init__(settings)
        self._at = at
        self._scraped_at = scraped_at
        self._browser = browser

    @property
    def start_url(self) -> str:
        base = self.settings.demo_shop_url + "/"
        return base + ("?" + urlencode({"at": self._at}) if self._at is not None else "")

    async def fetch_raw(self) -> list[dict[str, Any]]:
        s = self.settings
        if self._browser is not None:
            return await self._scrape_with_retries(self._browser)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=True,
                executable_path=str(s.chromium_executable) if s.chromium_executable else None,
            )
            try:
                return await self._scrape_with_retries(browser)
            finally:
                await browser.close()

    async def _scrape_with_retries(self, browser: Browser) -> list[dict[str, Any]]:
        s = self.settings

        async def attempt() -> list[dict[str, Any]]:
            return await self._scrape_once(browser)

        return await with_retries(
            attempt,
            attempts=s.http_max_retries,
            backoff_base=s.retry_backoff_base_seconds,
            backoff_max=s.retry_backoff_max_seconds,
            retry_on=(PlaywrightTimeoutError, ConnectionError),
        )

    async def _scrape_once(self, browser: Browser) -> list[dict[str, Any]]:
        s = self.settings
        context = await browser.new_context(user_agent=s.user_agent, java_script_enabled=True)
        try:
            context.set_default_timeout(s.browser_timeout_seconds * 1000)
            page = await context.new_page()
            # Don't download images/fonts: we only need the DOM. Cheaper and politer.
            await page.route(
                "**/*",
                lambda route: (
                    route.abort()
                    if route.request.resource_type in {"image", "font", "media"}
                    else route.continue_()
                ),
            )
            async with page.expect_response(_is_listing_response) as listing:
                response = await page.goto(self.start_url, wait_until="domcontentloaded")
                if response is None:
                    raise ConnectionError("demo shop returned no response")
                _raise_for_status(response.status)
            _raise_for_status((await listing.value).status)
            await self._load_all(page)
            raw: list[dict[str, Any]] = await page.evaluate(_EXTRACT_JS)
        finally:
            await context.close()

        return build_records(raw, s, self._scraped_at or utcnow())

    async def _load_all(self, page: Page) -> None:
        """Wait for the first batch, then click "Load more" until every page is rendered."""
        await page.wait_for_selector("#product-grid[data-loading='false'] article.product-card")
        for _ in range(50):  # hard upper bound - never loop forever on a broken page
            button = page.locator("#load-more")
            if not await button.is_visible():
                break
            count = await page.locator("article.product-card").count()
            if self.settings.demo_delay_seconds:
                await asyncio.sleep(self.settings.demo_delay_seconds)  # polite pacing
            async with page.expect_response(_is_listing_response) as listing:
                await button.click()
            _raise_for_status((await listing.value).status)
            await page.wait_for_function(
                "([n]) => document.querySelector('#product-grid').dataset.loading === 'false'"
                " && document.querySelectorAll('article.product-card').length > n",
                arg=[count],
            )
        total = await page.locator("#product-grid").get_attribute("data-total")
        rendered = await page.locator("article.product-card").count()
        if total is not None and int(total) != rendered:
            logger.warning("[demo] rendered %d cards but shop reports %s", rendered, total)
