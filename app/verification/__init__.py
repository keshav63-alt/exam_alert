"""
Verification engine.

The single public entry point is:

    outcome = verify(extraction, page, exam)

It runs all three validators in sequence and composes a VerificationOutcome:

    VERIFIED     — official domain + good evidence + valid dates
                   (required before any OPEN alert can be sent)

    NEEDS_REVIEW — relevant content but one or more checks failed;
                   store for audit but do NOT send OPEN alert

    REJECTED     — lookalike domain, stale cycle, or no meaningful content

Decision matrix:
  domain_ok  evidence_ok  dates_ok   → outcome
  True       True         True       → VERIFIED
  True       True         False      → NEEDS_REVIEW  (date issues)
  True       False        *          → NEEDS_REVIEW  (weak evidence)
  False      True         True       → NEEDS_REVIEW  (unofficial lead)
  False      False        *          → REJECTED
  *          *            *  (old)   → REJECTED  (stale cycle)
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.exams.exam_config import ExamConfig
from app.intelligence.schemas import ExtractionResult, RegistrationStatus
from app.search.schemas import CandidatePage
from app.verification.domain_validator import validate_domain
from app.verification.evidence_validator import validate_evidence
from app.verification.date_validator import validate_dates
from app.verification.schemas import VerificationOutcome, VerificationStatus

log = get_logger(__name__)

__all__ = ["verify", "VerificationOutcome", "VerificationStatus"]


def _is_lookalike(url: str, exam: ExamConfig) -> bool:
    """
    Return True if the URL's hostname embeds an official domain string
    as a prefix/subdomain of a different root domain.

    Example: jeemain.nta.nic.in.evil.com embeds "nta.nic.in" but the
    root is "evil.com" — that is a lookalike.

    Safe check: for each official domain D, if D appears anywhere in the
    hostname but `hostname` does NOT end with `.D` or equal D exactly,
    it is a spoofed lookalike.
    """
    from urllib.parse import urlparse
    try:
        hostname = (urlparse(url).hostname or "").lower().strip(".")
    except Exception:
        return False

    for domain in exam.all_domains():
        domain = domain.lower().strip(".")
        # Official if exact or subdomain — handled by domain_validator
        if hostname == domain or hostname.endswith("." + domain):
            return False
        # Lookalike: official domain appears inside hostname but isn't the root
        if domain in hostname:
            return True
    return False


def verify(
    extraction: ExtractionResult,
    page: CandidatePage,
    exam: ExamConfig,
) -> VerificationOutcome:
    """
    Run all three validators and return a VerificationOutcome.

    This is the ONLY function allowed to produce VerificationStatus.VERIFIED.
    """
    reasons: list[str] = []

    # ── 1. Reject old-cycle results immediately ───────────────────────────────
    if extraction.is_old_cycle:
        return VerificationOutcome(
            status=VerificationStatus.REJECTED,
            reasons=["page is about a past exam cycle"],
            domain_ok=False,
            evidence_ok=False,
            dates_ok=False,
        )

    open_deadline_missing = (
        extraction.registration_status == RegistrationStatus.OPEN
        and extraction.registration_deadline is None
    )

    # Keep an extracted application URL only when it is an authorized host and
    # the exact link is present in the retrieved official page text.
    if extraction.official_application_url:
        link_ok, _ = validate_domain(extraction.official_application_url, exam)
        if not link_ok or extraction.official_application_url.strip() not in page.content:
            extraction.official_application_url = None

    # ── 2. Reject results with no useful content ──────────────────────────────
    if not extraction.has_useful_content():
        return VerificationOutcome(
            status=VerificationStatus.REJECTED,
            reasons=["extraction result carries no actionable information"],
            domain_ok=False,
            evidence_ok=False,
            dates_ok=False,
        )

    # ── 3. Domain validation ──────────────────────────────────────────────────
    domain_ok, domain_reason = validate_domain(page.url, exam)
    reasons.append(f"domain: {domain_reason}")

    # ── 4. Evidence validation ────────────────────────────────────────────────
    evidence_ok, evidence_reason = validate_evidence(extraction, page)
    reasons.append(f"evidence: {evidence_reason}")

    # ── 5. Date validation ────────────────────────────────────────────────────
    dates_ok, dates_reason = validate_dates(extraction)
    reasons.append(f"dates: {dates_reason}")

    # ── 6. Compose verdict ────────────────────────────────────────────────────
    # A hostname that imitates an official domain must be rejected even if
    # evidence is missing or another check would otherwise produce review.
    lookalike = _is_lookalike(page.url, exam)
    if lookalike:
        status = VerificationStatus.REJECTED
        reasons.append("domain: lookalike hostname rejected")
    # Unknown domain plus unsupported claims cannot be retained as a useful lead.
    elif not domain_ok and not evidence_ok:
        status = VerificationStatus.REJECTED
    # An OPEN claim without a source-supported deadline is review-only.
    elif open_deadline_missing:
        status = VerificationStatus.NEEDS_REVIEW
        reasons.append("OPEN claim has no explicitly supported registration deadline")
    # All three pass → VERIFIED
    elif domain_ok and evidence_ok and dates_ok:
        status = VerificationStatus.VERIFIED
    # At least one check failed but content is relevant → NEEDS_REVIEW
    else:
        status = VerificationStatus.NEEDS_REVIEW

    outcome = VerificationOutcome(
        status=status,
        reasons=reasons,
        domain_ok=domain_ok,
        evidence_ok=evidence_ok,
        dates_ok=dates_ok,
    )

    log.info(
        "verify.result exam=%s url=%s %s",
        extraction.exam_code, page.url, outcome.summary(),
    )
    return outcome
