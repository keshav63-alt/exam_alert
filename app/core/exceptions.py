"""
Base exception hierarchy for the exam alert system.
All application exceptions inherit from ExamAlertError so callers
can catch the entire family with a single except clause.
"""


class ExamAlertError(Exception):
    """Root exception for the exam alert system."""


# ── Configuration ────────────────────────────────────────────────────────────

class ConfigurationError(ExamAlertError):
    """Raised when a required configuration value is missing or invalid."""


class MissingSecretError(ConfigurationError):
    """Raised by settings.require() when a secret env-var is not set."""

    def __init__(self, key: str) -> None:
        self.key = key
        super().__init__(
            f"Required secret '{key}' is not set. "
            f"Add it to your .env file and restart."
        )


# ── Exam configuration ────────────────────────────────────────────────────────

class ExamConfigError(ExamAlertError):
    """Raised when an exam YAML entry is invalid or missing."""


class UnknownExamError(ExamConfigError):
    """Raised when a requested exam code is not found in the config."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"No exam found with code '{code}'.")


# ── External API errors ───────────────────────────────────────────────────────

class ExternalAPIError(ExamAlertError):
    """Raised when an external API call fails."""


class TavilyError(ExternalAPIError):
    """Tavily search or extract failure."""


class GroqError(ExternalAPIError):
    """Groq API call or response-parsing failure."""


class TelegramError(ExternalAPIError):
    """Telegram Bot API failure."""


# ── Verification ──────────────────────────────────────────────────────────────

class VerificationError(ExamAlertError):
    """Raised when the verification pipeline encounters an unrecoverable state."""


# ── Database ──────────────────────────────────────────────────────────────────

class DatabaseError(ExamAlertError):
    """Raised when a database operation fails in an unexpected way."""


class DuplicateRecordError(DatabaseError):
    """Raised when a unique-constraint violation is detected and not handled."""


# ── Scheduler ─────────────────────────────────────────────────────────────────

class SchedulerError(ExamAlertError):
    """Raised when the scheduler fails to register or run a job."""
