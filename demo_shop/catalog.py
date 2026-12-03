"""Product catalogue and deterministic, time-dependent pricing for the demo shop.

Prices follow a *rolling random walk*: the log-price offset at time bucket ``b`` is the sum of the
last ``WALK_WINDOW`` pseudo-random steps, each seeded by ``(sku, step index)``. That makes prices

* fully deterministic for a given ``(sku, bucket)`` - tests and screenshots are reproducible,
* smoothly drifting from one bucket to the next (consecutive buckets share most steps),
* bounded around the base price (old steps fall out of the window, so it never runs away).

On top of that, short "flash sales" (10-30% off, lasting ``SALE_WINDOW_BUCKETS``) occur at random
so the monitor's price-drop alerts have something to catch.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

WALK_WINDOW = 24
WALK_STEP = 0.02  # max +/-2% log-price move per step
SALE_WINDOW_BUCKETS = 3
SALE_PROBABILITY = 0.12
STOCK_WINDOW_BUCKETS = 10
OUT_OF_STOCK_PROBABILITY = 0.08
CURRENCY = "USD"


@dataclass(frozen=True, slots=True)
class CatalogItem:
    sku: str
    title: str
    category: str
    base_price: Decimal
    description: str


def _item(sku: str, title: str, category: str, price: str, description: str) -> CatalogItem:
    return CatalogItem(sku, title, category, Decimal(price), description)


CATALOG: tuple[CatalogItem, ...] = (
    _item(
        "AUD-100", "Nimbus Wireless Earbuds", "Audio", "79.00", "Compact earbuds with 28h battery."
    ),
    _item(
        "AUD-101",
        "Halcyon Over-Ear Headphones",
        "Audio",
        "189.00",
        "Active noise cancelling, USB-C.",
    ),
    _item("AUD-102", "Pebble Bluetooth Speaker", "Audio", "49.90", "Splash-proof pocket speaker."),
    _item(
        "AUD-103",
        "Aria Studio Monitor Pair",
        "Audio",
        "329.00",
        "5-inch bi-amped nearfield monitors.",
    ),
    _item("AUD-104", "Echo Lane Soundbar", "Audio", "249.00", "Dolby Atmos soundbar with sub."),
    _item(
        "HOM-200",
        "Lumen Smart Bulb (4-pack)",
        "Smart Home",
        "54.99",
        "Tunable white + colour, Matter.",
    ),
    _item(
        "HOM-201", "Sentinel Video Doorbell", "Smart Home", "129.00", "2K HDR doorbell with chime."
    ),
    _item(
        "HOM-202",
        "Thermo One Smart Thermostat",
        "Smart Home",
        "199.00",
        "Learning thermostat, 3 sensors.",
    ),
    _item(
        "HOM-203", "Breeze Air Purifier", "Smart Home", "159.50", "HEPA-13 for rooms up to 40 m2."
    ),
    _item(
        "HOM-204", "Plug Mini Smart Socket", "Smart Home", "19.99", "Energy monitoring smart plug."
    ),
    _item("HOM-205", "Orbit Robot Vacuum", "Smart Home", "399.00", "LiDAR mapping, self-emptying."),
    _item(
        "WEA-300", "Pulse Fitness Band", "Wearables", "39.95", "Heart rate, SpO2, 14-day battery."
    ),
    _item(
        "WEA-301", "Vertex GPS Running Watch", "Wearables", "279.00", "Dual-band GPS, maps, music."
    ),
    _item("WEA-302", "Lumi Smart Ring", "Wearables", "299.00", "Sleep and recovery tracking ring."),
    _item(
        "WEA-303", "Trail Kids Smartwatch", "Wearables", "89.00", "LTE kids watch with SOS button."
    ),
    _item("ACC-400", "Volt 65W GaN Charger", "Accessories", "45.00", "3-port USB-C PD charger."),
    _item(
        "ACC-401", "Dock Pro USB-C Hub", "Accessories", "119.00", "12-in-1 dock, dual 4K output."
    ),
    _item(
        "ACC-402",
        "Slate Mechanical Keyboard",
        "Accessories",
        "139.00",
        "Hot-swap, gasket mount, 75%.",
    ),
    _item("ACC-403", "Glide Wireless Mouse", "Accessories", "69.00", "8K DPI ergonomic mouse."),
    _item("ACC-404", "Vault 2TB Portable SSD", "Accessories", "179.00", "USB 3.2 Gen 2x2, IP65."),
)

CATALOG_BY_SKU = {item.sku: item for item in CATALOG}
CATEGORIES = tuple(sorted({item.category for item in CATALOG}))


def _rng(*parts: object) -> random.Random:
    # str seeds are hashed with SHA-512 by `random`, so this is stable across processes/platforms.
    return random.Random(":".join(map(str, parts)))


def bucket_for(timestamp: float, bucket_seconds: int) -> int:
    return int(timestamp // bucket_seconds)


def walk_factor(sku: str, bucket: int) -> float:
    offset = sum(
        _rng(sku, "walk", step).uniform(-WALK_STEP, WALK_STEP)
        for step in range(bucket - WALK_WINDOW + 1, bucket + 1)
    )
    return math.exp(offset)


def sale_discount(sku: str, bucket: int) -> Decimal:
    """Fraction (0 or 0.10-0.30) knocked off during a flash sale window."""
    rng = _rng(sku, "sale", bucket // SALE_WINDOW_BUCKETS)
    if rng.random() < SALE_PROBABILITY:
        return Decimal(str(round(rng.uniform(0.10, 0.30), 2)))
    return Decimal("0")


def in_stock(sku: str, bucket: int) -> bool:
    return _rng(sku, "stock", bucket // STOCK_WINDOW_BUCKETS).random() >= OUT_OF_STOCK_PROBABILITY


def regular_price(item: CatalogItem, bucket: int) -> Decimal:
    value = item.base_price * Decimal(str(walk_factor(item.sku, bucket)))
    return max(Decimal("1.00"), value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def price_at(item: CatalogItem, bucket: int) -> Decimal:
    regular = regular_price(item, bucket)
    discounted = regular * (Decimal("1") - sale_discount(item.sku, bucket))
    return max(Decimal("1.00"), discounted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def product_payload(item: CatalogItem, bucket: int) -> dict[str, object]:
    price = price_at(item, bucket)
    regular = regular_price(item, bucket)
    discount = sale_discount(item.sku, bucket)
    return {
        "sku": item.sku,
        "title": item.title,
        "category": item.category,
        "description": item.description,
        "price": str(price),
        "regular_price": str(regular),
        "on_sale": discount > 0,
        "discount_pct": int(discount * 100),
        "currency": CURRENCY,
        "in_stock": in_stock(item.sku, bucket),
        "image": f"/img/{item.sku}.svg",
        "url": f"/product/{item.sku}",
    }


def now_bucket(bucket_seconds: int, at: float | None = None) -> int:
    return bucket_for(time.time() if at is None else at, bucket_seconds)
