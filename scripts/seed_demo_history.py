"""Seed the database with meaningful price history for demos and screenshots.

This performs **real scrape cycles** through the normal pipeline (Playwright -> validation ->
SQLite -> change detection -> alerts). To get hours of history in a couple of minutes it uses the
demo shop's time-travel parameter (``?at=<unix ts>``): cycle *k* asks the shop for its prices
``k * step`` minutes ago and stamps the snapshots with that time. Prices are therefore exactly what
the demo shop would have shown at those moments. Books to Scrape is scraped once, for real, "now"
(its prices are static, so it gets a single observation).

Notifications are disabled while seeding (this is a backfill, not live data).

Usage:
    python scripts/seed_demo_history.py [--cycles 48] [--step-minutes 10] [--reset] [--no-books]
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import timedelta
from pathlib import Path

from playwright.async_api import async_playwright

from demo_shop.app import create_app as create_shop
from price_monitor.alerts import AlertService
from price_monitor.config import get_settings
from price_monitor.logging_setup import setup_logging
from price_monitor.models import utcnow
from price_monitor.pipeline import run_scraper
from price_monitor.scrapers import BooksScraper, DemoShopScraper
from price_monitor.storage import Database

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _servers import ensure_server


async def seed(cycles: int, step_minutes: int, books: bool) -> None:
    settings = get_settings()
    db = Database(settings.database_path)
    db.init_schema()
    alerts = AlertService(settings.alert_drop_threshold_pct, notifiers=[])  # no Telegram spam
    now = utcnow()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            executable_path=str(settings.chromium_executable)
            if settings.chromium_executable
            else None,
        )
        try:
            for k in range(cycles - 1, -1, -1):  # oldest first, so "previous price" is correct
                moment = now - timedelta(minutes=k * step_minutes)
                scraper = DemoShopScraper(
                    settings, at=moment.timestamp(), scraped_at=moment, browser=browser
                )
                summary = await run_scraper(db, scraper, settings=settings, alert_service=alerts)
                print(
                    f"  cycle {cycles - k:>3}/{cycles} @ {moment:%Y-%m-%d %H:%M} UTC: "
                    f"{summary.status}, {summary.items_scraped} items, "
                    f"{summary.price_changes} changes, {summary.alerts} alerts"
                )
        finally:
            await browser.close()

    if books:
        summary = await run_scraper(
            db, BooksScraper(settings), settings=settings, alert_service=alerts
        )
        print(f"  books.toscrape.com: {summary.status}, {summary.items_scraped} items")

    stats = db.stats()
    print(
        f"Done: {stats['products']} products, {stats['observations']} observations, "
        f"{stats['price_changes']} price changes, {stats['alerts']} alerts "
        f"-> {settings.database_path}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cycles", type=int, default=48, help="number of demo-shop cycles")
    parser.add_argument("--step-minutes", type=int, default=10, help="minutes between cycles")
    parser.add_argument("--reset", action="store_true", help="delete the database first")
    parser.add_argument(
        "--no-books", action="store_true", help="skip the books.toscrape.com scrape"
    )
    args = parser.parse_args()

    settings = get_settings()
    setup_logging("WARNING")
    logging.getLogger("price_monitor").setLevel(logging.WARNING)
    if args.step_minutes < settings.history_bucket_minutes:
        parser.error(
            "--step-minutes must be >= HISTORY_BUCKET_MINUTES so cycles land in new buckets"
        )
    if args.reset and settings.database_path.exists():
        for suffix in ("", "-wal", "-shm"):
            Path(str(settings.database_path) + suffix).unlink(missing_ok=True)
        print(f"Reset {settings.database_path}")

    shop = create_shop(
        api_delay_ms=settings.demo_shop_api_delay_ms,
        bucket_seconds=settings.demo_shop_price_bucket_seconds,
    )
    with ensure_server(settings.demo_shop_url, shop, name="demo-shop"):
        print(f"Seeding {args.cycles} cycles, {args.step_minutes} min apart...")
        asyncio.run(seed(args.cycles, args.step_minutes, books=not args.no_books))


if __name__ == "__main__":
    main()
