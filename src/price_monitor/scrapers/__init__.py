"""Scraper registry."""

from __future__ import annotations

from typing import Literal

from price_monitor.config import Settings
from price_monitor.scrapers.base import Scraper
from price_monitor.scrapers.books import BooksScraper
from price_monitor.scrapers.demo_shop import DemoShopScraper

SourceName = Literal["all", "books", "demo"]
SCRAPERS: dict[str, type[Scraper]] = {
    BooksScraper.source: BooksScraper,
    DemoShopScraper.source: DemoShopScraper,
}


def build_scrapers(settings: Settings, source: str = "all") -> list[Scraper]:
    """Instantiate the scrapers selected by ``source`` (``all``, ``books`` or ``demo``)."""
    if source == "all":
        return [cls(settings) for cls in SCRAPERS.values()]
    try:
        return [SCRAPERS[source](settings)]
    except KeyError:
        raise ValueError(
            f"unknown source {source!r}; choose from all, {', '.join(SCRAPERS)}"
        ) from None


__all__ = ["SCRAPERS", "BooksScraper", "DemoShopScraper", "Scraper", "SourceName", "build_scrapers"]
