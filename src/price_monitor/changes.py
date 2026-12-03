"""Price change detection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from price_monitor.models import PriceChange, ensure_utc


def compute_change(old_price: Decimal | None, new_price: Decimal) -> PriceChange | None:
    """Return the absolute and percentage change from ``old_price`` to ``new_price``.

    ``None`` when there is no previous price (first observation) or it is not positive.
    An unchanged price yields a ``PriceChange`` with zero deltas.
    Keep precision for alert decisions.
    """
    if old_price is None or old_price <= 0:
        return None
    change_abs = new_price - old_price
    change_pct = change_abs * 100 / old_price
    return PriceChange(
        old_price=old_price, new_price=new_price, change_abs=change_abs, change_pct=change_pct
    )


def round_change_pct(value: Decimal | float | str) -> Decimal:
    """Round a percentage for storage and display, returning unsigned zero."""
    rounded = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return rounded if rounded else rounded.copy_abs()


def bucket_start(moment: datetime, minutes: int) -> datetime:
    """Floor ``moment`` (UTC) to the start of its ``minutes``-wide bucket.

    Buckets are aligned to the Unix epoch, so every process computes identical boundaries.
    """
    moment = ensure_utc(moment)
    width = timedelta(minutes=minutes)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return epoch + ((moment - epoch) // width) * width
