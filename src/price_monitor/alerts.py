"""Price-drop alert evaluation and fan-out to notifiers."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext

from price_monitor.changes import round_change_pct
from price_monitor.models import PriceChange
from price_monitor.notifications import Notifier

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AlertMessage:
    title: str
    source: str
    url: str
    currency: str
    change: PriceChange
    threshold_pct: float

    def render(self) -> str:
        c = self.change
        pct = round_change_pct(c.change_pct)
        return (
            f"Price drop {pct}% on [{self.source}] {self.title}: "
            f"{c.old_price} -> {c.new_price} {self.currency} "
            f"(threshold {self.threshold_pct:g}%)\n{self.url}"
        )


def should_alert(change: PriceChange | None, threshold_pct: float) -> bool:
    """True when the exact percentage drop is at least ``threshold_pct``.

    Cross-multiply the Decimal amounts so neither division nor display rounding affects
    the inclusive threshold.
    """
    if change is None or not change.is_drop:
        return False
    with localcontext(prec=32):  # enough for a 12-digit price times a float-derived threshold
        return -change.change_abs * 100 >= change.old_price * Decimal(str(threshold_pct))


class AlertService:
    """Decides whether a change is alert-worthy and notifies every configured channel.

    Notifier failures are logged and swallowed: a flaky Telegram API must never fail a scrape.
    """

    def __init__(self, threshold_pct: float, notifiers: Sequence[Notifier] = ()) -> None:
        self.threshold_pct = threshold_pct
        self.notifiers = list(notifiers)

    def should_alert(self, change: PriceChange | None) -> bool:
        return should_alert(change, self.threshold_pct)

    def notify(self, message: AlertMessage) -> bool:
        """Send ``message`` everywhere; return True if at least one *remote* channel succeeded."""
        text = message.render()
        logger.warning("ALERT %s", text.replace("\n", " "))
        delivered = False
        for notifier in self.notifiers:
            try:
                notifier.send(text)
                delivered = True
            except Exception as exc:
                logger.error("notifier %s failed: %s", type(notifier).__name__, exc)
        return delivered
