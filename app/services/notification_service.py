"""
Notification eligibility and outbox worker.

is_notification_allowed()
    The single deterministic function that decides whether a notification
    can be sent for a given (chat_id, exam_id, exam_cycle, type).
    It reads application status and user preferences from Supabase.
    It is called before every enqueue() — never after.

enqueue_if_allowed()
    Convenience wrapper: check eligibility then call NotificationRepository.enqueue.

process_outbox()
    Outbox worker: pick up PENDING notifications, send via Telegram,
    mark SENT or increment fail count.
    Defined here as a plain async function so the scheduler can call it.
    The actual Telegram send is injected via a callable to keep this
    module testable without a live bot.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Callable, Awaitable

from sqlalchemy import select

from app.core.logging import get_logger
from app.database.models import (
    Notification,
    UserExamApplication,
    UserPreferences,
)
from app.database.repository import NotificationRepository
from app.database.session import get_session

log = get_logger(__name__)


# ── Notification type constants ───────────────────────────────────────────────

class NotificationType:
    REGISTRATION_OPEN            = "REGISTRATION_OPEN"
    APPLICATION_DEADLINE_REMINDER = "APPLICATION_DEADLINE_REMINDER"
    DEADLINE_EXTENSION           = "DEADLINE_EXTENSION"
    CORRECTION_WINDOW            = "CORRECTION_WINDOW"
    ADMIT_CARD                   = "ADMIT_CARD"
    EXAM_DATE_CHANGE             = "EXAM_DATE_CHANGE"
    RESULT                       = "RESULT"
    OTHER_OFFICIAL_UPDATE        = "OTHER_OFFICIAL_UPDATE"


# Types suppressed when the user has APPLIED for that exam+cycle.
_SUPPRESSED_WHEN_APPLIED = {
    NotificationType.REGISTRATION_OPEN,
    NotificationType.APPLICATION_DEADLINE_REMINDER,
    # DEADLINE_EXTENSION is also suppressed by default (configurable per user)
    NotificationType.DEADLINE_EXTENSION,
}

# ── Eligibility result ────────────────────────────────────────────────────────

@dataclass
class EligibilityResult:
    allowed: bool
    reason: str


# ── Core eligibility function ─────────────────────────────────────────────────

async def is_notification_allowed(
    chat_id: str,
    exam_id: uuid.UUID,
    exam_cycle: str,
    notification_type: str,
) -> EligibilityResult:
    """
    Deterministic eligibility check.

    Rules (in order):
    1. Look up application status for (chat_id, exam_id, exam_cycle).
    2. If status == APPLIED and type is in _SUPPRESSED_WHEN_APPLIED → suppress.
    3. Check user notification_preferences for per-type opt-outs.
    4. Otherwise allow. Post-application updates remain allowed by default.

    Does NOT rely on the LLM. Reads only from Supabase.
    Does NOT suppress a different exam or a different cycle.
    """
    async with get_session() as session:
        # ── Load application status ───────────────────────────────────────────
        app_result = await session.execute(
            select(UserExamApplication).where(
                UserExamApplication.telegram_chat_id == chat_id,
                UserExamApplication.exam_id == exam_id,
                UserExamApplication.exam_cycle == exam_cycle,
            )
        )
        application = app_result.scalar_one_or_none()

        # ── Load user preferences ─────────────────────────────────────────────
        pref_result = await session.execute(
            select(UserPreferences).where(
                UserPreferences.telegram_chat_id == chat_id
            )
        )
        prefs = pref_result.scalar_one_or_none()

    # Suppress if user has APPLIED and type is in suppressed set
    if application and application.application_status == "APPLIED":
        if notification_type in _SUPPRESSED_WHEN_APPLIED:
            # Check if user has explicitly opted in to deadline extension alerts
            if (
                notification_type == NotificationType.DEADLINE_EXTENSION
                and prefs
                and prefs.notification_preferences.get("receive_deadline_extensions_after_apply")
            ):
                return EligibilityResult(
                    allowed=True,
                    reason=(
                        f"user opted in to {NotificationType.DEADLINE_EXTENSION} "
                        f"after applying for {exam_cycle}"
                    ),
                )
            return EligibilityResult(
                allowed=False,
                reason=(
                    f"{notification_type} suppressed: user has APPLIED for "
                    f"exam_id={exam_id} cycle={exam_cycle}"
                ),
            )

    # Check per-type user preference overrides (opt-out)
    if prefs:
        disabled_types = prefs.notification_preferences.get("disabled_types", [])
        if notification_type in disabled_types:
            return EligibilityResult(
                allowed=False,
                reason=f"{notification_type} disabled in user preferences",
            )

    return EligibilityResult(
        allowed=True,
        reason="no suppression rules matched",
    )


# ── Convenience wrapper ───────────────────────────────────────────────────────

async def enqueue_if_allowed(
    chat_id: str,
    exam_id: uuid.UUID,
    exam_cycle: str,
    announcement_id: uuid.UUID,
    notification_type: str,
    dedupe_key: str,
    event_id: uuid.UUID | None = None,
) -> EligibilityResult:
    """
    Check eligibility then enqueue.
    Returns the EligibilityResult so the caller knows what happened.
    """
    eligibility = await is_notification_allowed(
        chat_id=chat_id,
        exam_id=exam_id,
        exam_cycle=exam_cycle,
        notification_type=notification_type,
    )

    if not eligibility.allowed:
        log.info(
            "notification.suppressed type=%s exam=%s cycle=%s reason=%s",
            notification_type, exam_id, exam_cycle, eligibility.reason,
        )
        return eligibility

    inserted = await NotificationRepository.enqueue(
        announcement_id=announcement_id,
        notification_type=notification_type,
        dedupe_key=dedupe_key,
        telegram_chat_id=chat_id,
        event_id=event_id,
    )

    if not inserted:
        return EligibilityResult(
            allowed=True,
            reason=f"duplicate dedupe_key={dedupe_key} — already enqueued",
        )

    log.info(
        "notification.enqueued type=%s key=%s",
        notification_type, dedupe_key,
    )
    return eligibility


# ── Outbox worker ─────────────────────────────────────────────────────────────

async def process_outbox(
    send_fn: Callable[[str, str], Awaitable[str]],
    max_per_run: int = 20,
) -> dict[str, int]:
    """
    Process pending notifications from the outbox.

    send_fn(chat_id, message_text) -> telegram_message_id
        Injected callable so this function is testable without a live bot.
        Must raise an exception on failure.

    max_per_run: cap on how many notifications are processed per call.

    Returns a dict with counts: sent, failed, skipped.
    """
    counts = {"sent": 0, "failed": 0, "skipped": 0}

    async with get_session() as session:
        pending = await NotificationRepository.get_pending(session)

    pending = pending[:max_per_run]

    if not pending:
        log.debug("outbox.empty nothing_to_send")
        return counts

    log.info("outbox.processing count=%d", len(pending))

    for notif in pending:
        # Build the message text from the announcement
        message_text = await _build_message(notif)
        if not message_text:
            await NotificationRepository.mark_suppressed(
                notif.id, "announcement failed current alert eligibility checks"
            )
            counts["skipped"] += 1
            continue

        try:
            tg_msg_id = await send_fn(notif.telegram_chat_id, message_text)
            await NotificationRepository.mark_sent(notif.id, str(tg_msg_id))
            counts["sent"] += 1
            log.info(
                "outbox.sent notif_id=%s type=%s",
                notif.id, notif.notification_type,
            )
        except Exception as exc:
            await NotificationRepository.mark_failed(notif.id, str(exc))
            counts["failed"] += 1
            log.warning(
                "outbox.failed notif_id=%s error=%s",
                notif.id, exc,
            )

    log.info(
        "outbox.done sent=%d failed=%d skipped=%d",
        counts["sent"], counts["failed"], counts["skipped"],
    )
    return counts


async def _build_message(notif: Notification) -> str:
    """
    Load the announcement linked to this notification and build the
    formatted Telegram message.
    Returns empty string if the announcement can't be loaded.
    """
    from app.database.models import Announcement
    from app.database.session import get_session

    async with get_session() as session:
        result = await session.execute(
            select(Announcement).where(Announcement.id == notif.announcement_id)
        )
        ann = result.scalar_one_or_none()

    if not ann:
        log.warning("outbox.missing_announcement notif_id=%s", notif.id)
        return ""

    if notif.notification_type == "REGISTRATION_OPEN" and not (
        ann.verification_status == "VERIFIED"
        and ann.registration_status == "OPEN"
        and ann.alert_eligible
    ):
        log.warning("outbox.suppressed_ineligible notif_id=%s announcement_id=%s", notif.id, ann.id)
        return ""

    return _format_alert(ann, notif.notification_type)


def _format_alert(ann: Any, notification_type: str) -> str:
    """
    Format a Telegram alert message.
    Only includes facts supported by verified evidence.
    Escapes HTML for Telegram's HTML parse mode.
    """
    def _e(text: str | None) -> str:
        """HTML-escape a value for Telegram."""
        if not text:
            return ""
        return (
            str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    # Emoji header by notification type
    headers = {
        "REGISTRATION_OPEN":             "🚨 <b>NEW EXAM REGISTRATION OPEN</b>",
        "APPLICATION_DEADLINE_REMINDER": "⏰ <b>APPLICATION DEADLINE REMINDER</b>",
        "DEADLINE_EXTENSION":            "📅 <b>DEADLINE EXTENDED</b>",
        "CORRECTION_WINDOW":             "✏️ <b>CORRECTION WINDOW OPEN</b>",
        "ADMIT_CARD":                    "🎫 <b>ADMIT CARD AVAILABLE</b>",
        "EXAM_DATE_CHANGE":              "📆 <b>EXAM DATE CHANGED</b>",
        "RESULT":                        "📊 <b>RESULT ANNOUNCED</b>",
        "OTHER_OFFICIAL_UPDATE":         "📢 <b>OFFICIAL UPDATE</b>",
    }
    header = headers.get(notification_type, "📢 <b>EXAM UPDATE</b>")

    lines = [header, ""]

    # Exam + cycle
    lines.append(f"<b>Exam:</b> {_e(ann.title or ann.exam_cycle)}")
    lines.append(f"<b>Cycle:</b> {_e(ann.exam_cycle)}")
    lines.append(f"<b>Status:</b> {_e(ann.registration_status)}")

    if ann.registration_start:
        lines.append(f"<b>Registration start:</b> {ann.registration_start}")
    if ann.registration_deadline:
        lines.append(f"<b>Deadline:</b> {ann.registration_deadline}")
    if ann.exam_date:
        lines.append(f"<b>Exam date:</b> {ann.exam_date}")

    lines.append("")

    if ann.official_application_url:
        lines.append(f'<b>Official application:</b> <a href="{_e(ann.official_application_url)}">Apply here</a>')
    if ann.source_url:
        lines.append(f'<b>Source:</b> <a href="{_e(ann.source_url)}">Official notice</a>')

    lines.append("")
    lines.append("<i>⚠️ Always verify dates on the official website before applying.</i>")

    return "\n".join(lines)
