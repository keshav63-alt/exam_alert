"""
Pydantic schemas for the Groq intelligence layer.

ExtractionResult is the structured output of every Groq call.
The LLM must only extract facts from the provided page content —
it must never invent dates, URLs, or registration status.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


# ── Enums ─────────────────────────────────────────────────────────────────────

class RegistrationStatus(str, Enum):
    UPCOMING           = "UPCOMING"
    OPEN               = "OPEN"
    CLOSED             = "CLOSED"
    EXTENDED           = "EXTENDED"
    CORRECTION_WINDOW  = "CORRECTION_WINDOW"
    RESULT_ANNOUNCED   = "RESULT_ANNOUNCED"
    UNKNOWN            = "UNKNOWN"


class AnnouncementType(str, Enum):
    REGISTRATION_OPEN     = "REGISTRATION_OPEN"
    REGISTRATION_UPCOMING = "REGISTRATION_UPCOMING"
    DEADLINE_EXTENSION    = "DEADLINE_EXTENSION"
    CORRECTION_WINDOW     = "CORRECTION_WINDOW"
    ADMIT_CARD            = "ADMIT_CARD"
    EXAM_DATE             = "EXAM_DATE"
    RESULT                = "RESULT"
    GENERAL_NOTICE        = "GENERAL_NOTICE"
    UNKNOWN               = "UNKNOWN"


# ── Main extraction schema ────────────────────────────────────────────────────

class ExtractionResult(BaseModel):
    """
    Structured facts extracted from one candidate page by Groq.

    Rules enforced here:
    - Missing dates/URLs must be None, never guessed.
    - confidence_score must be 0.0–1.0.
    - evidence_snippets must be actual quotes from the page content,
      not summaries invented by the LLM.
    - registration_status defaults to UNKNOWN if the page does not
      clearly state current cycle status.
    """

    # ── Identity ──────────────────────────────────────────────────────────────
    exam_code: str = Field(
        description="Exam code, e.g. JEE_MAIN. Must match a known exam."
    )
    exam_cycle: str | None = Field(
        default=None,
        description="Exam cycle year/range, e.g. '2027' or '2026-27'."
    )

    # ── Announcement metadata ─────────────────────────────────────────────────
    title: str | None = Field(
        default=None,
        description="Announcement title or page heading, extracted verbatim."
    )
    announcement_type: AnnouncementType = Field(
        default=AnnouncementType.UNKNOWN,
        description="Type of announcement."
    )

    # ── Registration status ───────────────────────────────────────────────────
    registration_status: RegistrationStatus = Field(
        default=RegistrationStatus.UNKNOWN,
        description=(
            "Current registration status. Only set to OPEN if the page "
            "explicitly confirms registration is currently open for the "
            "current cycle. Set UNKNOWN if unsure."
        )
    )

    # ── Dates (all nullable — never infer or guess) ───────────────────────────
    registration_start: date | None = Field(
        default=None,
        description="Registration start date. Null if not explicitly stated."
    )
    registration_deadline: date | None = Field(
        default=None,
        description="Application deadline. Null if not explicitly stated."
    )
    exam_date: date | None = Field(
        default=None,
        description="Exam date. Null if not explicitly stated."
    )

    # ── URLs (nullable — never invent) ────────────────────────────────────────
    official_application_url: str | None = Field(
        default=None,
        description=(
            "Direct link to the official application form. "
            "Null if not found on this page. Never invent."
        )
    )

    # ── Evidence ──────────────────────────────────────────────────────────────
    evidence_snippets: list[str] = Field(
        default_factory=list,
        description=(
            "Short verbatim quotes from the page that support the extracted "
            "status and dates. Must be actual text from the page, not summaries."
        )
    )

    # ── Uncertainty reporting ─────────────────────────────────────────────────
    missing_fields: list[str] = Field(
        default_factory=list,
        description="Fields that could not be determined from the page content."
    )
    is_old_cycle: bool = Field(
        default=False,
        description=(
            "True if the page is about a past exam cycle, not the current one. "
            "Old-cycle pages must never produce OPEN status."
        )
    )
    confidence_score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description=(
            "Advisory confidence 0.0–1.0. High confidence does not make "
            "an unverified claim verified. The verification layer decides."
        )
    )

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("exam_code")
    @classmethod
    def _code_uppercase(cls, v: str) -> str:
        return v.upper().strip()

    @field_validator("evidence_snippets")
    @classmethod
    def _cap_evidence(cls, v: list[str]) -> list[str]:
        """Keep at most 5 evidence snippets to control token usage."""
        return v[:5]

    @model_validator(mode="after")
    def _old_cycle_cannot_be_open(self) -> "ExtractionResult":
        """Old-cycle pages must never carry OPEN status."""
        if self.is_old_cycle and self.registration_status == RegistrationStatus.OPEN:
            self.registration_status = RegistrationStatus.UNKNOWN
        return self

    @model_validator(mode="after")
    def _open_requires_evidence(self) -> "ExtractionResult":
        """
        OPEN status without any evidence snippets is downgraded to UNKNOWN.
        The LLM must always quote supporting text.
        """
        if (
            self.registration_status == RegistrationStatus.OPEN
            and not self.evidence_snippets
        ):
            self.registration_status = RegistrationStatus.UNKNOWN
            if "evidence_snippets" not in self.missing_fields:
                self.missing_fields.append("evidence_snippets")
        return self

    def has_useful_content(self) -> bool:
        """Return True if this result carries anything actionable."""
        return self.registration_status != RegistrationStatus.UNKNOWN or bool(
            self.registration_start or self.registration_deadline or self.exam_date
        )

    def summary(self) -> str:
        """One-line human-readable summary for logging."""
        return (
            f"{self.exam_code} cycle={self.exam_cycle} "
            f"status={self.registration_status.value} "
            f"confidence={self.confidence_score:.2f} "
            f"old_cycle={self.is_old_cycle}"
        )
