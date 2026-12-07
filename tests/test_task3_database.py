"""
Tests for Task 3: SQLAlchemy models, session factory, and repository.

Unit tests run without a live database — they check model structure,
unique constraints, and session behaviour using mocks/in-process checks.

Integration tests (marked with @pytest.mark.integration) connect to
the real Supabase Postgres and require SUPABASE_DB_URL to be set.
Run with: uv run pytest -m integration
"""

from __future__ import annotations

import uuid

import pytest


# ── Model structure tests (no DB required) ────────────────────────────────────

class TestModelStructure:

    def test_all_models_importable(self):
        """All 11 ORM models import without error."""
        from app.database.models import (
            Exam, Announcement, AnnouncementEvent, ScanHistory,
            Notification, ReminderRecord, UserPreferences,
            UserExamWatchlist, UserExamApplication,
            ConversationMessage, ConversationMemory,
        )
        models = [
            Exam, Announcement, AnnouncementEvent, ScanHistory,
            Notification, ReminderRecord, UserPreferences,
            UserExamWatchlist, UserExamApplication,
            ConversationMessage, ConversationMemory,
        ]
        assert len(models) == 11

    def test_exam_table_name(self):
        from app.database.models import Exam
        assert Exam.__tablename__ == "exams"

    def test_announcement_table_name(self):
        from app.database.models import Announcement
        assert Announcement.__tablename__ == "announcements"

    def test_all_tables_have_expected_names(self):
        from app.database.models import (
            Exam, Announcement, AnnouncementEvent, ScanHistory,
            Notification, ReminderRecord, UserPreferences,
            UserExamWatchlist, UserExamApplication,
            ConversationMessage, ConversationMemory,
        )
        expected = {
            "exams", "announcements", "announcement_events",
            "scan_history", "notifications", "reminder_records",
            "user_preferences", "user_exam_watchlist",
            "user_exam_applications", "conversation_messages",
            "conversation_memory",
        }
        actual = {
            Exam.__tablename__, Announcement.__tablename__,
            AnnouncementEvent.__tablename__, ScanHistory.__tablename__,
            Notification.__tablename__, ReminderRecord.__tablename__,
            UserPreferences.__tablename__, UserExamWatchlist.__tablename__,
            UserExamApplication.__tablename__,
            ConversationMessage.__tablename__,
            ConversationMemory.__tablename__,
        }
        assert actual == expected

    def test_watchlist_unique_constraint_exists(self):
        """user_exam_watchlist has the expected unique constraint."""
        from app.database.models import UserExamWatchlist
        constraint_names = {
            c.name for c in UserExamWatchlist.__table__.constraints
        }
        assert "uq_watchlist_chat_exam_cycle" in constraint_names

    def test_applications_unique_constraint_exists(self):
        """user_exam_applications has the expected unique constraint."""
        from app.database.models import UserExamApplication
        constraint_names = {
            c.name for c in UserExamApplication.__table__.constraints
        }
        assert "uq_applications_chat_exam_cycle" in constraint_names

    def test_notification_dedupe_key_is_unique(self):
        """notifications.dedupe_key column has a unique constraint."""
        from app.database.models import Notification
        from sqlalchemy import inspect
        cols = {c.name: c for c in Notification.__table__.columns}
        assert cols["dedupe_key"].unique

    def test_reminder_dedupe_key_is_unique(self):
        """reminder_records.dedupe_key column has a unique constraint."""
        from app.database.models import ReminderRecord
        from sqlalchemy import inspect
        cols = {c.name: c for c in ReminderRecord.__table__.columns}
        assert cols["dedupe_key"].unique

    def test_exam_code_is_unique(self):
        """exams.code column has a unique constraint."""
        from app.database.models import Exam
        cols = {c.name: c for c in Exam.__table__.columns}
        assert cols["code"].unique

    def test_uuid_primary_keys(self):
        """Every model uses a UUID primary key."""
        from app.database.models import (
            Exam, Announcement, AnnouncementEvent, ScanHistory,
            Notification, ReminderRecord, UserPreferences,
            UserExamWatchlist, UserExamApplication,
            ConversationMessage, ConversationMemory,
        )
        from sqlalchemy.dialects.postgresql import UUID
        for model in [
            Exam, Announcement, AnnouncementEvent, ScanHistory,
            Notification, ReminderRecord, UserPreferences,
            UserExamWatchlist, UserExamApplication,
            ConversationMessage, ConversationMemory,
        ]:
            pk_col = model.__table__.primary_key.columns.values()[0]
            assert isinstance(pk_col.type, UUID), (
                f"{model.__tablename__} primary key is not UUID"
            )

    def test_all_11_tables_in_metadata(self):
        """Base.metadata contains exactly 11 tables."""
        from app.database.models import Base
        assert len(Base.metadata.tables) == 11


# ── Session factory tests (no live DB) ───────────────────────────────────────

class TestSessionFactory:

    def test_session_module_importable(self):
        from app.database import session
        assert hasattr(session, "get_session")
        assert hasattr(session, "get_engine")
        assert hasattr(session, "close_engine")

    def test_get_engine_raises_without_db_url(self, monkeypatch):
        """get_engine() raises ConfigurationError when SUPABASE_DB_URL is empty."""
        import app.database.session as s
        from app.core.exceptions import ConfigurationError

        # Reset cached engine so the factory re-reads settings
        s._engine = None
        s._session_factory = None

        monkeypatch.setattr("app.config.settings.supabase_db_url", "")
        with pytest.raises(ConfigurationError):
            s.get_engine()

        s._engine = None
        s._session_factory = None


# ── Repository tests (no live DB) ────────────────────────────────────────────

class TestRepositoryImports:

    def test_repository_importable(self):
        from app.database.repository import ExamRepository, ScanRepository
        assert ExamRepository is not None
        assert ScanRepository is not None


# ── Integration tests (live Supabase) ────────────────────────────────────────

@pytest.mark.integration
class TestLiveDatabaseIntegration:

    @pytest.mark.asyncio
    async def test_tables_exist_in_supabase(self):
        """All 11 expected tables exist in the live Supabase database."""
        from sqlalchemy import text
        from app.database.session import get_session

        expected = {
            "exams", "announcements", "announcement_events",
            "scan_history", "notifications", "reminder_records",
            "user_preferences", "user_exam_watchlist",
            "user_exam_applications", "conversation_messages",
            "conversation_memory",
        }
        async with get_session() as session:
            result = await session.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            tables = {row[0] for row in result.fetchall()}

        missing = expected - tables
        assert not missing, f"Missing tables in Supabase: {missing}"

    @pytest.mark.asyncio
    async def test_exam_upsert_from_config(self):
        """ExamRepository.upsert_from_config() inserts all 9 exams."""
        from app.database.repository import ExamRepository
        code_to_id = await ExamRepository.upsert_from_config()
        assert len(code_to_id) == 9
        assert "JEE_MAIN" in code_to_id
        assert isinstance(list(code_to_id.values())[0], uuid.UUID)

    @pytest.mark.asyncio
    async def test_exam_upsert_is_idempotent(self):
        """Running upsert_from_config() twice returns the same UUIDs."""
        from app.database.repository import ExamRepository
        first = await ExamRepository.upsert_from_config()
        second = await ExamRepository.upsert_from_config()
        assert first == second

    @pytest.mark.asyncio
    async def test_scan_start_and_finish(self):
        """start_scan + finish_scan records a completed scan row."""
        from app.database.repository import ScanRepository
        from app.database.session import get_session
        from app.database.models import ScanHistory
        from sqlalchemy import select

        scan_id = await ScanRepository.start_scan(None, scan_type="routine")
        assert isinstance(scan_id, uuid.UUID)

        await ScanRepository.finish_scan(
            scan_id, status="completed", results_found=3
        )

        async with get_session() as session:
            result = await session.execute(
                select(ScanHistory).where(ScanHistory.id == scan_id)
            )
            row = result.scalar_one_or_none()

        assert row is not None
        assert row.status == "completed"
        assert row.results_found == 3
        assert row.finished_at is not None
