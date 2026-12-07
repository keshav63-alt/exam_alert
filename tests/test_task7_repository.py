"""
Tests for Task 7: announcement upsert, event history, deduplication,
hashing, and notification outbox.

Unit tests cover hashing and logic without a live DB.
Integration tests (marked @pytest.mark.integration) run against Supabase.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_extraction(
    exam_code: str = "JEE_MAIN",
    cycle: str = "2027",
    status: str = "OPEN",
    start: date | None = date(2027, 1, 1),
    deadline: date | None = date(2027, 3, 15),
    exam_dt: date | None = date(2027, 4, 10),
    title: str = "JEE Main 2027 Registration Open",
    app_url: str | None = "https://jeemain.nta.nic.in/apply",
    evidence: list[str] | None = None,
):
    from app.intelligence.schemas import ExtractionResult, RegistrationStatus, AnnouncementType
    return ExtractionResult(
        exam_code=exam_code,
        exam_cycle=cycle,
        title=title,
        announcement_type=AnnouncementType.REGISTRATION_OPEN,
        registration_status=status,
        registration_start=start,
        registration_deadline=deadline,
        exam_date=exam_dt,
        official_application_url=app_url,
        evidence_snippets=evidence or ["registration is now open", "apply before deadline"],
        missing_fields=[],
        is_old_cycle=False,
        confidence_score=0.9,
    )


def _make_page(
    url: str = "https://jeemain.nta.nic.in/notice",
    domain: str = "jeemain.nta.nic.in",
    is_official: bool = True,
):
    from app.search.schemas import CandidatePage
    return CandidatePage(
        exam_code="JEE_MAIN",
        url=url,
        domain=domain,
        title="JEE Main 2027 Official Notice",
        content="Registration is open for JEE Main 2027. Apply now. " * 5,
        is_official=is_official,
    )


def _make_outcome(verified: bool = True):
    from app.verification.schemas import VerificationOutcome, VerificationStatus
    return VerificationOutcome(
        status=VerificationStatus.VERIFIED if verified else VerificationStatus.NEEDS_REVIEW,
        domain_ok=verified,
        evidence_ok=verified,
        dates_ok=verified,
        reasons=["test"],
    )


# ── Hashing tests (no DB) ─────────────────────────────────────────────────────

class TestHashing:

    def test_same_inputs_same_hash(self):
        from app.database.hashing import content_hash
        h1 = content_hash("JEE_MAIN", "2027", "OPEN", date(2027,1,1), date(2027,3,15), None, "Title")
        h2 = content_hash("JEE_MAIN", "2027", "OPEN", date(2027,1,1), date(2027,3,15), None, "Title")
        assert h1 == h2

    def test_different_status_different_hash(self):
        from app.database.hashing import content_hash
        h1 = content_hash("JEE_MAIN", "2027", "OPEN",     date(2027,1,1), date(2027,3,15), None, "T")
        h2 = content_hash("JEE_MAIN", "2027", "UPCOMING", date(2027,1,1), date(2027,3,15), None, "T")
        assert h1 != h2

    def test_different_deadline_different_hash(self):
        from app.database.hashing import content_hash
        h1 = content_hash("JEE_MAIN", "2027", "OPEN", date(2027,1,1), date(2027,3,15), None, "T")
        h2 = content_hash("JEE_MAIN", "2027", "OPEN", date(2027,1,1), date(2027,3,20), None, "T")
        assert h1 != h2

    def test_none_cycle_handled(self):
        from app.database.hashing import content_hash
        h = content_hash("JEE_MAIN", None, "OPEN", None, None, None, None)
        assert isinstance(h, str) and len(h) == 16

    def test_url_hash_deterministic(self):
        from app.database.hashing import canonical_url_hash
        assert canonical_url_hash("https://nta.ac.in/page") == canonical_url_hash("https://nta.ac.in/page")

    def test_url_hash_case_insensitive(self):
        from app.database.hashing import canonical_url_hash
        assert canonical_url_hash("https://NTA.AC.IN/page") == canonical_url_hash("https://nta.ac.in/page")

    def test_url_hash_different_urls_different_hashes(self):
        from app.database.hashing import canonical_url_hash
        assert canonical_url_hash("https://nta.ac.in/a") != canonical_url_hash("https://nta.ac.in/b")

    def test_hash_length_is_16(self):
        from app.database.hashing import content_hash, canonical_url_hash
        assert len(content_hash("X","2027","OPEN",None,None,None,None)) == 16
        assert len(canonical_url_hash("https://example.com")) == 16


# ── Repository import tests (no DB) ──────────────────────────────────────────

class TestRepositoryImports:

    def test_announcement_repository_importable(self):
        from app.database.repository import AnnouncementRepository
        assert AnnouncementRepository is not None

    def test_notification_repository_importable(self):
        from app.database.repository import NotificationRepository
        assert NotificationRepository is not None


# ── Integration tests (live Supabase) ────────────────────────────────────────

@pytest.mark.integration
class TestAnnouncementRepositoryIntegration:

    async def _ensure_exam_id(self) -> uuid.UUID:
        """Ensure JEE_MAIN exists in exams table, return its UUID."""
        from app.database.repository import ExamRepository
        code_to_id = await ExamRepository.upsert_from_config()
        return code_to_id["JEE_MAIN"]

    @pytest.mark.asyncio
    async def test_upsert_creates_new_announcement(self):
        """First upsert creates the announcement and a FIRST_SEEN event."""
        from app.database.repository import AnnouncementRepository
        from app.database.session import get_session
        from app.database.models import AnnouncementEvent
        from sqlalchemy import select

        exam_id = await self._ensure_exam_id()
        # Use a unique URL per test run so we don't collide with prior test data
        unique_url = f"https://jeemain.nta.nic.in/test-{uuid.uuid4().hex[:8]}"
        page = _make_page(url=unique_url)
        extraction = _make_extraction()
        outcome = _make_outcome(verified=True)

        row, is_new = await AnnouncementRepository.upsert(
            exam_id=exam_id,
            exam_cycle="2027",
            extraction=extraction,
            page=page,
            verification=outcome,
        )

        assert is_new is True
        assert row.id is not None
        assert row.registration_status == "OPEN"
        assert row.verification_status == "VERIFIED"

        # Verify FIRST_SEEN event was created
        async with get_session() as session:
            result = await session.execute(
                select(AnnouncementEvent)
                .where(AnnouncementEvent.announcement_id == row.id)
            )
            events = result.scalars().all()

        assert len(events) == 1
        assert events[0].event_type == "FIRST_SEEN"

    @pytest.mark.asyncio
    async def test_upsert_same_content_no_new_event(self):
        """
        Upserting the same content twice does NOT create duplicate events.
        """
        from app.database.repository import AnnouncementRepository
        from app.database.session import get_session
        from app.database.models import AnnouncementEvent
        from sqlalchemy import select

        exam_id = await self._ensure_exam_id()
        unique_url = f"https://jeemain.nta.nic.in/test-{uuid.uuid4().hex[:8]}"
        page = _make_page(url=unique_url)
        extraction = _make_extraction()
        outcome = _make_outcome()

        row1, is_new1 = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=extraction, page=page, verification=outcome,
        )
        row2, is_new2 = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=extraction, page=page, verification=outcome,
        )

        assert is_new1 is True
        assert is_new2 is False
        assert row1.id == row2.id

        # Still only one event (FIRST_SEEN)
        async with get_session() as session:
            result = await session.execute(
                select(AnnouncementEvent)
                .where(AnnouncementEvent.announcement_id == row1.id)
            )
            events = result.scalars().all()
        assert len(events) == 1

    @pytest.mark.asyncio
    async def test_upsert_status_change_creates_event(self):
        """UPCOMING → OPEN creates a STATUS_CHANGED event."""
        from app.database.repository import AnnouncementRepository
        from app.database.session import get_session
        from app.database.models import AnnouncementEvent
        from sqlalchemy import select

        exam_id = await self._ensure_exam_id()
        unique_url = f"https://jeemain.nta.nic.in/test-{uuid.uuid4().hex[:8]}"
        page = _make_page(url=unique_url)

        # First: UPCOMING
        row1, _ = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(status="UPCOMING", evidence=["upcoming soon"]),
            page=page, verification=_make_outcome(),
        )

        # Second: OPEN
        row2, _ = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(status="OPEN"),
            page=page, verification=_make_outcome(),
        )

        assert row1.id == row2.id

        async with get_session() as session:
            result = await session.execute(
                select(AnnouncementEvent)
                .where(AnnouncementEvent.announcement_id == row1.id)
                .order_by(AnnouncementEvent.created_at.asc())
            )
            events = result.scalars().all()

        event_types = [e.event_type for e in events]
        assert "FIRST_SEEN" in event_types
        assert "STATUS_CHANGED" in event_types

    @pytest.mark.asyncio
    async def test_upsert_deadline_extension_creates_event(self):
        """Moving deadline later creates a DEADLINE_EXTENDED event."""
        from app.database.repository import AnnouncementRepository
        from app.database.session import get_session
        from app.database.models import AnnouncementEvent
        from sqlalchemy import select

        exam_id = await self._ensure_exam_id()
        unique_url = f"https://jeemain.nta.nic.in/test-{uuid.uuid4().hex[:8]}"
        page = _make_page(url=unique_url)

        # First insert with deadline March 15
        await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(deadline=date(2027, 3, 15)),
            page=page, verification=_make_outcome(),
        )

        # Second insert with deadline March 25 (extended)
        row, _ = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(deadline=date(2027, 3, 25)),
            page=page, verification=_make_outcome(),
        )

        async with get_session() as session:
            result = await session.execute(
                select(AnnouncementEvent)
                .where(AnnouncementEvent.announcement_id == row.id)
                .order_by(AnnouncementEvent.created_at.asc())
            )
            events = result.scalars().all()

        event_types = [e.event_type for e in events]
        assert "DEADLINE_EXTENDED" in event_types

        # Old value preserved in event
        ext_event = next(e for e in events if e.event_type == "DEADLINE_EXTENDED")
        assert ext_event.old_value["registration_deadline"] == "2027-03-15"
        assert ext_event.new_value["registration_deadline"] == "2027-03-25"

    @pytest.mark.asyncio
    async def test_upsert_different_urls_different_announcements(self):
        """Two different URLs for same exam + cycle are stored as separate rows."""
        from app.database.repository import AnnouncementRepository

        exam_id = await self._ensure_exam_id()
        base = uuid.uuid4().hex[:8]

        row1, new1 = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(),
            page=_make_page(url=f"https://jeemain.nta.nic.in/test-{base}-a"),
            verification=_make_outcome(),
        )
        row2, new2 = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(),
            page=_make_page(url=f"https://jeemain.nta.nic.in/test-{base}-b"),
            verification=_make_outcome(),
        )

        assert new1 is True
        assert new2 is True
        assert row1.id != row2.id


@pytest.mark.integration
class TestNotificationRepositoryIntegration:

    async def _get_announcement_id(self) -> uuid.UUID:
        """Create a fresh announcement and return its ID."""
        from app.database.repository import ExamRepository, AnnouncementRepository
        code_to_id = await ExamRepository.upsert_from_config()
        exam_id = code_to_id["JEE_MAIN"]
        unique_url = f"https://jeemain.nta.nic.in/notif-{uuid.uuid4().hex[:8]}"
        row, _ = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=_make_extraction(),
            page=_make_page(url=unique_url),
            verification=_make_outcome(),
        )
        return row.id

    @pytest.mark.asyncio
    async def test_enqueue_notification(self):
        """Enqueuing a new notification returns True and stores PENDING row."""
        from app.database.repository import NotificationRepository
        from app.database.session import get_session
        from app.database.models import Notification
        from sqlalchemy import select

        ann_id = await self._get_announcement_id()
        dedupe_key = f"test-open-{uuid.uuid4().hex[:8]}"

        inserted = await NotificationRepository.enqueue(
            announcement_id=ann_id,
            notification_type="REGISTRATION_OPEN",
            dedupe_key=dedupe_key,
            telegram_chat_id="12345",
        )
        assert inserted is True

        async with get_session() as session:
            result = await session.execute(
                select(Notification).where(Notification.dedupe_key == dedupe_key)
            )
            row = result.scalar_one_or_none()

        assert row is not None
        assert row.delivery_status == "PENDING"
        assert row.attempt_count == 0

    @pytest.mark.asyncio
    async def test_enqueue_duplicate_returns_false(self):
        """Enqueueing the same dedupe_key twice returns False on second call."""
        from app.database.repository import NotificationRepository

        ann_id = await self._get_announcement_id()
        key = f"test-dup-{uuid.uuid4().hex[:8]}"

        first  = await NotificationRepository.enqueue(ann_id, "REGISTRATION_OPEN", key, "111")
        second = await NotificationRepository.enqueue(ann_id, "REGISTRATION_OPEN", key, "111")

        assert first  is True
        assert second is False

    @pytest.mark.asyncio
    async def test_mark_sent_updates_status(self):
        """mark_sent() sets delivery_status=SENT and stores message_id."""
        from app.database.repository import NotificationRepository
        from app.database.session import get_session
        from app.database.models import Notification
        from sqlalchemy import select

        ann_id = await self._get_announcement_id()
        key = f"test-sent-{uuid.uuid4().hex[:8]}"

        await NotificationRepository.enqueue(ann_id, "REGISTRATION_OPEN", key, "222")

        async with get_session() as session:
            result = await session.execute(
                select(Notification).where(Notification.dedupe_key == key)
            )
            notif = result.scalar_one()

        await NotificationRepository.mark_sent(notif.id, "tg-msg-999")

        async with get_session() as session:
            result = await session.execute(
                select(Notification).where(Notification.id == notif.id)
            )
            updated = result.scalar_one()

        assert updated.delivery_status == "SENT"
        assert updated.telegram_message_id == "tg-msg-999"
        assert updated.sent_at is not None

    @pytest.mark.asyncio
    async def test_mark_failed_increments_count(self):
        """mark_failed() increments attempt_count; stays PENDING below max."""
        from app.database.repository import NotificationRepository
        from app.database.session import get_session
        from app.database.models import Notification
        from sqlalchemy import select

        ann_id = await self._get_announcement_id()
        key = f"test-fail-{uuid.uuid4().hex[:8]}"

        await NotificationRepository.enqueue(ann_id, "REGISTRATION_OPEN", key, "333")

        async with get_session() as session:
            result = await session.execute(
                select(Notification).where(Notification.dedupe_key == key)
            )
            notif = result.scalar_one()

        # First failure — still PENDING
        await NotificationRepository.mark_failed(notif.id, "timeout", max_attempts=3)
        async with get_session() as session:
            result = await session.execute(select(Notification).where(Notification.id == notif.id))
            row = result.scalar_one()
        assert row.attempt_count == 1
        assert row.delivery_status == "PENDING"

        # Second failure — still PENDING
        await NotificationRepository.mark_failed(notif.id, "timeout", max_attempts=3)
        async with get_session() as session:
            result = await session.execute(select(Notification).where(Notification.id == notif.id))
            row = result.scalar_one()
        assert row.attempt_count == 2
        assert row.delivery_status == "PENDING"

        # Third failure — now FAILED
        await NotificationRepository.mark_failed(notif.id, "timeout", max_attempts=3)
        async with get_session() as session:
            result = await session.execute(select(Notification).where(Notification.id == notif.id))
            row = result.scalar_one()
        assert row.attempt_count == 3
        assert row.delivery_status == "FAILED"
        assert row.last_error == "timeout"
