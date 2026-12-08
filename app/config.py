"""
Application settings loaded from environment variables / .env file.

Usage:
    from app.config import settings

    # Always available (have defaults):
    settings.exam_cycle

    # Requires the secret to be set at runtime:
    settings.require("TAVILY_API_KEY")   # returns the value or raises
    settings.tavily_api_key              # raises MissingSecretError if blank
"""

from __future__ import annotations

import os 
from functools import cached_property 
from pathlib import Path

from dotenv import load_dotenv
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import MissingSecretError
from app.core.logging import configure_root_logger, register_secret

# Load .env from the project root (two levels up from this file)
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(_ENV_FILE, override=False)


 
class Settings(BaseSettings):
    """
    All configuration for the exam alert system.
    Optional secrets default to "" so the app can start and validate
    configuration lazily — each component calls settings.require() when it
    actually needs a secret.
    """

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── External API secrets (optional at import time) ────────────────────────
    tavily_api_key: str = ""
    groq_api_key: str = ""
    groq_model: str = "qwen/qwen3.8-27b"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_webhook_secret: str = ""
    exam_alert_jobpool_name: str = ""
    exam_alert_scan_function_name: str = "project_rainfall_function"

    # ── Supabase / Postgres ───────────────────────────────────────────────────
    supabase_url: str = ""
    supabase_db_url: str = ""  # full Postgres DSN with SSL

    # ── Scheduling ────────────────────────────────────────────────────────────
    # One comprehensive automatic scan and Telegram digest per interval.
    full_scan_interval_days: int = 7
    max_groq_pages_per_exam: int = 3
    run_local_scheduler: bool = True

    # ── Defaults ──────────────────────────────────────────────────────────────
    exam_cycle: str = "2027"
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("full_scan_interval_days", mode="before")
    @classmethod
    def _positive_days(cls, v: int) -> int:
        v = int(v)
        if v < 1:
            raise ValueError("FULL_SCAN_INTERVAL_DAYS must be >= 1")
        return v

    @field_validator("max_groq_pages_per_exam", mode="before")
    @classmethod
    def _positive_groq_page_limit(cls, v: int) -> int:
        v = int(v)
        if v < 1:
            raise ValueError("MAX_GROQ_PAGES_PER_EXAM must be >= 1")
        return v

    @field_validator("timezone", mode="before")
    @classmethod
    def _non_empty_tz(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("TIMEZONE must not be empty")
        return v

    # ── Secret accessor ───────────────────────────────────────────────────────

    def require(self, key: str) -> str:
        """
        Return the value of a secret setting by its env-var name.
        Raises MissingSecretError if the value is empty.

        Example:
            api_key = settings.require("TAVILY_API_KEY")
        """
        attr = key.lower()
        value = getattr(self, attr, "")
        if not value:
            raise MissingSecretError(key)
        return value

    # ── Redacted repr ─────────────────────────────────────────────────────────

    def _secret_fields(self) -> list[str]:
        return [
            "tavily_api_key",
            "groq_api_key",
            "telegram_bot_token",
            "supabase_db_url",
            "supabase_url",
        ]

    def display(self) -> str:
        """Return a human-readable config summary with secrets redacted."""
        lines = ["Application settings:"]
        for field_name in self.__class__.model_fields:
            value = getattr(self, field_name)
            if field_name in self._secret_fields():
                display_val = "***SET***" if value else "*** NOT SET ***"
            else:
                display_val = value
            lines.append(f"  {field_name.upper():<30} {display_val}")
        return "\n".join(lines)

    def register_secrets_for_redaction(self) -> None:
        """
        Register all secret values with the logging redactor.
        Call once at startup after settings are loaded.
        """
        for field_name in self._secret_fields():
            value = getattr(self, field_name)
            if value:
                register_secret(value)


# ── Module-level singleton ────────────────────────────────────────────────────

settings = Settings()
settings.register_secrets_for_redaction()
configure_root_logger(settings.log_level)
