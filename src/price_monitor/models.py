"""Pydantic models shared across scrapers, storage and the dashboard."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

logger = logging.getLogger(__name__)

_TWO_PLACES = Decimal("0.01")
_NUMBER_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_GROUPED_INTEGER_RE = re.compile(r"\d{1,3}(?:,\d{3})+")


def utcnow() -> datetime:
    return datetime.now(UTC)


def parse_price(value: object) -> Decimal:
    """Parse ``"£51.77"``, ``"$1,299.00"``, ``51.77`` or ``Decimal`` into a 2-dp ``Decimal``.

    Raises ``ValueError`` for invalid prices, including incorrectly grouped commas.
    """
    if isinstance(value, bool):  # bool is an int subclass - never a price
        raise ValueError("boolean is not a price")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int | float):
        number = Decimal(str(value))
    elif isinstance(value, str):
        matches = _NUMBER_RE.findall(value.replace("\xa0", " "))
        if len(matches) != 1:
            raise ValueError(f"cannot parse price from {value!r}")
        raw_number = matches[0]
        integer = raw_number.lstrip("-").partition(".")[0]
        if "," in integer and not _GROUPED_INTEGER_RE.fullmatch(integer):
            raise ValueError("invalid thousands grouping in price")
        try:
            number = Decimal(raw_number.replace(",", ""))
        except InvalidOperation as exc:  # pragma: no cover - regex guards this
            raise ValueError(f"cannot parse price from {value!r}") from exc
    else:
        raise ValueError(f"unsupported price type {type(value).__name__}")
    if not number.is_finite():
        raise ValueError("price must be finite")
    try:
        return number.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("price is too large") from exc


def ensure_utc(value: datetime) -> datetime:
    """Treat naive datetimes as UTC and convert aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def has_invalid_url_characters(value: str) -> bool:
    return any(char.isspace() or ord(char) < 32 or char == "\x7f" for char in value)


def _validate_http_url(value: str) -> str:
    if has_invalid_url_characters(value):
        raise ValueError("URL contains whitespace or control characters")
    parts = urlsplit(value)
    # Accessing .port validates it: urlsplit itself accepts invalid port strings.
    _ = parts.port
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("expected an absolute HTTP(S) URL")
    return value


class ProductSnapshot(BaseModel):
    """One normalized observation of a product's price at a point in time."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    source: Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[a-z0-9_\-]+$")]
    external_id: Annotated[str, Field(min_length=1, max_length=200)]
    title: Annotated[str, Field(min_length=1, max_length=500)]
    url: Annotated[str, Field(pattern=r"^https?://", max_length=2000)]
    price: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    in_stock: bool
    scraped_at: datetime = Field(default_factory=utcnow)
    image_url: str | None = None
    category: str | None = None
    rating: Annotated[int | None, Field(ge=0, le=5)] = None

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("image_url", mode="before")
    @classmethod
    def _validate_image_url(cls, value: object, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            try:
                return _validate_http_url(value)
            except ValueError:
                pass
        logger.warning(
            "ignoring invalid image_url for %r/%r",
            info.data.get("source"),
            info.data.get("external_id"),
        )
        return None

    @field_validator("price", mode="before")
    @classmethod
    def _parse_price(cls, value: object) -> Decimal:
        return parse_price(value)

    @field_validator("currency", mode="before")
    @classmethod
    def _upper_currency(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("scraped_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class PriceChange(BaseModel):
    """Difference between two consecutive observed prices of a product."""

    old_price: Decimal
    new_price: Decimal
    change_abs: Decimal
    change_pct: Decimal

    @property
    def is_drop(self) -> bool:
        return self.change_abs < 0


class ScrapeResult(BaseModel):
    """What a scraper returns: valid snapshots plus a count of records rejected by validation."""

    source: str
    snapshots: list[ProductSnapshot] = Field(default_factory=list)
    invalid: int = 0


class RunSummary(BaseModel):
    """Per-source statistics of a single scrape cycle (mirrors the ``scrape_runs`` table)."""

    run_id: int
    source: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    items_scraped: int = 0
    items_invalid: int = 0
    history_rows_written: int = 0
    price_changes: int = 0
    alerts: int = 0
    error: str | None = None
