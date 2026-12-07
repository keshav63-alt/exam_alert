"""Restart-aware APScheduler jobs for monitoring and reminders."""
from __future__ import annotations

from datetime import datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select

from app.config import settings
from app.core.logging import get_logger
from app.database.models import Announcement, ReminderRecord, Exam
from app.database.repository import ScanRepository
from app.database.session import get_session
from app.exams.query_builder import ScanMode

log = get_logger(__name__)
_scheduler: AsyncIOScheduler | None = None


async def full_scan_job() -> None:
    from app.services.monitoring_service import run_scan
    for attempt in range(3):
        try:
            outcome = await run_scan(ScanMode.FULL)
            if outcome.get("status") == "completed":
                await send_periodic_exam_digest()
                return
            error = outcome.get("error_message", "full scan did not complete")
            if "429" in error or "rate limit" in error.casefold():
                log.warning("full_scan.deferred reason=provider_quota_limit")
                return
            raise RuntimeError(error)
        except Exception:
            log.exception("full_scan.failed attempt=%d", attempt + 1)
            if attempt < 2:
                import asyncio
                await asyncio.sleep(60 * (attempt + 1))


async def send_periodic_exam_digest() -> None:
    """Send saved verified open/upcoming details after the full scan."""
    from app.config import settings
    from app.database.models import Announcement, Exam, UserExamApplication, UserExamWatchlist
    from app.database.session import get_session
    from app.services.monitoring_service import _telegram_send

    chat_id = settings.telegram_chat_id
    if not chat_id:
        log.warning("exam_digest.skipped reason=telegram_chat_id_missing")
        return

    async with get_session() as session:
        watch_result = await session.execute(
            select(UserExamWatchlist.exam_id, UserExamWatchlist.exam_cycle).where(
                UserExamWatchlist.telegram_chat_id == chat_id,
                UserExamWatchlist.is_active.is_(True),
            )
        )
        watched = set(watch_result.all())
        applied_result = await session.execute(
            select(UserExamApplication.exam_id, UserExamApplication.exam_cycle).where(
                UserExamApplication.telegram_chat_id == chat_id,
                UserExamApplication.application_status == "APPLIED",
            )
        )
        applied = set(applied_result.all())
        result = await session.execute(
            select(Announcement, Exam)
            .join(Exam, Exam.id == Announcement.exam_id)
            .where(
                Announcement.verification_status == "VERIFIED",
                Announcement.registration_status.in_(["OPEN", "UPCOMING"]),
            )
            .order_by(Announcement.registration_deadline.asc().nulls_last())
        )
        rows = [
            (announcement, exam)
            for announcement, exam in result.all()
            if (announcement.exam_id, announcement.exam_cycle) in watched
            and (announcement.exam_id, announcement.exam_cycle) not in applied
            and (announcement.registration_status != "OPEN" or announcement.alert_eligible)
        ]

    header = "📋 <b>7-day verified exam details</b>"
    if not rows:
        await _telegram_send(
            chat_id,
            header + "\n\nNo verified open or upcoming registrations were found for your active watchlist.",
        )
        return

    messages: list[str] = []
    for announcement, exam in rows:
        title = "🚨 <b>EXAM REGISTRATION OPEN</b>" if announcement.registration_status == "OPEN" else "📅 <b>UPCOMING REGISTRATION</b>"
        lines = [
            title,
            f"<b>Exam:</b> {escape(exam.name)}",
            f"<b>Cycle:</b> {escape(announcement.exam_cycle)}",
            f"<b>Status:</b> {escape(announcement.registration_status)}",
        ]
        if announcement.registration_start:
            lines.append(f"<b>Registration start:</b> {announcement.registration_start.isoformat()}")
        if announcement.registration_deadline:
            lines.append(f"<b>Deadline:</b> {announcement.registration_deadline.isoformat()}")
        if announcement.exam_date:
            lines.append(f"<b>Exam date:</b> {announcement.exam_date.isoformat()}")
        if announcement.official_application_url:
            url = escape(announcement.official_application_url, quote=True)
            lines.append(f'<b>Official application:</b> <a href="{url}">Apply here</a>')
        source = escape(announcement.source_url, quote=True)
        lines.extend(["", f'<b>Source:</b> <a href="{source}">Official notice</a>'])
        messages.append("\n".join(lines))

    # Keep each Telegram message below its message-size limit while grouping
    # multiple exam records when possible.
    batch = header
    for message in messages:
        candidate = f"{batch}\n\n{message}"
        if len(candidate) > 3500 and batch != header:
            await _telegram_send(chat_id, batch)
            batch = header + "\n\n" + message
        else:
            batch = candidate
    if batch != header:
        await _telegram_send(chat_id, batch)
    log.info("exam_digest.sent chat=%s exams=%d", chat_id, len(rows))


async def reminder_job() -> None:
    """Queue reminders at 7, 3, and 1 day before verified deadlines."""
    from app.services.notification_service import enqueue_if_allowed
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    async with get_session() as session:
        result = await session.execute(select(Announcement, Exam).join(Exam).where(
            Announcement.verification_status == "VERIFIED",
            Announcement.registration_deadline.is_not(None),
            Announcement.registration_deadline >= today,
        ))
        rows = result.all()
    for ann, exam in rows:
        days = (ann.registration_deadline - today).days
        if days not in {7, 3, 1}:
            continue
        key = f"REMINDER:{ann.id}:{days}:{ann.registration_deadline.isoformat()}"
        
        async with get_session() as session:
            exists = await session.execute(select(ReminderRecord.id).where(ReminderRecord.dedupe_key == key))
            if exists.scalar_one_or_none():
                continue
            session.add(ReminderRecord(announcement_id=ann.id, reminder_offset_days=days, deadline_snapshot=ann.registration_deadline, dedupe_key=key, delivery_status="PENDING"))
        from app.config import settings as cfg
        decision = await enqueue_if_allowed(cfg.telegram_chat_id, exam.id, ann.exam_cycle, ann.id, "APPLICATION_DEADLINE_REMINDER", key)

        if not decision.allowed:
            log.info("reminder.suppressed announcement=%s reason=%s", ann.id, decision.reason)
    from app.services.monitoring_service import _telegram_send
    from app.services.notification_service import process_outbox
    await process_outbox(_telegram_send)


async def _catch_up_full_scan() -> None:
    last = await ScanRepository.get_last_full_scan()
    latest_attempt = await ScanRepository.get_last_full_attempt()
    now = datetime.now(ZoneInfo(settings.timezone))
    due = last is None or last.finished_at is None or now - last.finished_at >= timedelta(days=settings.full_scan_interval_days)
    # A recent failed/interrupted attempt should not restart the expensive
    # catch-up scan every time the process is relaunched.
    if due and latest_attempt and latest_attempt.status in {"failed", "started"}:
        attempt_time = latest_attempt.finished_at or latest_attempt.started_at
        if attempt_time and now - attempt_time < timedelta(hours=24):
            log.info("full_scan.catchup_deferred reason=recent_attempt status=%s", latest_attempt.status)
            due = False
    if due:
        await full_scan_job()


def create_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler
    tz = ZoneInfo(settings.timezone)
    scheduler = AsyncIOScheduler(timezone=tz)
    # One comprehensive scan and detail digest every configured interval.
    # Focused routine scans remain available through manual Telegram /scan.
    scheduler.add_job(full_scan_job, IntervalTrigger(days=settings.full_scan_interval_days, timezone=tz), id="full_scan", max_instances=1, coalesce=True, misfire_grace_time=86400)
    scheduler.add_job(reminder_job, IntervalTrigger(hours=24, timezone=tz), id="deadline_reminders", max_instances=1, coalesce=True, misfire_grace_time=3600)
    # Startup and database initialization can take a few seconds. Allow the
    # one-shot catch-up job to run after that work instead of discarding it.
    scheduler.add_job(_catch_up_full_scan, id="full_scan_catchup", next_run_time=datetime.now(tz), max_instances=1, coalesce=True, misfire_grace_time=300)
    _scheduler = scheduler
    return scheduler
