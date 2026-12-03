"""Outbound notification channels (all optional, all disabled by default)."""

from __future__ import annotations

from typing import Protocol

from price_monitor.config import Settings
from price_monitor.notifications.telegram import TelegramNotifier


class Notifier(Protocol):
    def send(self, text: str) -> None: ...


def build_notifiers(settings: Settings) -> list[Notifier]:
    """Return the notifiers enabled by configuration (empty list by default)."""
    notifiers: list[Notifier] = []
    if settings.telegram_enabled:
        assert settings.telegram_bot_token is not None
        assert settings.telegram_chat_id is not None
        notifiers.append(
            TelegramNotifier(
                settings.telegram_bot_token.get_secret_value(),
                settings.telegram_chat_id,
                timeout=settings.http_timeout_seconds,
            )
        )
    return notifiers


__all__ = ["Notifier", "TelegramNotifier", "build_notifiers"]
