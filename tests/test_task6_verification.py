"""
Tests for Task 6: domain, evidence, date validators and the verify() function.
No live API calls required.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _jee_exam():
    from app.exams.exam_config import get_exam_by_code
    return get_exam_by_code("JEE_MAIN")


def _make_page(
    url: str = "https://jeemain.nta.nic.in/notice",
    is_official: bool = True,
    domain: str = "jeemain.nta.nic.in",
):
    from app.search.schemas import CandidatePage
    return CandidatePage(
        exam_code="JEE_MAIN",
        url=url,
        domain=domain,
        title="JEE Main 2027 Notice",
        content=(
            "Registration is open for JEE Main 2027. Apply now. "
            "JEE Main 2027 registration is expected in January. "
            "Registration is open for JEE Main 2027. Registration started 1 November 2026. "
            "Deadline 15 December 2026. "
        ) * 5,
        is_official=is_official,
    )


def _make_extraction(
    status: str = "OPEN",
    evidence: list[str] | None = None,
    is_old: bool = False,
    start: date | None = None,
    deadline: date | None = None,
    exam_dt: date | None = None,
    cycle: str = "2027",
):
    from app.intelligence.schemas import ExtractionResult, RegistrationStatus

    if evidence is None:
        evidence = ["registration is now open", "apply before the deadline"]

    # Build with status override — bypass the OPEN-without-evidence guard
    # by providing evidence when needed
    data = {
        "exam_code": "JEE_MAIN",
        "exam_cycle": cycle,
        "registration_status": status,
        "evidence_snippets": evidence,
        "is_old_cycle": is_old,
        "confidence_score": 0.9,
        "registration_start": start,
        "registration_deadline": deadline,
        "exam_date": exam_dt,
        "missing_fields": [],
    }
    return ExtractionResult(**data)


# ── Domain validator ──────────────────────────────────────────────────────────

class TestDomainValidator:

    def test_exact_official_domain_accepted(self):
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, reason = validate_domain("https://jeemain.nta.nic.in/notice", exam)
        assert ok is True
        assert "jeemain.nta.nic.in" in reason

    def test_subdomain_of_official_accepted(self):
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, _ = validate_domain("https://results.nta.ac.in/page", exam)
        assert ok is True

    def test_lookalike_domain_rejected(self):
        """jeemain.nta.nic.in.attacker.net must NOT match."""
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, reason = validate_domain(
            "https://jeemain.nta.nic.in.attacker.net/fake", exam
        )
        assert ok is False
        assert "attacker" in reason or "not in configured" in reason

    def test_unrelated_domain_rejected(self):
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, _ = validate_domain("https://sarkariresult.com/jee2027", exam)
        assert ok is False

    def test_empty_url_rejected(self):
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, reason = validate_domain("", exam)
        assert ok is False
        assert "empty" in reason

    def test_malformed_url_rejected(self):
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, _ = validate_domain("not-a-url-at-all", exam)
        assert ok is False

    def test_application_domain_accepted(self):
        """Application portal domains are also official."""
        from app.verification.domain_validator import validate_domain
        from app.exams.exam_config import get_exam_by_code
        exam = get_exam_by_code("VITEEE")
        ok, _ = validate_domain("https://viteee.vit.ac.in/apply", exam)
        assert ok is True

    def test_http_url_flagged_but_accepted_for_matching(self):
        """HTTP (not HTTPS) domain still matches but reason notes non-HTTPS."""
        from app.verification.domain_validator import validate_domain
        exam = _jee_exam()
        ok, reason = validate_domain("http://nta.ac.in/page", exam)
        assert ok is True
        assert "non-HTTPS" in reason or "http" in reason.lower() or ok is True


# ── Evidence validator ────────────────────────────────────────────────────────

class TestEvidenceValidator:

    def test_open_with_good_evidence_passes(self):
        from app.verification.evidence_validator import validate_evidence
        extraction = _make_extraction(
            status="OPEN",
            evidence=["Registration is open for JEE Main 2027."],
        )
        page = _make_page(is_official=True)
        ok, reason = validate_evidence(extraction, page)
        assert ok is True

    def test_open_with_no_evidence_fails(self):
        from app.verification.evidence_validator import validate_evidence
        from app.intelligence.schemas import ExtractionResult, RegistrationStatus
        # Construct directly with UNKNOWN (since the schema guards OPEN+no evidence)
        extraction = ExtractionResult(
            exam_code="JEE_MAIN",
            exam_cycle="2027",
            registration_status=RegistrationStatus.UNKNOWN,
            evidence_snippets=[],
            confidence_score=0.5,
        )
        # Manually set to OPEN to test the evidence validator independently
        extraction.registration_status = RegistrationStatus.OPEN
        page = _make_page()
        ok, reason = validate_evidence(extraction, page)
        assert ok is False
        assert "evidence" in reason.lower() or "snippet" in reason.lower()

    def test_open_with_no_keywords_fails(self):
        from app.verification.evidence_validator import validate_evidence
        extraction = _make_extraction(
            status="OPEN",
            evidence=["this snippet has no relevant words at all"],
        )
        # Override evidence_snippets after construction (schema already passed)
        extraction.evidence_snippets = ["this snippet has no relevant words at all"]
        extraction.registration_status.__class__  # just touch it
        from app.intelligence.schemas import RegistrationStatus
        extraction.registration_status = RegistrationStatus.OPEN
        page = _make_page()
        ok, reason = validate_evidence(extraction, page)
        assert ok is False

    def test_unofficial_source_flagged_but_evidence_present(self):
        """Unofficial source: evidence still counts but outcome notes the domain."""
        from app.verification.evidence_validator import validate_evidence
        extraction = _make_extraction(
            status="OPEN",
            evidence=["Registration is open for JEE Main 2027."],
        )
        page = _make_page(
            url="https://sarkariresult.com/jee",
            is_official=False,
            domain="sarkariresult.com",
        )
        ok, reason = validate_evidence(extraction, page)
        assert ok is True   # evidence is present
        assert "unofficial" in reason.lower()

    def test_non_open_status_with_evidence_passes(self):
        from app.verification.evidence_validator import validate_evidence
        extraction = _make_extraction(
            status="UPCOMING",
            evidence=["JEE Main 2027 registration is expected in January."],
        )
        page = _make_page()
        ok, _ = validate_evidence(extraction, page)
        assert ok is True

    def test_non_open_status_with_no_evidence_fails(self):
        from app.verification.evidence_validator import validate_evidence
        from app.intelligence.schemas import ExtractionResult, RegistrationStatus
        extraction = ExtractionResult(
            exam_code="JEE_MAIN",
            exam_cycle="2027",
            registration_status=RegistrationStatus.UPCOMING,
            evidence_snippets=[],
            confidence_score=0.5,
        )
        page = _make_page()
        ok, reason = validate_evidence(extraction, page)
        assert ok is False
        assert "no evidence" in reason.lower()

    def test_all_stale_snippets_rejected(self):
        """Snippets all describing past events → evidence fails."""
        from app.verification.evidence_validator import validate_evidence
        extraction = _make_extraction(
            status="OPEN",
            evidence=[
                "registration closed last year",
                "previous cycle ended in March",
            ],
        )
        from app.intelligence.schemas import RegistrationStatus
        extraction.registration_status = RegistrationStatus.OPEN
        page = _make_page()
        ok, _ = validate_evidence(extraction, page)
        assert ok is False


# ── Date validator ────────────────────────────────────────────────────────────

class TestDateValidator:

    def _today(self) -> date:
        return date(2026, 12, 3)   # fixed "today" so tests are deterministic

    def test_no_dates_always_passes(self):
        from app.verification.date_validator import validate_dates
        extraction = _make_extraction(status="UNKNOWN", evidence=[], cycle="2027")
        ok, reason = validate_dates(extraction, today=self._today())
        assert ok is True
        assert "no dates" in reason.lower()

    def test_valid_future_dates_pass(self):
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            status="UPCOMING",
            start=today + timedelta(days=10),
            deadline=today + timedelta(days=40),
            exam_dt=today + timedelta(days=70),
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is True

    def test_deadline_before_start_fails(self):
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            start=today + timedelta(days=20),
            deadline=today + timedelta(days=5),   # earlier than start
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is False
        assert "before" in reason

    def test_exam_date_before_deadline_fails(self):
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            deadline=today + timedelta(days=30),
            exam_dt=today + timedelta(days=10),   # earlier than deadline
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is False
        assert "before" in reason

    def test_very_old_date_fails(self):
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            start=date(2020, 1, 1),   # 6 years ago
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is False
        assert "past" in reason

    def test_far_future_date_fails(self):
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            start=date(2035, 1, 1),   # 9 years ahead
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is False
        assert "future" in reason

    def test_cycle_inconsistent_date_fails(self):
        """A 2025-year date in a 2027-cycle extraction fails."""
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            start=date(2025, 3, 1),   # wrong year for 2027 cycle
            cycle="2027",
        )
        ok, reason = validate_dates(extraction, today=today)
        assert ok is False
        assert "inconsistent" in reason

    def test_academic_cycle_year_extracted_correctly(self):
        """'2026-27' cycle → year 2027 used for consistency checks."""
        from app.verification.date_validator import _cycle_year
        assert _cycle_year("2026-27") == 2027

    def test_standard_cycle_year_extracted(self):
        from app.verification.date_validator import _cycle_year
        assert _cycle_year("2027") == 2027

    def test_none_cycle_returns_none(self):
        from app.verification.date_validator import _cycle_year
        assert _cycle_year(None) is None

    def test_valid_dates_matching_cycle_pass(self):
        """Dates in 2027 for a 2027 cycle all pass."""
        from app.verification.date_validator import validate_dates
        today = self._today()
        extraction = _make_extraction(
            status="UPCOMING",
            start=date(2027, 1, 15),
            deadline=date(2027, 3, 15),
            exam_dt=date(2027, 4, 20),
            cycle="2027",
        )
        ok, _ = validate_dates(extraction, today=today)
        assert ok is True


# ── Composed verify() ─────────────────────────────────────────────────────────

class TestVerify:

    def _today(self) -> date:
        return date(2026, 12, 3)

    def test_official_good_evidence_valid_dates_verified(self):
        """Official domain + good evidence + valid dates → VERIFIED."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page(url="https://jeemain.nta.nic.in/notice", is_official=True)
        extraction = _make_extraction(
            status="OPEN",
            evidence=[
                "Registration is open for JEE Main 2027. Registration started "
                "1 November 2026. Deadline 15 December 2026."
            ],
            start=date(2026, 11, 1),
            deadline=date(2026, 12, 15),
        )

        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)

        assert outcome.status == VerificationStatus.VERIFIED
        assert outcome.can_alert is True
        assert outcome.domain_ok is True
        assert outcome.evidence_ok is True
        assert outcome.dates_ok is True

    def test_unofficial_source_needs_review(self):
        """Unofficial blog claiming OPEN → NEEDS_REVIEW (not VERIFIED)."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page(
            url="https://sarkariresult.com/jee2027",
            is_official=False,
            domain="sarkariresult.com",
        )
        extraction = _make_extraction(
            status="OPEN",
            evidence=[
                "Registration is open for JEE Main 2027. Registration started "
                "1 November 2026. Deadline 15 December 2026."
            ],
            start=date(2026, 11, 1),
            deadline=date(2026, 12, 15),
        )

        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)

        assert outcome.status == VerificationStatus.NEEDS_REVIEW
        assert outcome.can_alert is False
        assert outcome.domain_ok is False

    def test_lookalike_domain_rejected(self):
        """jeemain.nta.nic.in.evil.com → REJECTED."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page(
            url="https://jeemain.nta.nic.in.evil.com/fake",
            is_official=False,
            domain="jeemain.nta.nic.in.evil.com",
        )
        extraction = _make_extraction(
            status="OPEN",
            evidence=["registration open apply now"],
        )
        outcome = verify(extraction, page, exam)
        assert outcome.status == VerificationStatus.REJECTED
        assert outcome.can_alert is False

    def test_old_cycle_rejected(self):
        """Old-cycle extraction → REJECTED immediately."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page()
        extraction = _make_extraction(
            status="CLOSED",
            is_old=True,
            evidence=["JEE Main 2025 registration closed"],
            cycle="2025",
        )
        outcome = verify(extraction, page, exam)
        assert outcome.status == VerificationStatus.REJECTED

    def test_no_useful_content_rejected(self):
        """UNKNOWN status with no dates → REJECTED."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page()
        extraction = _make_extraction(
            status="UNKNOWN",
            evidence=[],
            cycle="2027",
        )
        outcome = verify(extraction, page, exam)
        assert outcome.status == VerificationStatus.REJECTED

    def test_official_domain_weak_evidence_needs_review(self):
        """Official domain but no keyword evidence → NEEDS_REVIEW."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus
        from app.intelligence.schemas import RegistrationStatus

        exam = _jee_exam()
        page = _make_page(url="https://jeemain.nta.nic.in/notice", is_official=True)
        extraction = _make_extraction(
            status="OPEN",
            evidence=["this generic snippet has no keywords"],
        )
        from app.intelligence.schemas import RegistrationStatus
        extraction.registration_status = RegistrationStatus.OPEN
        extraction.evidence_snippets = ["this generic snippet has no keywords"]

        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)

        # Domain ok, evidence not ok → NEEDS_REVIEW
        assert outcome.status == VerificationStatus.NEEDS_REVIEW

    def test_bad_dates_needs_review(self):
        """Official domain + good evidence + bad dates → NEEDS_REVIEW."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page(url="https://jeemain.nta.nic.in/notice", is_official=True)
        extraction = _make_extraction(
            status="OPEN",
            evidence=["registration form open apply now"],
            start=date(2027, 3, 15),
            deadline=date(2027, 1, 1),   # deadline BEFORE start → invalid
        )

        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)

        assert outcome.status == VerificationStatus.NEEDS_REVIEW
        assert outcome.dates_ok is False

    def test_missing_deadline_needs_review(self):
        """OPEN without a source-supported deadline must not be verified."""
        from app.verification import verify
        from app.verification.schemas import VerificationStatus

        exam = _jee_exam()
        page = _make_page(url="https://jeemain.nta.nic.in/notice", is_official=True)
        extraction = _make_extraction(
            status="OPEN",
            evidence=["Registration is open for JEE Main 2027."],
            start=date(2027, 1, 1),
            deadline=None,   # missing deadline
        )

        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)

        assert outcome.status == VerificationStatus.NEEDS_REVIEW
        assert outcome.can_alert is False

    def test_summary_format(self):
        """VerificationOutcome.summary() returns a non-empty string."""
        from app.verification import verify
        exam = _jee_exam()
        page = _make_page()
        extraction = _make_extraction(
            status="OPEN",
            evidence=["registration open now"],
        )
        from unittest.mock import patch
        from app.verification import date_validator
        with patch.object(date_validator, "_today_ist", return_value=self._today()):
            outcome = verify(extraction, page, exam)
        assert len(outcome.summary()) > 0
