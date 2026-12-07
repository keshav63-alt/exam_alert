"""
Base repository layer.

All database operations live in repository modules — no other layer
should import SQLAlchemy directly except database/.

This module provides:
  - ExamRepository   : sync exams table with exams.yaml
  - ScanRepository   : record and query scan history
  - BaseRepository   : shared helpers used by later tasks
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.database.models import Exam, ScanHistory, Announcement, AnnouncementEvent, Notification
from app.database.session import get_session

log = get_logger(__name__)


# ── Exam repository ───────────────────────────────────────────────────────────

class ExamRepository:
    """
    Syncs the `exams` table with entries from exams.yaml.
    Called at startup so every exam in YAML has a UUID row in Postgres
    that other tables can foreign-key against.
    """

    @staticmethod
    async def upsert_from_config() -> dict[str, uuid.UUID]:
        """
        Insert or update all active exams from exams.yaml into the DB.
        Returns a mapping of exam_code -> UUID.
        """
        from app.exams.exam_config import get_all_exams

        exams = get_all_exams()
        code_to_id: dict[str, uuid.UUID] = {}

        async with get_session() as session:
            for exam in exams:
                stmt = (
                    pg_insert(Exam)
                    .values(
                        code=exam.code,
                        name=exam.name,
                        aliases=exam.aliases,
                        official_domains=exam.official_domains,
                        application_domains=exam.application_domains,
                        search_queries={
                            "routine": exam.routine_queries,
                            "full": exam.full_queries,
                        },
                        is_active=exam.is_active,
                    )
                    .on_conflict_do_update(
                        index_elements=["code"],
                        set_={
                            "name": exam.name,
                            "aliases": exam.aliases,
                            "official_domains": exam.official_domains,
                            "application_domains": exam.application_domains,
                            "search_queries": {
                                "routine": exam.routine_queries,
                                "full": exam.full_queries,
                            },
                            "is_active": exam.is_active,
                        },
                    )
                    .returning(Exam.id, Exam.code)
                )
                result = await session.execute(stmt)
                row = result.fetchone()
                if row:
                    code_to_id[row.code] = row.id

        log.info("exam_repo.upserted total=%d", len(code_to_id))
        return code_to_id

    @staticmethod
    async def get_by_code(code: str, session: AsyncSession) -> Exam | None:
        result = await session.execute(
            select(Exam).where(Exam.code == code.upper())
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_all_active(session: AsyncSession) -> list[Exam]:
        result = await session.execute(
            select(Exam).where(Exam.is_active == True)  # noqa: E712
        )
        return list(result.scalars().all())


# ── Scan history repository ───────────────────────────────────────────────────

class ScanRepository:
    """Record and query scan history rows."""

    @staticmethod
    async def start_scan(
        exam_id: uuid.UUID | None,
        scan_type: str = "routine",
    ) -> uuid.UUID:
        """
        Insert a 'started' scan record and return its ID.
        Call finish_scan() when the scan completes.
        """
        async with get_session() as session:
            row = ScanHistory(
                exam_id=exam_id,
                scan_type=scan_type,
                status="started",
            )
            session.add(row)
            await session.flush()
            scan_id = row.id
        log.info("scan.started scan_id=%s type=%s", scan_id, scan_type)
        return scan_id

    @staticmethod
    async def finish_scan(
        scan_id: uuid.UUID,
        status: str,
        results_found: int = 0,
        error_message: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Update an existing scan record with its outcome."""
        async with get_session() as session:
            await session.execute(
                update(ScanHistory)
                .where(ScanHistory.id == scan_id)
                .values(
                    status=status,
                    finished_at=datetime.now(timezone.utc),
                    results_found=results_found,
                    error_message=error_message,
                    metadata_=metadata,
                )
            )
        log.info(
            "scan.finished scan_id=%s status=%s results=%d",
            scan_id, status, results_found,
        )

    @staticmethod
    async def get_last_full_scan() -> ScanHistory | None:
        """Return the most recent completed full scan record."""
        async with get_session() as session:
            result = await session.execute(
                select(ScanHistory)
                .where(
                    ScanHistory.scan_type == "full",
                    ScanHistory.status == "completed",
                )
                .order_by(ScanHistory.finished_at.desc())
                .limit(1)
            )
            return result.scalar_one_or_none()

    @staticmethod
    async def get_last_full_attempt() -> ScanHistory | None:
        """Return the latest full scan attempt, including failed/interrupted runs."""
        async with get_session() as session:
            result = await session.execute(
                select(ScanHistory)
                .where(ScanHistory.scan_type == "full")
                .order_by(ScanHistory.started_at.desc())
                .limit(1)
            )
            return result.scalar_one_or_none()

    @staticmethod
    async def get_last_scan_summary(session: AsyncSession) -> dict[str, Any]:
        """Return a brief summary of the most recent scan for /status command."""
        result = await session.execute(
            select(ScanHistory)
            .order_by(ScanHistory.started_at.desc())
            .limit(1)
        )
        row = result.scalar_one_or_none()
        if not row:
            return {"status": "no scans yet"}
        return {
            "scan_type": row.scan_type,
            "status": row.status,
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "results_found": row.results_found,
            "error_message": row.error_message,
        }


# ── Announcement repository ───────────────────────────────────────────────────

class AnnouncementRepository:
    """
    Handles announcement upsert, event creation, and duplicate detection.
    All writes happen inside a single transaction per call.
    """

    @staticmethod
    async def source_is_unchanged(
        exam_id: uuid.UUID, exam_cycle: str, url: str, page_hash: str
    ) -> bool:
        """Skip LLM extraction when the same source text was already processed."""
        from app.database.hashing import canonical_url_hash
        from app.database.models import Announcement
        url_hash = canonical_url_hash(url)
        async with get_session() as session:
            result = await session.execute(
                select(Announcement).where(
                    Announcement.exam_id == exam_id,
                    Announcement.exam_cycle == exam_cycle,
                    Announcement.canonical_url_hash == url_hash,
                )
            )
            row = result.scalar_one_or_none()
            if row is None or row.source_content_hash != page_hash:
                return False
            await session.execute(
                update(Announcement)
                .where(Announcement.id == row.id)
                .values(last_seen_at=datetime.now(timezone.utc))
            )
            return True

    @staticmethod
    async def upsert(
        exam_id: uuid.UUID,
        exam_cycle: str,
        extraction,           # app.intelligence.schemas.ExtractionResult
        page,                 # app.search.schemas.CandidatePage
        verification,         # app.verification.schemas.VerificationOutcome
    ) -> tuple["_AnnRow", bool]:
        """
        Insert a new announcement or update an existing one.

        Returns (announcement_row, is_new).

        Deduplication key: exam_id + exam_cycle + canonical_url_hash.
        Content-change detection: content_hash comparison.

        Events emitted:
          FIRST_SEEN          — new announcement
          STATUS_CHANGED      — registration_status changed
          DEADLINE_CHANGED    — deadline date changed
          DEADLINE_EXTENDED   — deadline moved later (a subset of DEADLINE_CHANGED)
          APPLICATION_LINK_CHANGED — official_application_url changed
        """
        from app.database.models import Announcement, AnnouncementEvent
        from app.database.hashing import (
            content_hash as make_content_hash,
            canonical_url_hash as make_url_hash,
            source_content_hash as make_source_hash,
        )
        from datetime import datetime, timezone

        c_hash = make_content_hash(
            exam_code=extraction.exam_code,
            exam_cycle=exam_cycle,
            registration_status=extraction.registration_status.value,
            registration_start=extraction.registration_start,
            registration_deadline=extraction.registration_deadline,
            exam_date=extraction.exam_date,
            title=extraction.title,
        )
        url_hash = make_url_hash(page.url)
        source_hash = make_source_hash(page.content)
        evidence_text = " | ".join(extraction.evidence_snippets) if extraction.evidence_snippets else None
        now = datetime.now(timezone.utc)

        async with get_session() as session:
            # Look for existing announcement with same exam + cycle + URL
            existing = await session.execute(
                select(Announcement).where(
                    Announcement.exam_id == exam_id,
                    Announcement.exam_cycle == exam_cycle,
                    Announcement.canonical_url_hash == url_hash,
                )
            )
            row = existing.scalar_one_or_none()

            if row is None:
                # ── New announcement ──────────────────────────────────────────
                row = Announcement(
                    exam_id=exam_id,
                    exam_cycle=exam_cycle,
                    title=extraction.title,
                    announcement_type=extraction.announcement_type.value
                        if extraction.announcement_type else None,
                    registration_status=extraction.registration_status.value,
                    registration_start=extraction.registration_start,
                    registration_deadline=extraction.registration_deadline,
                    exam_date=extraction.exam_date,
                    official_application_url=extraction.official_application_url,
                    source_url=page.url,
                    source_domain=page.domain,
                    evidence_text=evidence_text,
                    source_published_at=page.source_published_at,
                    verification_status=verification.status.value,
                    alert_eligible=(
                        verification.status.value == "VERIFIED"
                        and extraction.registration_status.value == "OPEN"
                        and extraction.registration_deadline is not None
                    ),
                    confidence_score=float(extraction.confidence_score),
                    content_hash=c_hash,
                    canonical_url_hash=url_hash,
                    source_content_hash=source_hash,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                session.add(row)
                await session.flush()   # get the UUID

                event = AnnouncementEvent(
                    announcement_id=row.id,
                    event_type="FIRST_SEEN",
                    old_value=None,
                    new_value={
                        "registration_status": extraction.registration_status.value,
                        "registration_deadline": str(extraction.registration_deadline)
                            if extraction.registration_deadline else None,
                    },
                    evidence_text=evidence_text,
                )
                session.add(event)
                log.info(
                    "announcement.created exam=%s cycle=%s status=%s id=%s",
                    extraction.exam_code, exam_cycle,
                    extraction.registration_status.value, row.id,
                )
                return row, True

            # ── Existing announcement — check for meaningful changes ───────────
            events = []

            if row.content_hash == c_hash:
                # Nothing meaningful changed — just update last_seen
                await session.execute(
                    update(Announcement)
                    .where(Announcement.id == row.id)
                    .values(last_seen_at=now)
                    .values(source_content_hash=source_hash)
                    .values(alert_eligible=(
                        verification.status.value == "VERIFIED"
                        and extraction.registration_status.value == "OPEN"
                        and extraction.registration_deadline is not None
                    ))
                )
                log.debug(
                    "announcement.unchanged exam=%s id=%s",
                    extraction.exam_code, row.id,
                )
                return row, False

            # Status changed
            if row.registration_status != extraction.registration_status.value:
                events.append(AnnouncementEvent(
                    announcement_id=row.id,
                    event_type="STATUS_CHANGED",
                    old_value={"registration_status": row.registration_status},
                    new_value={"registration_status": extraction.registration_status.value},
                    evidence_text=evidence_text,
                ))

            # Deadline changed
            new_deadline = extraction.registration_deadline
            old_deadline = row.registration_deadline
            if new_deadline != old_deadline and (new_deadline is not None or old_deadline is not None):
                event_type = "DEADLINE_CHANGED"
                if old_deadline and new_deadline and new_deadline > old_deadline:
                    event_type = "DEADLINE_EXTENDED"
                events.append(AnnouncementEvent(
                    announcement_id=row.id,
                    event_type=event_type,
                    old_value={"registration_deadline": str(old_deadline) if old_deadline else None},
                    new_value={"registration_deadline": str(new_deadline) if new_deadline else None},
                    evidence_text=evidence_text,
                ))

            # Application URL changed
            if (extraction.official_application_url and
                    extraction.official_application_url != row.official_application_url):
                events.append(AnnouncementEvent(
                    announcement_id=row.id,
                    event_type="APPLICATION_LINK_CHANGED",
                    old_value={"official_application_url": row.official_application_url},
                    new_value={"official_application_url": extraction.official_application_url},
                    evidence_text=evidence_text,
                ))

            # Apply updates to the row
            await session.execute(
                update(Announcement)
                .where(Announcement.id == row.id)
                .values(
                    title=extraction.title or row.title,
                    announcement_type=extraction.announcement_type.value
                        if extraction.announcement_type else row.announcement_type,
                    registration_status=extraction.registration_status.value,
                    registration_start=extraction.registration_start or row.registration_start,
                    registration_deadline=extraction.registration_deadline,
                    exam_date=extraction.exam_date or row.exam_date,
                    official_application_url=extraction.official_application_url
                        or row.official_application_url,
                    evidence_text=evidence_text or row.evidence_text,
                    verification_status=verification.status.value,
                    alert_eligible=(
                        verification.status.value == "VERIFIED"
                        and extraction.registration_status.value == "OPEN"
                        and extraction.registration_deadline is not None
                    ),
                    confidence_score=float(extraction.confidence_score),
                    content_hash=c_hash,
                    source_content_hash=source_hash,
                    last_seen_at=now,
                )
            )

            for event in events:
                session.add(event)

            # Reload row for return
            result = await session.execute(
                select(Announcement).where(Announcement.id == row.id)
            )
            row = result.scalar_one()

            log.info(
                "announcement.updated exam=%s cycle=%s status=%s events=%d id=%s",
                extraction.exam_code, exam_cycle,
                extraction.registration_status.value, len(events), row.id,
            )
            return row, False

    @staticmethod
    async def get_open_verified(session: AsyncSession) -> list[Announcement]:
        """Return all VERIFIED OPEN announcements for the /open command."""
        from app.database.models import Announcement
        result = await session.execute(
            select(Announcement).where(
                Announcement.registration_status == "OPEN",
                Announcement.verification_status == "VERIFIED",
                Announcement.alert_eligible.is_(True),
            ).order_by(Announcement.last_seen_at.desc())
        )
        return list(result.scalars().all())

    @staticmethod
    async def get_upcoming_verified(session: AsyncSession) -> list[Announcement]:
        """Return all VERIFIED UPCOMING announcements for the /upcoming command."""
        from app.database.models import Announcement
        result = await session.execute(
            select(Announcement).where(
                Announcement.registration_status == "UPCOMING",
                Announcement.verification_status == "VERIFIED",
            ).order_by(Announcement.registration_start.asc().nulls_last())
        )
        return list(result.scalars().all())

    @staticmethod
    async def get_events_for_announcement(
        announcement_id: uuid.UUID,
        session: AsyncSession,
    ) -> list[AnnouncementEvent]:
        """Return all events for one announcement, oldest first."""
        from app.database.models import AnnouncementEvent
        result = await session.execute(
            select(AnnouncementEvent)
            .where(AnnouncementEvent.announcement_id == announcement_id)
            .order_by(AnnouncementEvent.created_at.asc())
        )
        return list(result.scalars().all())


# type alias for the return type hint in upsert()
_AnnRow = Announcement  # noqa: F821 — defined above in models


# ── Notification outbox repository ────────────────────────────────────────────

class NotificationRepository:
    """
    Enqueues and manages the notification outbox.
    Deduplication is enforced by the UNIQUE constraint on dedupe_key.
    """

    @staticmethod
    async def enqueue(
        announcement_id: uuid.UUID,
        notification_type: str,
        dedupe_key: str,
        telegram_chat_id: str,
        event_id: uuid.UUID | None = None,
    ) -> bool:
        """
        Insert a PENDING notification into the outbox.
        Returns True if inserted, False if the dedupe_key already exists.
        """
        from app.database.models import Notification
        from sqlalchemy.exc import IntegrityError

        async with get_session() as session:
            row = Notification(
                announcement_id=announcement_id,
                event_id=event_id,
                notification_type=notification_type,
                dedupe_key=dedupe_key,
                telegram_chat_id=telegram_chat_id,
                delivery_status="PENDING",
                attempt_count=0,
            )
            session.add(row)
            try:
                await session.flush()
                log.info(
                    "notification.enqueued type=%s key=%s",
                    notification_type, dedupe_key,
                )
                return True
            except IntegrityError:
                await session.rollback()
                log.debug(
                    "notification.duplicate_skipped key=%s", dedupe_key
                )
                return False

    @staticmethod
    async def get_pending(session: AsyncSession) -> list[Notification]:
        """Return all PENDING notifications ordered by creation time."""
        from app.database.models import Notification
        result = await session.execute(
            select(Notification)
            .where(Notification.delivery_status == "PENDING")
            .order_by(Notification.created_at.asc())
        )
        return list(result.scalars().all())

    @staticmethod
    async def mark_sent(
        notification_id: uuid.UUID,
        telegram_message_id: str,
    ) -> None:
        from app.database.models import Notification
        from datetime import datetime, timezone
        async with get_session() as session:
            await session.execute(
                update(Notification)
                .where(Notification.id == notification_id)
                .values(
                    delivery_status="SENT",
                    telegram_message_id=telegram_message_id,
                    sent_at=datetime.now(timezone.utc),
                )
            )

    @staticmethod
    async def mark_failed(
        notification_id: uuid.UUID,
        error: str,
        max_attempts: int = 3,
    ) -> None:
        """
        Increment attempt count and mark FAILED if max_attempts reached.
        Otherwise keep status PENDING so the outbox worker retries.
        """
        from app.database.models import Notification
        async with get_session() as session:
            result = await session.execute(
                select(Notification).where(Notification.id == notification_id)
            )
            row = result.scalar_one_or_none()
            if not row:
                return
            new_count = row.attempt_count + 1
            new_status = "FAILED" if new_count >= max_attempts else "PENDING"
            await session.execute(
                update(Notification)
                .where(Notification.id == notification_id)
                .values(
                    attempt_count=new_count,
                    delivery_status=new_status,
                    last_error=error,
                )
            )

    @staticmethod
    async def mark_suppressed(notification_id: uuid.UUID, reason: str) -> None:
        """Stop retrying a notification that no longer passes safety checks."""
        from app.database.models import Notification
        async with get_session() as session:
            await session.execute(
                update(Notification)
                .where(Notification.id == notification_id)
                .values(delivery_status="SUPPRESSED", last_error=reason[:1000])
            )
