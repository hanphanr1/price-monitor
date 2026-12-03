"""Static-HTML scraper for https://books.toscrape.com (httpx + selectolax)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from price_monitor.models import utcnow
from price_monitor.reliability import RateLimiter, RobotsPolicy, fetch_text
from price_monitor.scrapers.base import Scraper, resolve_listing_url

logger = logging.getLogger(__name__)

RATING_WORDS = {"Zero": 0, "One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}


def _text(node: Node | None) -> str:
    return node.text(strip=True) if node is not None else ""


def _external_id_from_href(href: str) -> str:
    """``a-light-in-the-attic_1000/index.html`` -> ``a-light-in-the-attic_1000``."""
    parts = [p for p in href.split("/") if p and p not in {"..", ".", "index.html", "catalogue"}]
    return parts[-1] if parts else ""


def parse_listing(
    html: str, page_url: str, *, scraped_at: datetime | None = None
) -> list[dict[str, Any]]:
    """Extract raw product dicts from a catalogue listing page.

    Missing fields are left empty/``None`` on purpose: validation happens later in
    :meth:`Scraper.validate`, which logs and skips bad records.
    """
    tree = HTMLParser(html)
    scraped_at = scraped_at or utcnow()
    records: list[dict[str, Any]] = []
    for pod in tree.css("article.product_pod"):
        link = pod.css_first("h3 a")
        href = link.attributes.get("href", "") if link is not None else ""
        title = (link.attributes.get("title") or _text(link)) if link is not None else ""
        rating_node = pod.css_first("p.star-rating")
        rating = None
        if rating_node is not None:
            classes = (rating_node.attributes.get("class") or "").split()
            rating = next((RATING_WORDS[c] for c in classes if c in RATING_WORDS), None)
        availability = _text(pod.css_first("p.availability")).lower()
        img = pod.css_first("img")
        img_src = img.attributes.get("src") if img is not None else None
        records.append(
            {
                "external_id": _external_id_from_href(href) if href else "",
                "title": title or "",
                "url": resolve_listing_url(page_url, href) if href else "",
                "price": _text(pod.css_first("p.price_color")),
                "currency": "GBP",
                "in_stock": "in stock" in availability and "out of stock" not in availability,
                "rating": rating,
                "image_url": resolve_listing_url(page_url, img_src) if img_src else None,
                "scraped_at": scraped_at,
            }
        )
    return records


class BooksScraper(Scraper):
    """Scrapes the first ``BOOKS_PAGES`` catalogue pages concurrently but politely."""

    source = "books"

    def page_url(self, page: int) -> str:
        return f"{self.settings.books_base_url}/catalogue/page-{page}.html"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"User-Agent": self.settings.user_agent, "Accept": "text/html"},
            timeout=httpx.Timeout(self.settings.http_timeout_seconds),
            follow_redirects=True,
        )

    async def fetch_raw(self) -> list[dict[str, Any]]:
        s = self.settings
        limiter = RateLimiter(s.books_concurrency, s.books_delay_seconds)
        async with self._client() as client:
            robots = RobotsPolicy(client, s.user_agent, enabled=s.respect_robots_txt)

            async def one_page(page: int) -> list[dict[str, Any]]:
                url = self.page_url(page)
                if not await robots.allowed(url):
                    logger.warning("[books] robots.txt disallows %s; skipping", url)
                    return []
                html = await fetch_text(
                    client,
                    url,
                    limiter=limiter,
                    attempts=s.http_max_retries,
                    backoff_base=s.retry_backoff_base_seconds,
                    backoff_max=s.retry_backoff_max_seconds,
                )
                return parse_listing(html, url)

            pages = await asyncio.gather(
                *(one_page(p) for p in range(1, s.books_pages + 1)), return_exceptions=True
            )
        records: list[dict[str, Any]] = []
        errors: list[BaseException] = []
        for page_no, page in enumerate(pages, start=1):
            if isinstance(page, BaseException):
                logger.error("[books] page %d failed: %s", page_no, page)
                errors.append(page)
            else:
                records.extend(page)
        if errors and not records:
            raise errors[0]  # total failure -> the run is marked as failed
        return records
