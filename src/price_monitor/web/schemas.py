"""Response models for the JSON API (prices are strings to keep Decimal precision)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, PlainSerializer

from price_monitor.changes import round_change_pct

DisplayPercentage = Annotated[
    float, PlainSerializer(lambda value: float(round_change_pct(value)), return_type=float)
]


class ProductOut(BaseModel):
    id: int
    source: str
    external_id: str
    title: str
    url: str
    image_url: str | None
    category: str | None
    rating: int | None
    currency: str
    in_stock: bool
    price: str
    previous_price: str | None
    change_pct: DisplayPercentage | None
    observations: int
    first_seen_at: str
    last_seen_at: str


class HistoryPointOut(BaseModel):
    bucket_start: str
    scraped_at: str
    price: str
    previous_price: str | None
    change_abs: str | None
    change_pct: DisplayPercentage | None
    in_stock: bool


class ProductHistoryOut(BaseModel):
    product: ProductOut
    history: list[HistoryPointOut]


class ChangeOut(BaseModel):
    product_id: int
    title: str
    source: str
    url: str
    currency: str
    scraped_at: str
    old_price: str
    new_price: str
    change_abs: str
    change_pct: DisplayPercentage


class AlertOut(BaseModel):
    id: int
    product_id: int
    title: str
    source: str
    url: str
    currency: str
    created_at: str
    old_price: str
    new_price: str
    change_pct: DisplayPercentage
    threshold_pct: float
    notified: bool


class RunOut(BaseModel):
    id: int
    source: str
    status: str
    started_at: str
    finished_at: str | None
    items_scraped: int
    items_invalid: int
    history_rows_written: int
    price_changes: int
    alerts: int
    error: str | None
