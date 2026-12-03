"""Application settings loaded from environment variables and an optional ``.env`` file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from price_monitor.models import validate_http_url

DEFAULT_USER_AGENT = "PriceMonitorBot/0.1 (+open-source portfolio demo; polite crawler)"


class Settings(BaseSettings):
    """All runtime configuration. Every value can be overridden with an env var of the same name."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    # --- general -----------------------------------------------------------------------------
    database_path: Path = Path("data/price_monitor.db")
    log_level: str = "INFO"
    user_agent: str = DEFAULT_USER_AGENT

    # --- networking / reliability --------------------------------------------------------------
    http_timeout_seconds: float = Field(15.0, gt=0)
    http_max_retries: int = Field(4, ge=1, le=10)
    retry_backoff_base_seconds: float = Field(1.0, ge=0)
    retry_backoff_max_seconds: float = Field(20.0, ge=0)
    respect_robots_txt: bool = True

    # --- source: books.toscrape.com ------------------------------------------------------------
    books_base_url: str = "https://books.toscrape.com"
    books_pages: int = Field(3, ge=1, le=50)
    books_concurrency: int = Field(2, ge=1, le=8)
    books_delay_seconds: float = Field(1.0, ge=0)

    # --- source: self-hosted JS demo shop -------------------------------------------------------
    demo_shop_url: str = "http://127.0.0.1:8100"
    # Base for the product/image links we *store* (e.g. http://127.0.0.1:8100 when the scraper
    # reaches the shop as http://demo-shop:8100 inside Docker). Unset -> use demo_shop_url.
    demo_shop_public_url: str | None = None
    demo_shop_host: str = "127.0.0.1"
    demo_shop_port: int = Field(8100, ge=1, le=65535)
    demo_shop_api_delay_ms: int = Field(800, ge=0, le=10_000)
    demo_shop_price_bucket_seconds: int = Field(180, ge=10)
    demo_delay_seconds: float = Field(0.5, ge=0)
    browser_timeout_seconds: float = Field(30.0, gt=0)
    chromium_executable: Path | None = None

    # --- storage rules -------------------------------------------------------------------------
    history_bucket_minutes: int = Field(5, ge=1, le=24 * 60)

    # --- alerts --------------------------------------------------------------------------------
    alert_drop_threshold_pct: float = Field(10.0, gt=0, le=100)
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    # --- exports -------------------------------------------------------------------------------
    gsheets_enabled: bool = False
    gsheets_credentials_file: Path | None = None
    gsheets_spreadsheet_id: str | None = None
    gsheets_worksheet: str = "prices"

    # --- scheduler -----------------------------------------------------------------------------
    schedule_interval_minutes: int = Field(10, ge=1)
    schedule_sources: Literal["all", "books", "demo"] = "all"

    # --- dashboard -----------------------------------------------------------------------------
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = Field(8000, ge=1, le=65535)

    @field_validator(
        "telegram_bot_token",
        "telegram_chat_id",
        "gsheets_spreadsheet_id",
        "demo_shop_public_url",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("gsheets_credentials_file", "chromium_executable", mode="before")
    @classmethod
    def _blank_path_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("books_base_url", "demo_shop_url", "demo_shop_public_url")
    @classmethod
    def _validate_source_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_http_url(value)
        except ValueError:
            raise ValueError("expected an absolute HTTP(S) URL") from None

    @field_validator("books_base_url", "demo_shop_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def telegram_enabled(self) -> bool:
        return bool(
            self.telegram_bot_token
            and self.telegram_bot_token.get_secret_value()
            and self.telegram_chat_id
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a process-wide cached settings instance."""
    return Settings()
