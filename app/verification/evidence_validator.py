"""
Evidence validator.

Checks that the extracted evidence snippets actually support the
claimed registration status and dates.

Rules:
- OPEN status requires at least one evidence snippet.
- Snippets must contain registration-related keywords.
- An unofficial source alone cannot authorise an OPEN alert
  (the domain validator decides officiality; this checks content).
- Short or trivial snippets (< 10 chars) are ignored.
"""

from __future__ import annotations

import re
from datetime import date

from app.core.logging import get_logger
from app.intelligence.schemas import ExtractionResult, RegistrationStatus
from app.search.schemas import CandidatePage

log = get_logger(__name__)

# Keywords that suggest a snippet genuinely discusses registration status.
# At least one must appear in evidence for an OPEN claim.
_OPEN_KEYWORDS = re.compile(
    r"\b(registr|application|apply|form|open|start|begin|invit|notif|portal|live)\b",
    re.IGNORECASE,
)

# Red-flag phrases that suggest the snippet is about a past cycle.
_STALE_PHRASES = re.compile(
    r"\b(last year|previous|expired|ended|closed|result|admit card|answer key)\b",
    re.IGNORECASE,
)

_MIN_SNIPPET_CHARS = 10
_OPEN_STATUS_RE = re.compile(
    r"\b(open|now open|live|accepting applications|applications are invited|"
    r"registration (has )?(begun|started|opened)|application (has )?(begun|started|opened))\b",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.casefold())
    return " ".join(text.split())


def _date_in_evidence(value: date, snippets: list[str]) -> bool:
    forms = {
        value.isoformat(),
        value.strftime("%d %B %Y").lstrip("0"),
        value.strftime("%d %b %Y").lstrip("0"),
        value.strftime("%B %d, %Y"),
        value.strftime("%b %d, %Y"),
        value.strftime("%d/%m/%Y").lstrip("0"),
    }
    evidence = _norm(" ".join(snippets))
    return any(_norm(form) in evidence for form in forms)


def _useful_snippets(snippets: list[str]) -> list[str]:
    """Return snippets that are long enough to carry real information."""
    return [s.strip() for s in snippets if len(s.strip()) >= _MIN_SNIPPET_CHARS]


def validate_evidence(
    extraction: ExtractionResult,
    page: CandidatePage,
) -> tuple[bool, str]:
    """
    Return (evidence_ok: bool, reason: str).

    evidence_ok=True  — the evidence adequately supports the extracted status.
    evidence_ok=False — insufficient or contradictory evidence.

    For OPEN status the bar is high: at least one snippet must contain
    a registration-relevant keyword. For other statuses a lower bar applies.
    """
    status = extraction.registration_status
    snippets = _useful_snippets(extraction.evidence_snippets)
    page_text = _norm(page.content)
    if any(_norm(snippet) not in page_text for snippet in snippets):
        return False, "one or more evidence snippets do not occur in the retrieved page"

    for name, value in (
        ("registration_start", extraction.registration_start),
        ("registration_deadline", extraction.registration_deadline),
        ("exam_date", extraction.exam_date),
    ):
        if value and not _date_in_evidence(value, snippets):
            return False, f"{name} is not explicitly supported by the cited evidence"

    # UNKNOWN / non-OPEN statuses: just need *some* evidence to be useful
    if status != RegistrationStatus.OPEN:
        if not snippets:
            return False, "no evidence snippets provided"
        return True, f"{len(snippets)} evidence snippet(s) present"

    # ── Strict OPEN checks ────────────────────────────────────────────────────

    if not snippets:
        return False, "OPEN status requires at least one evidence snippet"

    # At least one snippet must have a registration keyword
    keyword_hits = [s for s in snippets if _OPEN_KEYWORDS.search(s)]
    if not keyword_hits:
        return (
            False,
            "OPEN evidence snippets contain no registration-related keywords",
        )

    if not any(_OPEN_STATUS_RE.search(s) for s in snippets):
        return False, "evidence does not explicitly say registration is open"

    # Warn if all snippets look stale (but don't fail — the date validator handles that)
    stale_hits = [s for s in snippets if _STALE_PHRASES.search(s)]
    if len(stale_hits) == len(snippets):
        log.warning(
            "evidence_validator.stale_snippets exam=%s url=%s",
            extraction.exam_code, page.url,
        )
        return (
            False,
            "all evidence snippets appear to describe past or closed registration",
        )

    # Unofficial source: flag but do not outright reject — domain validator
    # handles that; we just downgrade the evidence quality.
    if not page.is_official:
        return (
            True,  # evidence is present, but domain is unofficial
            (
                f"OPEN evidence found on unofficial source '{page.domain}'. "
                "Domain validation required before alert."
            ),
        )

    return (
        True,
        f"{len(keyword_hits)} relevant evidence snippet(s) on official source",
    )
