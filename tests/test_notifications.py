from __future__ import annotations

import json
import logging
import traceback

import httpx
import pytest
import respx
from pydantic import SecretStr

from price_monitor.config import Settings
from price_monitor.logging_setup import setup_logging
from price_monitor.notifications import TelegramNotifier, build_notifiers


def test_telegram_disabled_by_default(settings: Settings) -> None:
    assert settings.telegram_enabled is False
    assert build_notifiers(settings) == []


def test_telegram_requires_both_token_and_chat(settings: Settings) -> None:
    only_token = settings.model_copy(update={"telegram_bot_token": SecretStr("123:abc")})
    assert only_token.telegram_enabled is False
    assert build_notifiers(only_token) == []


def test_blank_env_values_mean_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "  ")
    assert Settings(_env_file=None).telegram_enabled is False  # type: ignore[call-arg]


@respx.mock
def test_telegram_enabled_sends_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    notifiers = build_notifiers(settings)
    assert len(notifiers) == 1
    route = respx.post("https://api.telegram.org/bot123:fake-token/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    notifiers[0].send("Price drop!")
    assert route.called
    body = json.loads(route.calls[0].request.content)
    assert body == {"chat_id": "42", "text": "Price drop!", "disable_web_page_preview": True}


@respx.mock
def test_telegram_error_does_not_leak_token() -> None:
    respx.post(url__startswith="https://api.telegram.org/").mock(return_value=httpx.Response(401))
    notifier = TelegramNotifier("123:secret", "42")
    with pytest.raises(RuntimeError) as exc_info:
        notifier.send("hi")
    assert "secret" not in str(exc_info.value)
    assert "secret" not in repr(notifier)


def test_token_is_secret_in_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:super-secret")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "super-secret" not in repr(settings)


def test_telegram_request_url_is_private_with_httpx_info_logging(
    caplog: pytest.LogCaptureFixture,
) -> None:
    token = "telegram-test-token"
    http_logger = logging.getLogger("httpx")
    transport_logger = logging.getLogger("httpcore.http11")

    def handle(request: httpx.Request) -> httpx.Response:
        transport_logger.debug("request path %r", request.url.raw_path)
        return httpx.Response(200, json={"ok": True})

    with (
        httpx.Client(transport=httpx.MockTransport(handle)) as client,
        caplog.at_level(logging.INFO, "httpx"),
        caplog.at_level(logging.DEBUG, "httpcore"),
    ):
        TelegramNotifier(token, "42", client=client).send("hi")
        client.get("https://books.toscrape.com/catalogue/")
        assert http_logger.level == logging.INFO
        assert logging.getLogger("httpcore").level == logging.DEBUG

    assert token not in caplog.text
    assert "HTTP Request: POST https://api.telegram.org/bot[redacted]/sendMessage" in caplog.text
    assert "request path b'/bot[redacted]/sendMessage'" in caplog.text
    assert "HTTP Request: GET https://books.toscrape.com/catalogue/" in caplog.text


def test_setup_logging_preserves_http_client_log_levels(caplog: pytest.LogCaptureFixture) -> None:
    with (
        caplog.at_level(logging.WARNING),
        caplog.at_level(logging.INFO, "httpx"),
        caplog.at_level(logging.DEBUG, "httpcore"),
    ):
        setup_logging()
        assert logging.getLogger("httpx").level == logging.INFO
        assert logging.getLogger("httpcore").level == logging.DEBUG


def test_telegram_transport_failure_keeps_request_url_private() -> None:
    token = "telegram-test-token"

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Cannot connect to {request.url}", request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(fail)) as client,
        pytest.raises(RuntimeError, match="Telegram request failed") as exc_info,
    ):
        TelegramNotifier(token, "42", client=client).send("hi")
    assert token not in "".join(traceback.format_exception(exc_info.value))
