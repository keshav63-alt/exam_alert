"""
Structured logging for the exam alert system.

Usage:
    from app.core.logging import get_logger
    log = get_logger(__name__)
    log.info("scan.started", exam_code="JEE_MAIN", scan_id="abc123")

Secrets are redacted automatically before any log record is emitted.
Add secret values to _REDACT_PATTERNS at startup via register_secret().
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Any


# ── Secret redaction ──────────────────────────────────────────────────────────

# Values registered here are replaced with *** in every log record.
_SECRET_VALUES: list[str] = []

# Env-var names whose values are automatically registered at import time.
_SECRET_ENV_KEYS = [
    "TAVILY_API_KEY",
    "GROQ_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "SUPABASE_DB_URL",
    "SUPABASE_URL",
]


def register_secret(value: str) -> None:
    """Register a secret value that must never appear in logs."""
    if value and value not in _SECRET_VALUES:
        _SECRET_VALUES.append(value)


def _redact(text: str) -> str:
    """Replace every registered secret value with ***."""
    for secret in _SECRET_VALUES:
        if secret and len(secret) > 4:
            text = text.replace(secret, "***REDACTED***")
    return text


def _auto_register_env_secrets() -> None:
    for key in _SECRET_ENV_KEYS:
        val = os.environ.get(key, "")
        if val:
            register_secret(val)


_auto_register_env_secrets()


# ── Redacting formatter ───────────────────────────────────────────────────────

class RedactingFormatter(logging.Formatter):
    """Standard formatter that scrubs secrets from every formatted record."""

    def format(self, record: logging.LogRecord) -> str:
        original = super().format(record)
        return _redact(original)


# ── Logger factory ────────────────────────────────────────────────────────────

_LOG_FORMAT = (
    "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
)
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_handler: logging.StreamHandler | None = None


def _get_handler() -> logging.StreamHandler:
    global _handler
    if _handler is None:
        _handler = logging.StreamHandler(sys.stdout)
        _handler.setFormatter(RedactingFormatter(_LOG_FORMAT, datefmt=_DATE_FORMAT))
    return _handler


def configure_root_logger(level: str = "INFO") -> None:
    """
    Call once at application startup (from config or main.py).
    Sets the root logger level and attaches the redacting handler.
    """
    numeric = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(numeric)
    # HTTP client logs include full request URLs. Telegram Bot API URLs contain
    # the bot token in the path, so never emit those URLs at INFO level.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # Avoid adding duplicate handlers on reconfiguration
    if _get_handler() not in root.handlers:
        root.addHandler(_get_handler())


def get_logger(name: str) -> logging.Logger:
    """
    Return a logger with the redacting handler attached.
    Call as: log = get_logger(__name__)
    """
    logger = logging.getLogger(name)
    if _get_handler() not in logger.handlers:
        logger.addHandler(_get_handler())
        logger.propagate = False
    return logger
