"""
SQLAlchemy 2.x ORM models for every table in the exam alert system.

All tables use UUID primary keys, timestamptz audit columns, and JSONB
where the schema calls for structured but schema-free data.

Import rule: only database/ modules import from here.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# ── Base ──────────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    """Shared declarative base for all models."""
    pass


# ── Helpers ───────────────────────────────────────────────────────────────────

def _uuid() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    return datetime.utcnow()


# ── Core monitoring tables ────────────────────────────────────────────────────

class Exam(Base):
    """
    One row per configured exam.
    Mirrors exams.yaml but stored in Postgres so the bot can reference
    exams by UUID foreign key and the user can manage watchlists.
    """
    __tablename__ = "exams"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    aliases: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    official_domains: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    application_domains: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    search_queries: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )

    # relationships
    announcements: Mapped[list["Announcement"]] = relationship(back_populates="exam")
    scan_history: Mapped[list["ScanHistory"]] = relationship(back_populates="exam")
    watchlist_entries: Mapped[list["UserExamWatchlist"]] = relationship(back_populates="exam")
    applications: Mapped[list["UserExamApplication"]] = relationship(back_populates="exam")


class Announcement(Base):
    """
    One row per discovered announcement (not per search result).
    A single announcement may be found multiple times; deduplication
    uses content_hash + canonical_url_hash, not URL alone.
    """
    __tablename__ = "announcements"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    exam_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
    )
    exam_cycle: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    announcement_type: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # UPCOMING | OPEN | CLOSED | EXTENDED | CORRECTION_WINDOW |
    # RESULT_ANNOUNCED | UNKNOWN
    registration_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="UNKNOWN"
    )

    registration_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    registration_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    exam_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    official_application_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_domain: Mapped[str | None] = mapped_column(String(256), nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # VERIFIED | NEEDS_REVIEW | REJECTED
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="NEEDS_REVIEW"
    )
    # Legacy rows default false and must be reverified before alert delivery.
    alert_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    confidence_score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)

    # deduplication fingerprints
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    canonical_url_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )

    # relationships
    exam: Mapped["Exam"] = relationship(back_populates="announcements")
    events: Mapped[list["AnnouncementEvent"]] = relationship(back_populates="announcement")
    notifications: Mapped[list["Notification"]] = relationship(back_populates="announcement")
    reminders: Mapped[list["ReminderRecord"]] = relationship(back_populates="announcement")


class AnnouncementEvent(Base):
    """
    Immutable event log for meaningful changes to an announcement.
    Old values are preserved here so nothing is ever silently lost.
    """
    __tablename__ = "announcement_events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    announcement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("announcements.id", ondelete="CASCADE"),
        nullable=False,
    )
    # FIRST_SEEN | STATUS_CHANGED | DEADLINE_EXTENDED | DEADLINE_CHANGED |
    # APPLICATION_LINK_CHANGED
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    old_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    announcement: Mapped["Announcement"] = relationship(back_populates="events")


class ScanHistory(Base):
    """One row per scan run (routine or full)."""
    __tablename__ = "scan_history"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    exam_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("exams.id", ondelete="SET NULL"), nullable=True
    )
    # routine | full
    scan_type: Mapped[str] = mapped_column(String(16), nullable=False, default="routine")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # started | completed | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="started")
    results_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata", JSONB, nullable=True
    )

    exam: Mapped["Exam | None"] = relationship(back_populates="scan_history")


class Notification(Base):
    """
    Outbox table for every notification to be sent (or already sent).
    dedupe_key is unique so the same alert can never be queued twice.
    """
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    announcement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("announcements.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("announcement_events.id", ondelete="SET NULL"),
        nullable=True,
    )
    # REGISTRATION_OPEN | APPLICATION_DEADLINE_REMINDER | DEADLINE_EXTENSION |
    # CORRECTION_WINDOW | ADMIT_CARD | EXAM_DATE_CHANGE | RESULT |
    # OTHER_OFFICIAL_UPDATE
    notification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    telegram_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    telegram_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # PENDING | SENT | FAILED | SUPPRESSED
    delivery_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PENDING"
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    announcement: Mapped["Announcement"] = relationship(back_populates="notifications")


class ReminderRecord(Base):
    """
    Tracks deadline reminders that have been sent so they are never duplicated.
    One row per (announcement, offset_days) combination.
    """
    __tablename__ = "reminder_records"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    announcement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("announcements.id", ondelete="CASCADE"),
        nullable=False,
    )
    reminder_offset_days: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline_snapshot: Mapped[date] = mapped_column(Date, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(256), unique=True, nullable=False)
    # PENDING | SENT | SUPPRESSED
    delivery_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="PENDING"
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    announcement: Mapped["Announcement"] = relationship(back_populates="reminders")


# ── Conversational memory tables ──────────────────────────────────────────────

class UserPreferences(Base):
    """Per-user persistent preferences, keyed by Telegram chat ID."""
    __tablename__ = "user_preferences"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    telegram_chat_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata"
    )
    default_scan_interval_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=6
    )
    notification_preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )


class UserExamWatchlist(Base):
    """
    The user's saved exam watchlist.
    Unique per (telegram_chat_id, exam_id, exam_cycle) so the same exam
    cycle cannot be added twice.
    """
    __tablename__ = "user_exam_watchlist"
    __table_args__ = (
        UniqueConstraint(
            "telegram_chat_id", "exam_id", "exam_cycle",
            name="uq_watchlist_chat_exam_cycle",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    telegram_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    exam_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
    )
    exam_cycle: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # conversation | command | initial_setup
    added_via: Mapped[str] = mapped_column(
        String(32), nullable=False, default="initial_setup"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )

    exam: Mapped["Exam"] = relationship(back_populates="watchlist_entries")


class UserExamApplication(Base):
    """
    Tracks which exams the user has applied for.
    When status = APPLIED, REGISTRATION_OPEN notifications are suppressed
    for that exam + cycle combination.
    Unique per (telegram_chat_id, exam_id, exam_cycle).
    """
    __tablename__ = "user_exam_applications"
    __table_args__ = (
        UniqueConstraint(
            "telegram_chat_id", "exam_id", "exam_cycle",
            name="uq_applications_chat_exam_cycle",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    telegram_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    exam_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
    )
    exam_cycle: Mapped[str] = mapped_column(String(32), nullable=False)
    # APPLIED | NOT_APPLIED | WITHDRAWN | UNKNOWN
    application_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNKNOWN"
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    application_deadline_snapshot: Mapped[date | None] = mapped_column(
        Date, nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )

    exam: Mapped["Exam"] = relationship(back_populates="applications")


class ConversationMessage(Base):
    """
    Raw message log — user and assistant turns.
    Retention: keep last N messages per chat; older rows are pruned.
    """
    __tablename__ = "conversation_messages"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    telegram_chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # user | assistant
    message_role: Mapped[str] = mapped_column(String(16), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ConversationMemory(Base):
    """
    Rolling conversation summary + active context per chat.
    One row per telegram_chat_id (upserted on every update).
    """
    __tablename__ = "conversation_memory"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=_uuid
    )
    telegram_chat_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    active_context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now()
    )
