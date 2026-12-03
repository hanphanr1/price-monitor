"""CSV exports of the current price list and the full price history."""

from __future__ import annotations

import csv
from typing import Any, TextIO

from price_monitor.changes import round_change_pct
from price_monitor.storage import Database

PRODUCT_COLUMNS = [
    "source",
    "external_id",
    "title",
    "category",
    "currency",
    "current_price",
    "previous_price",
    "change_pct",
    "in_stock",
    "observations",
    "first_seen_at",
    "last_seen_at",
    "url",
]
HISTORY_COLUMNS = [
    "source",
    "external_id",
    "title",
    "bucket_start",
    "scraped_at",
    "currency",
    "price",
    "previous_price",
    "change_abs",
    "change_pct",
    "in_stock",
]


_NUMERIC_COLUMNS = {
    "current_price",
    "previous_price",
    "price",
    "change_abs",
    "change_pct",
    "observations",
}


def _csv_row(columns: list[str], row: list[Any]) -> list[Any]:
    """Keep spreadsheet formulas in text columns inert, including in legacy rows."""
    return [
        "'" + value
        if column not in _NUMERIC_COLUMNS
        and isinstance(value, str)
        and value.startswith(("=", "+", "-", "@", "\t", "\r"))
        else value
        for column, value in zip(columns, row, strict=True)
    ]


def product_rows(db: Database) -> list[list[Any]]:
    rows = []
    for p in db.list_products(limit=100_000):
        rows.append(
            [
                p["source"],
                p["external_id"],
                p["title"],
                p["category"] or "",
                p["currency"],
                p["last_price"],
                p["prev_price"] or "",
                "" if p["change_pct"] is None else f"{round_change_pct(p['change_pct']):.2f}",
                "yes" if p["in_stock"] else "no",
                p["observations"],
                p["first_seen_at"],
                p["last_seen_at"],
                p["url"],
            ]
        )
    return rows


def export_products_csv(db: Database, out: TextIO) -> int:
    """Write one row per product (latest price + last change). Returns the row count."""
    writer = csv.writer(out)
    writer.writerow(PRODUCT_COLUMNS)
    rows = product_rows(db)
    writer.writerows(_csv_row(PRODUCT_COLUMNS, row) for row in rows)
    return len(rows)


def export_history_csv(db: Database, out: TextIO) -> int:
    """Write every stored price observation. Returns the row count."""
    writer = csv.writer(out)
    writer.writerow(HISTORY_COLUMNS)
    count = 0
    for p in db.list_products(limit=100_000):
        for h in db.price_history(p["id"]):
            row = [
                p["source"],
                p["external_id"],
                p["title"],
                h["bucket_start"],
                h["scraped_at"],
                p["currency"],
                h["price"],
                h["prev_price"] or "",
                h["change_abs"] or "",
                "" if h["change_pct"] is None else f"{round_change_pct(h['change_pct']):.2f}",
                "yes" if h["in_stock"] else "no",
            ]
            writer.writerow(_csv_row(HISTORY_COLUMNS, row))
            count += 1
    return count
