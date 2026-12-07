"""
Tests for Task 8: notification eligibility and outbox worker.

Unit tests run without a live DB by mocking the session/repository.
Integration tests (marked @pytest.mark.integration) use live Supabase.
"""

from __future__ import annotations

import uuid
from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ── Helpers ───────────────────────────────────────────────────────────────────

def _exam_id() -> uuid.UUID:
    return uuid.UUID("00000000-0000-0000-0000-000000000001")


def _make_application(status: str = "APPLIED", cycle: str = "2027"):
    """Return a mock UserExamApplication row."""
    app = MagicMock()
    app.application_status = status
    app.exam_cycle = cycle
    return app


def _make_prefs(disabled_types: list[str] | None = None, deadline_opt_in: bool = False):
    """Return a mock UserPreferences row."""
    prefs = MagicMock()
    prefs.notification_preferences = {}
    if disabled_types:
        prefs.notification_preferences["disabled_types"] = disabled_types
    if deadline_opt_in:
        prefs.notification_preferences["receive_deadline_extensions_after_apply"] = True
    return prefs


def _patch_session(application=None, prefs=None):
    """
    Patch get_session so the eligibility function sees our mock data
    without touching a real database.
    """
    from unittest.mock import AsyncMock, MagicMock, patch
    from contextlib import asynccontextmanager

    mock_session = AsyncMock()

    # Build execute results for application query and prefs query
    app_scalars = MagicMock()
    app_scalars.scalar_one_or_none.return_value = application
    app_result = MagicMock()
    app_result.scalar_one_or_none.return_value = application

    pref_scalars = MagicMock()
    pref_scalars.scalar_one_or_none.return_value = prefs
    pref_result = MagicMock()
    pref_result.scalar_one_or_none.return_value = prefs

    # First execute() call → application, second → prefs
    mock_session.execute = AsyncMock(side_effect=[app_result, pref_result])

    @asynccontextmanager
    async def _mock_get_session():
        yield mock_session

    return patch(
        "app.services.notification_service.get_session",
        new=_mock_get_session,
    )


# ── Eligibility: always-allowed types ────────────────────────────────────────

class TestAlwaysAllowedTypes:

    @pytest.mark.asyncio
    async def test_correction_window_always_allowed(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "CORRECTION_WINDOW"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_admit_card_always_allowed(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "ADMIT_CARD"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_result_always_allowed(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "RESULT"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_exam_date_change_always_allowed(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "EXAM_DATE_CHANGE"
            )
        assert result.allowed is True


# ── Eligibility: suppression when APPLIED ────────────────────────────────────

class TestSuppressionWhenApplied:

    @pytest.mark.asyncio
    async def test_registration_open_suppressed_when_applied(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "REGISTRATION_OPEN"
            )
        assert result.allowed is False
        assert "APPLIED" in result.reason

    @pytest.mark.asyncio
    async def test_deadline_reminder_suppressed_when_applied(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "APPLICATION_DEADLINE_REMINDER"
            )
        assert result.allowed is False

    @pytest.mark.asyncio
    async def test_deadline_extension_suppressed_by_default_when_applied(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("APPLIED"), prefs=_make_prefs()):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "DEADLINE_EXTENSION"
            )
        assert result.allowed is False

    @pytest.mark.asyncio
    async def test_deadline_extension_allowed_when_opted_in(self):
        from app.services.notification_service import is_notification_allowed
        prefs = _make_prefs(deadline_opt_in=True)
        with _patch_session(application=_make_application("APPLIED"), prefs=prefs):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "DEADLINE_EXTENSION"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_registration_open_allowed_when_not_applied(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=_make_application("NOT_APPLIED"), prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "REGISTRATION_OPEN"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_registration_open_allowed_when_no_application_record(self):
        from app.services.notification_service import is_notification_allowed
        with _patch_session(application=None, prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "REGISTRATION_OPEN"
            )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_different_cycle_not_suppressed(self):
        """
        APPLIED for 2027 must NOT suppress REGISTRATION_OPEN for 2028.
        The eligibility check is per (exam_id, exam_cycle) — not per exam alone.
        """
        from app.services.notification_service import is_notification_allowed

        # Application for 2027
        app_2027 = _make_application("APPLIED", cycle="2027")

        # We're querying for cycle 2028 — application query returns None
        with _patch_session(application=None, prefs=None):
            result = await is_notification_allowed(
                "111", _exam_id(), "2028", "REGISTRATION_OPEN"
            )
        assert result.allowed is True


# ── Eligibility: user preference opt-outs ────────────────────────────────────

class TestUserPreferenceOptOut:

    @pytest.mark.asyncio
    async def test_type_in_disabled_list_blocked(self):
        from app.services.notification_service import is_notification_allowed
        prefs = _make_prefs(disabled_types=["OTHER_OFFICIAL_UPDATE"])
        with _patch_session(application=None, prefs=prefs):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "OTHER_OFFICIAL_UPDATE"
            )
        assert result.allowed is False
        assert "disabled" in result.reason

    @pytest.mark.asyncio
    async def test_type_not_in_disabled_list_allowed(self):
        from app.services.notification_service import is_notification_allowed
        prefs = _make_prefs(disabled_types=["RESULT"])
        with _patch_session(application=None, prefs=prefs):
            result = await is_notification_allowed(
                "111", _exam_id(), "2027", "REGISTRATION_OPEN"
            )
        assert result.allowed is True


# ── Message formatter ─────────────────────────────────────────────────────────

class TestMessageFormatter:

    def _make_ann(
        self,
        status: str = "OPEN",
        cycle: str = "2027",
        title: str = "JEE Main 2027",
        deadline: date | None = date(2027, 3, 15),
        app_url: str | None = "https://jeemain.nta.nic.in/apply",
        source_url: str = "https://jeemain.nta.nic.in/notice",
    ):
        ann = MagicMock()
        ann.registration_status = status
        ann.exam_cycle = cycle
        ann.title = title
        ann.registration_start = date(2027, 1, 1)
        ann.registration_deadline = deadline
        ann.exam_date = date(2027, 4, 10)
        ann.official_application_url = app_url
        ann.source_url = source_url
        return ann

    def test_registration_open_message_has_header(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "REGISTRATION OPEN" in msg

    def test_message_contains_cycle(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "2027" in msg

    def test_message_contains_deadline(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "2027-03-15" in msg

    def test_message_contains_application_link(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "jeemain.nta.nic.in/apply" in msg

    def test_message_contains_source_link(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "jeemain.nta.nic.in/notice" in msg

    def test_message_no_deadline_when_none(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(deadline=None), "REGISTRATION_OPEN")
        assert "Deadline" not in msg

    def test_html_special_chars_escaped(self):
        from app.services.notification_service import _format_alert
        ann = self._make_ann(title="<JEE> & 'Main'")
        msg = _format_alert(ann, "REGISTRATION_OPEN")
        assert "<JEE>" not in msg
        assert "&lt;JEE&gt;" in msg

    def test_different_types_have_different_headers(self):
        from app.services.notification_service import _format_alert
        ann = self._make_ann()
        types = [
            "REGISTRATION_OPEN", "APPLICATION_DEADLINE_REMINDER",
            "DEADLINE_EXTENSION", "CORRECTION_WINDOW",
            "ADMIT_CARD", "EXAM_DATE_CHANGE", "RESULT",
        ]
        messages = [_format_alert(ann, t) for t in types]
        # All messages should be distinct in their header line
        headers = [m.split("\n")[0] for m in messages]
        assert len(set(headers)) == len(types)

    def test_verification_disclaimer_always_present(self):
        from app.services.notification_service import _format_alert
        msg = _format_alert(self._make_ann(), "REGISTRATION_OPEN")
        assert "verify" in msg.lower()


# ── Outbox worker ─────────────────────────────────────────────────────────────

class TestOutboxWorker:

    def _make_notif(self, notif_id: uuid.UUID | None = None):
        n = MagicMock(spec=Notification)
        n.id = notif_id or uuid.uuid4()
        n.announcement_id = uuid.uuid4()
        n.notification_type = "REGISTRATION_OPEN"
        n.telegram_chat_id = "12345"
        n.delivery_status = "PENDING"
        return n

    @pytest.mark.asyncio
    async def test_outbox_sends_pending_notifications(self):
        from app.services.notification_service import process_outbox

        notif = self._make_notif()
        sent_calls = []

        async def _send(chat_id, text):
            sent_calls.append((chat_id, text))
            return "tg-99"

        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def _mock_session():
            session = AsyncMock()
            yield session

        # Patch get_pending to return one notification
        with patch(
            "app.services.notification_service.NotificationRepository.get_pending",
            new=AsyncMock(return_value=[notif])
        ), patch(
            "app.services.notification_service._build_message",
            new=AsyncMock(return_value="<b>Test message</b>"),
        ), patch(
            "app.services.notification_service.NotificationRepository.mark_sent",
            new=AsyncMock(),
        ), patch(
            "app.services.notification_service.get_session",
            new=_mock_session,
        ):
            counts = await process_outbox(send_fn=_send)

        assert counts["sent"] == 1
        assert counts["failed"] == 0
        assert len(sent_calls) == 1

    @pytest.mark.asyncio
    async def test_outbox_handles_send_failure(self):
        from app.services.notification_service import process_outbox

        notif = self._make_notif()

        async def _failing_send(chat_id, text):
            raise ConnectionError("Telegram unreachable")

        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def _mock_session():
            session = AsyncMock()
            yield session

        with patch(
            "app.services.notification_service.NotificationRepository.get_pending",
            new=AsyncMock(return_value=[notif])
        ), patch(
            "app.services.notification_service._build_message",
            new=AsyncMock(return_value="<b>Test</b>"),
        ), patch(
            "app.services.notification_service.NotificationRepository.mark_failed",
            new=AsyncMock(),
        ) as mock_failed, patch(
            "app.services.notification_service.get_session",
            new=_mock_session,
        ):
            counts = await process_outbox(send_fn=_failing_send)

        assert counts["sent"] == 0
        assert counts["failed"] == 1
        mock_failed.assert_called_once()

    @pytest.mark.asyncio
    async def test_outbox_empty_returns_zero_counts(self):
        from app.services.notification_service import process_outbox

        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def _mock_session():
            session = AsyncMock()
            yield session

        with patch(
            "app.services.notification_service.NotificationRepository.get_pending",
            new=AsyncMock(return_value=[])
        ), patch(
            "app.services.notification_service.get_session",
            new=_mock_session,
        ):
            counts = await process_outbox(send_fn=AsyncMock())

        assert counts == {"sent": 0, "failed": 0, "skipped": 0}

    @pytest.mark.asyncio
    async def test_outbox_respects_max_per_run(self):
        from app.services.notification_service import process_outbox

        notifs = [self._make_notif() for _ in range(10)]
        sent_ids = []

        async def _send(chat_id, text):
            sent_ids.append(chat_id)
            return "tg-1"

        from contextlib import asynccontextmanager
        @asynccontextmanager
        async def _mock_session():
            session = AsyncMock()
            yield session

        with patch(
            "app.services.notification_service.NotificationRepository.get_pending",
            new=AsyncMock(return_value=notifs)
        ), patch(
            "app.services.notification_service._build_message",
            new=AsyncMock(return_value="<b>Msg</b>"),
        ), patch(
            "app.services.notification_service.NotificationRepository.mark_sent",
            new=AsyncMock(),
        ), patch(
            "app.services.notification_service.get_session",
            new=_mock_session,
        ):
            counts = await process_outbox(send_fn=_send, max_per_run=3)

        assert counts["sent"] == 3


# ── NotificationType constants ────────────────────────────────────────────────

class TestNotificationTypeConstants:

    def test_all_expected_types_defined(self):
        from app.services.notification_service import NotificationType
        expected = {
            "REGISTRATION_OPEN", "APPLICATION_DEADLINE_REMINDER",
            "DEADLINE_EXTENSION", "CORRECTION_WINDOW", "ADMIT_CARD",
            "EXAM_DATE_CHANGE", "RESULT", "OTHER_OFFICIAL_UPDATE",
        }
        actual = {v for k, v in vars(NotificationType).items()
                  if not k.startswith("_")}
        assert expected == actual


# ── Integration tests ─────────────────────────────────────────────────────────

@pytest.mark.integration
class TestEligibilityIntegration:
    """Live Supabase integration tests for eligibility checks."""

    async def _setup(self) -> tuple[uuid.UUID, uuid.UUID]:
        """Return (exam_id, announcement_id) using real DB rows."""
        from app.database.repository import ExamRepository, AnnouncementRepository
        from app.search.schemas import CandidatePage
        from app.intelligence.schemas import ExtractionResult, RegistrationStatus, AnnouncementType
        from app.verification.schemas import VerificationOutcome, VerificationStatus

        code_to_id = await ExamRepository.upsert_from_config()
        exam_id = code_to_id["JEE_MAIN"]
        unique_url = f"https://jeemain.nta.nic.in/notif8-{uuid.uuid4().hex[:8]}"

        page = CandidatePage(
            exam_code="JEE_MAIN", url=unique_url, domain="jeemain.nta.nic.in",
            content="Registration is open " * 10, is_official=True,
        )
        extraction = ExtractionResult(
            exam_code="JEE_MAIN", exam_cycle="2027",
            registration_status=RegistrationStatus.OPEN,
            evidence_snippets=["registration is now open"],
            confidence_score=0.9,
        )
        outcome = VerificationOutcome(
            status=VerificationStatus.VERIFIED,
            domain_ok=True, evidence_ok=True, dates_ok=True,
        )
        row, _ = await AnnouncementRepository.upsert(
            exam_id=exam_id, exam_cycle="2027",
            extraction=extraction, page=page, verification=outcome,
        )
        return exam_id, row.id

    @pytest.mark.asyncio
    async def test_no_application_record_allows_open(self):
        """With no application record, REGISTRATION_OPEN is always allowed."""
        from app.services.notification_service import is_notification_allowed
        exam_id, _ = await self._setup()
        # Use a unique chat_id that definitely has no application record
        result = await is_notification_allowed(
            f"test-chat-{uuid.uuid4().hex[:8]}", exam_id, "2027", "REGISTRATION_OPEN"
        )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_applied_suppresses_open_live(self):
        """After marking APPLIED in DB, REGISTRATION_OPEN is suppressed."""
        from app.services.notification_service import is_notification_allowed
        from app.database.session import get_session
        from app.database.models import UserExamApplication
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        exam_id, _ = await self._setup()
        chat_id = f"test-chat-{uuid.uuid4().hex[:8]}"

        # Insert APPLIED record
        async with get_session() as session:
            await session.execute(
                pg_insert(UserExamApplication)
                .values(
                    telegram_chat_id=chat_id,
                    exam_id=exam_id,
                    exam_cycle="2027",
                    application_status="APPLIED",
                )
                .on_conflict_do_nothing()
            )

        result = await is_notification_allowed(
            chat_id, exam_id, "2027", "REGISTRATION_OPEN"
        )
        assert result.allowed is False
        assert "APPLIED" in result.reason

    @pytest.mark.asyncio
    async def test_applied_does_not_suppress_correction_window_live(self):
        """CORRECTION_WINDOW is delivered even when APPLIED."""
        from app.services.notification_service import is_notification_allowed
        from app.database.session import get_session
        from app.database.models import UserExamApplication
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        exam_id, _ = await self._setup()
        chat_id = f"test-chat-{uuid.uuid4().hex[:8]}"

        async with get_session() as session:
            await session.execute(
                pg_insert(UserExamApplication)
                .values(
                    telegram_chat_id=chat_id,
                    exam_id=exam_id,
                    exam_cycle="2027",
                    application_status="APPLIED",
                )
                .on_conflict_do_nothing()
            )

        result = await is_notification_allowed(
            chat_id, exam_id, "2027", "CORRECTION_WINDOW"
        )
        assert result.allowed is True

    @pytest.mark.asyncio
    async def test_different_cycle_not_suppressed_live(self):
        """APPLIED for 2027 does NOT suppress 2028 REGISTRATION_OPEN."""
        from app.services.notification_service import is_notification_allowed
        from app.database.session import get_session
        from app.database.models import UserExamApplication
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        exam_id, _ = await self._setup()
        chat_id = f"test-chat-{uuid.uuid4().hex[:8]}"

        # Mark APPLIED for 2027
        async with get_session() as session:
            await session.execute(
                pg_insert(UserExamApplication)
                .values(
                    telegram_chat_id=chat_id,
                    exam_id=exam_id,
                    exam_cycle="2027",
                    application_status="APPLIED",
                )
                .on_conflict_do_nothing()
            )

        # Query for 2028 — should not be suppressed
        result = await is_notification_allowed(
            chat_id, exam_id, "2028", "REGISTRATION_OPEN"
        )
        assert result.allowed is True


# Fix the Notification import used in TestOutboxWorker
from app.database.models import Notification  # noqa: E402
