"""
Tests for Task 1: settings, logging, and exceptions.
All tests run without live API credentials.
"""

from __future__ import annotations

import logging
import os

import pytest


# ── Settings ──────────────────────────────────────────────────────────────────

class TestSettings:
    def test_defaults_load(self):
        """Settings object is importable and core fields are present and valid."""
        from app.config import Settings
        # Construct with explicit values so the test is not affected by the
        # developer's local .env.
        s = Settings(
            full_scan_interval_days=7,
            timezone="Asia/Kolkata",
            exam_cycle="2027",
            log_level="INFO",
        )
        assert s.full_scan_interval_days == 7
        assert s.timezone == "Asia/Kolkata"
        assert s.exam_cycle == "2027"
        assert s.log_level in ("INFO", "DEBUG", "WARNING", "ERROR")

    def test_require_raises_on_missing_secret(self):
        """require() raises MissingSecretError when a secret env-var is blank."""
        from app.config import Settings
        from app.core.exceptions import MissingSecretError

        # Create a fresh Settings with no secrets set
        s = Settings(
            tavily_api_key="",
            groq_api_key="",
            telegram_bot_token="",
        )
        with pytest.raises(MissingSecretError) as exc_info:
            s.require("GROQ_API_KEY")

        assert "GROQ_API_KEY" in str(exc_info.value)

    def test_require_returns_value_when_set(self):
        """require() returns the secret value when it is present."""
        from app.config import Settings

        s = Settings(tavily_api_key="test-key-12345")
        assert s.require("TAVILY_API_KEY") == "test-key-12345"

    def test_display_redacts_secrets(self):
        """display() does not expose raw secret values."""
        from app.config import Settings

        secret = "super-secret-groq-key-xyz"
        s = Settings(groq_api_key=secret)
        output = s.display()
        assert secret not in output
        assert "***SET***" in output

    def test_display_shows_not_set_for_empty_secrets(self):
        """display() shows *** NOT SET *** for missing secrets."""
        from app.config import Settings

        s = Settings(groq_api_key="")
        output = s.display()
        assert "NOT SET" in output

    def test_full_scan_interval_must_be_positive(self):
        """full_scan_interval_days < 1 raises a validation error."""
        from pydantic import ValidationError
        from app.config import Settings

        with pytest.raises(ValidationError):
            Settings(full_scan_interval_days=0)
    

    


# ── Logging / secret redaction ────────────────────────────────────────────────

class TestLogging:
    def test_get_logger_returns_logger(self):
        """get_logger returns a standard logging.Logger instance."""
        from app.core.logging import get_logger
        log = get_logger("test.module")
        assert isinstance(log, logging.Logger)

    def test_redact_replaces_secret(self):
        """_redact() replaces a registered secret with ***REDACTED***."""
        from app.core.logging import _redact, register_secret

        register_secret("my-secret-value-9999")
        result = _redact("the key is my-secret-value-9999 ok")
        assert "my-secret-value-9999" not in result
        assert "***REDACTED***" in result

    def test_redact_leaves_non_secret_unchanged(self):
        """_redact() does not alter text that contains no registered secret."""
        from app.core.logging import _redact

        result = _redact("nothing sensitive here")
        assert result == "nothing sensitive here"

    def test_secret_does_not_appear_in_formatted_log(self, capfd):
        """A registered secret never appears in the formatted log output."""
        from app.core.logging import get_logger, register_secret

        secret = "leaked-token-00001"
        register_secret(secret)

        log = get_logger("test.redact")
        log.warning("token value is %s", secret)

        captured = capfd.readouterr()
        assert secret not in captured.out
        assert secret not in captured.err


# ── Exceptions ────────────────────────────────────────────────────────────────

class TestExceptions:
    def test_missing_secret_error_message(self):
        from app.core.exceptions import MissingSecretError
        err = MissingSecretError("MY_KEY")
        assert "MY_KEY" in str(err)
        assert err.key == "MY_KEY"

    def test_all_exceptions_inherit_from_root(self):
        from app.core.exceptions import (
            ExamAlertError,
            ConfigurationError,
            MissingSecretError,
            ExamConfigError,
            UnknownExamError,
            TavilyError,
            GroqError,
            TelegramError,
            VerificationError,
            DatabaseError,
            DuplicateRecordError,
            SchedulerError,
        )
        for cls in [
            ConfigurationError, MissingSecretError, ExamConfigError,
            UnknownExamError, TavilyError, GroqError, TelegramError,
            VerificationError, DatabaseError, DuplicateRecordError,
            SchedulerError,
        ]:
            assert issubclass(cls, ExamAlertError), (
                f"{cls.__name__} does not inherit from ExamAlertError"
            )

    def test_unknown_exam_error_message(self):
        from app.core.exceptions import UnknownExamError
        err = UnknownExamError("FAKE_EXAM")
        assert "FAKE_EXAM" in str(err)
        assert err.code == "FAKE_EXAM"
