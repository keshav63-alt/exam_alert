"""
Pydantic schemas for the search layer.

CandidatePage is the output contract from the extractor to the
intelligence layer. Everything downstream (Groq extraction, verification)
receives CandidatePage objects — never raw Tavily dicts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class CandidatePage(BaseModel):
    """
    One candidate page discovered by Tavily search or extract.

    is_official=True means the URL's hostname matched a configured
    official or application domain for the exam. It does NOT mean
    the content is verified — that is the verification layer's job.
    """

    exam_code: str                          # e.g. "JEE_MAIN"
    url: str                                # normalised, tracking params stripped
    domain: str                             # bare hostname, e.g. "nta.ac.in"
    title: str = ""
    content: str = ""                       # snippet or extracted full text
    is_official: bool = False               # domain matched official/app domains
    source_published_at: datetime | None = None
    score: float = 0.0                      # Tavily relevance score (advisory)

    # filled in when Tavily extract() was called for this URL
    extracted: bool = False

    @field_validator("url")
    @classmethod
    def _url_non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("CandidatePage.url must not be empty")
        return v.strip()

    @field_validator("domain")
    @classmethod
    def _domain_non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("CandidatePage.domain must not be empty")
        return v.strip().lower()

    @field_validator("exam_code")
    @classmethod
    def _code_uppercase(cls, v: str) -> str:
        return v.upper().strip()

    def is_content_sufficient(self, min_chars: int = 200) -> bool:
        """
        Return True if the content is long enough to send to Groq.
        Pages below the threshold should be re-fetched with extract().
        """
        return len(self.content.strip()) >= min_chars

    def content_preview(self, chars: int = 120) -> str:
        """Return a short preview of the content for logging."""
        c = self.content.strip()
        return c[:chars] + "…" if len(c) > chars else c
