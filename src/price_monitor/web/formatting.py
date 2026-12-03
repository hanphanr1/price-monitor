"""Jinja filters used by the dashboard templates."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from price_monitor.changes import round_change_pct

CURRENCY_SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€"}


def money(value: object, currency: str = "") -> str:
    if value is None or value == "":
        return "—"
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return str(value)
    symbol = CURRENCY_SYMBOLS.get(currency)
    text = f"{amount:,.2f}"
    return f"{symbol}{text}" if symbol else f"{text} {currency}".strip()


def pct(value: object) -> str:
    if value is None or value == "":
        return "—"
    return f"{round_change_pct(str(value)):+.2f}%"


def change_class(value: object) -> str:
    if value is None or value == "":
        return "flat"
    number = float(value)  # type: ignore[arg-type]
    return "down" if number < 0 else "up" if number > 0 else "flat"


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def datetime_fmt(value: str | None) -> str:
    moment = parse_ts(value)
    return moment.strftime("%Y-%m-%d %H:%M UTC") if moment else "—"


def short_ts(value: str | None) -> str:
    moment = parse_ts(value)
    return moment.strftime("%b %d %H:%M") if moment else ""


def timeago(value: str | None, now: datetime | None = None) -> str:
    moment = parse_ts(value)
    if moment is None:
        return "never"
    seconds = int(((now or datetime.now(UTC)) - moment).total_seconds())
    if seconds < 0:
        return "just now"
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if seconds >= size:
            return f"{seconds // size} {unit} ago"
    return f"{seconds}s ago"
