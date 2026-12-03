"""Telegram Bot API notifier. Enabled only when TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""

from __future__ import annotations

import logging
import re

import httpx

API_BASE = "https://api.telegram.org"
_BOT_PATH = re.compile(r"/bot[^/\s]+/(?=sendMessage\b)")
_HTTP_LOGGERS = (
    "httpx",
    "httpcore",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
    "hpack.hpack",
)


class _RedactTelegramURL(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _BOT_PATH.sub("/bot[redacted]/", message)
        if message != redacted:
            record.msg, record.args = redacted, ()
        if record.exc_info:
            traceback = logging.Formatter().formatException(record.exc_info)
            redacted = _BOT_PATH.sub("/bot[redacted]/", traceback)
            if redacted != traceback:
                record.exc_text, record.exc_info = redacted, None
        return True


_REDACT_TELEGRAM_URL = _RedactTelegramURL()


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
        # Filters on a parent logger do not run for records emitted by its children.
        for name in _HTTP_LOGGERS:
            logging.getLogger(name).addFilter(_REDACT_TELEGRAM_URL)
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
