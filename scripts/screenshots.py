"""Capture README screenshots of the dashboard (and the demo shop) with headless Playwright.

Starts temporary loopback servers if the dashboard / demo shop are not already running.
Run ``scripts/seed_demo_history.py`` first so charts have data.

Usage:
    python scripts/screenshots.py [--out docs/screenshots] [--scale 1.5]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx
from playwright.sync_api import Page, sync_playwright

from demo_shop.app import create_app as create_shop
from price_monitor.config import get_settings
from price_monitor.web import create_app as create_dashboard

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _servers import ensure_server


def pick_showcase_product(base: str) -> int:
    """The demo product with the most price movement makes the best chart."""
    changes = httpx.get(f"{base}/api/changes", params={"source": "demo", "limit": 1000}).json()
    if not changes:
        products = httpx.get(f"{base}/api/products").json()
        return int(products[0]["id"])
    counts: dict[int, int] = {}
    for c in changes:
        counts[c["product_id"]] = counts.get(c["product_id"], 0) + 1
    alerts = {a["product_id"] for a in httpx.get(f"{base}/api/alerts").json()}
    return max(counts, key=lambda pid: (pid in alerts, counts[pid]))


def shoot(
    page: Page, url: str, path: Path, *, full_page: bool = False, wait: str | None = None
) -> None:
    page.goto(url, wait_until="networkidle")
    if wait:
        page.wait_for_selector(wait)
    page.wait_for_timeout(300)
    page.screenshot(path=str(path), full_page=full_page)
    print(f"  saved {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("docs/screenshots"))
    parser.add_argument("--scale", type=float, default=1.5, help="device scale factor")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    dash_url = f"http://{settings.dashboard_host}:{settings.dashboard_port}"
    shop = create_shop(api_delay_ms=300, bucket_seconds=settings.demo_shop_price_bucket_seconds)

    with (
        ensure_server(dash_url, create_dashboard(settings), name="dashboard"),
        ensure_server(settings.demo_shop_url, shop, name="demo-shop"),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(
            headless=True,
            executable_path=str(settings.chromium_executable)
            if settings.chromium_executable
            else None,
        )
        page = browser.new_page(
            viewport={"width": 1440, "height": 900}, device_scale_factor=args.scale
        )
        product_id = pick_showcase_product(dash_url)
        shoot(page, f"{dash_url}/", args.out / "overview.png", full_page=True)
        shoot(
            page,
            f"{dash_url}/products/{product_id}",
            args.out / "product_detail.png",
            wait="#price-chart",
        )
        shoot(page, f"{dash_url}/changes", args.out / "price_changes.png")
        shoot(page, f"{dash_url}/alerts", args.out / "alerts.png")
        shoot(page, f"{dash_url}/products?source=demo", args.out / "products.png")
        shoot(
            page,
            f"{settings.demo_shop_url}/",
            args.out / "demo_shop.png",
            wait="#product-grid[data-loading='false'] article.product-card",
        )
        browser.close()


if __name__ == "__main__":
    main()
