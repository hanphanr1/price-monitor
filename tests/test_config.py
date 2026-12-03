from __future__ import annotations

import pytest
from pydantic import ValidationError

from price_monitor.config import Settings


@pytest.mark.parametrize("name", ["BOOKS_BASE_URL", "DEMO_SHOP_URL", "DEMO_SHOP_PUBLIC_URL"])
@pytest.mark.parametrize(
    "value", ["localhost:8100", "//localhost:8100", "https:///shop", "ftp://shop"]
)
def test_settings_reject_non_http_or_relative_urls(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError, match=r"expected an absolute HTTP\(S\) URL") as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert exc_info.value.errors()[0]["loc"] == (name.lower(),)


def test_settings_error_hides_invalid_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_SHOP_PUBLIC_URL", "http://localhost:not-a-port")

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)  # type: ignore[call-arg]

    assert "not-a-port" not in str(exc_info.value)


def test_settings_accept_absolute_http_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOOKS_BASE_URL", "https://books.toscrape.com/")
    monkeypatch.setenv("DEMO_SHOP_URL", "http://demo-shop:8100/")
    monkeypatch.setenv("DEMO_SHOP_PUBLIC_URL", "http://[::1]:8100/shop/")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.books_base_url == "https://books.toscrape.com"
    assert settings.demo_shop_url == "http://demo-shop:8100"
    assert settings.demo_shop_public_url == "http://[::1]:8100/shop/"


def test_settings_treat_blank_demo_shop_public_url_as_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEMO_SHOP_PUBLIC_URL", " ")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.demo_shop_public_url is None
