"""Telegram Bot API notifier. Enabled only when TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""

from __future__ import annotations

import logging

import httpx

API_BASE = "https://api.telegram.org"


class TelegramNotifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not token or not chat_id:
            raise ValueError("Telegram token and chat id are required")
        self._token = token
        self._chat_id = chat_id
        self._timeout = timeout
        self._client = client

    def __repr__(self) -> str:  # never leak the token into logs
        return f"TelegramNotifier(chat_id={self._chat_id!r}, token=***)"

    def send(self, text: str) -> None:
        url = f"{API_BASE}/bot{self._token}/sendMessage"
        payload = {"chat_id": self._chat_id, "text": text[:4000], "disable_web_page_preview": True}
        # The token is part of the request URL, which HTTPX logs at INFO.
        for name in ("httpx", "httpcore", "hpack"):
            logger = logging.getLogger(name)
            if logger.getEffectiveLevel() < logging.WARNING:
                logger.setLevel(logging.WARNING)
        try:
            if self._client is not None:
                response = self._client.post(url, json=payload, timeout=self._timeout)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, json=payload)
        except Exception:
            raise RuntimeError("Telegram request failed") from None
        if response.is_error:
            # Deliberately omit the URL: it contains the bot token.
            raise RuntimeError(f"Telegram API returned HTTP {response.status_code}")
