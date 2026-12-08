"""Authorized single-chat Telegram interface for scans and user preferences."""
from __future__ import annotations

import asyncio
from html import escape

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

from app.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)


def _authorized(update: Update) -> bool:
    return bool(update.effective_chat and settings.telegram_chat_id and
                str(update.effective_chat.id) == str(settings.telegram_chat_id))


async def _reply(update: Update, text: str) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        if update.effective_chat and settings.telegram_chat_id:
            await _save_message(str(update.effective_chat.id), "assistant", text)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update):
        return
    await _ensure_user(str(update.effective_chat.id))
    await _reply(update, "Exam alerts are ready. Your configured exam watchlist is saved. Use /help to see commands.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _authorized(update):
        await _reply(update, "/details — all verified open and upcoming exams · /open — verified open only · /upcoming — verified upcoming only · /scan [exam] · /status · /watchlist · /applied · /add EXAM · /remove EXAM")


async def scan_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    from app.exams.exam_config import find_exam_by_name
    requested = " ".join(context.args).strip()
    exam = find_exam_by_name(requested) if requested else None
    if requested and not exam:
        await _reply(update, "I don’t recognize that configured exam. Try an exam name such as JEE Main or CUET UG.")
        return
    await _scan_for(update, exam)


async def _enqueue_scan(update: Update, exam) -> None:
    """Submit manual scans to the Catalyst Job Function when configured."""
    import zcatalyst_sdk

    try:
        catalyst_app = zcatalyst_sdk.initialize()
        job_scheduling = catalyst_app.job_scheduling()
        params = {"chat_id": str(update.effective_chat.id), "scan_kind": "manual"}
        if exam:
            params["exam_code"] = exam.code
        job_scheduling.JOB.submit_job({
            "job_name": "telegram_manual_scan",
            "jobpool_name": settings.exam_alert_jobpool_name,
            "target_type": "Function",
            "target_name": settings.exam_alert_scan_function_name,
            "params": params,
            "job_config": {"number_of_retries": 0},
        })
    except Exception:
        log.exception("telegram.scan_enqueue_failed")
        await _reply(update, "I couldn’t queue the scan right now. Please try again shortly.")
        return

    target = f"{escape(exam.name)} only" if exam else "your saved exam watchlist"
    await _reply(update, f"Queued a scan for {target}. I’ll send the result here when it finishes.")


async def _scan_for(update: Update, exam) -> None:
    if settings.exam_alert_jobpool_name:
        await _enqueue_scan(update, exam)
        return
    await _reply(update, f"Checking {escape(exam.name)} only. This can take a little while." if exam else "Checking your saved exam watchlist. This can take a little while.")
    from app.services.monitoring_service import run_scan
    from app.exams.query_builder import ScanMode
    result = await run_scan(ScanMode.ROUTINE, str(update.effective_chat.id), exam.code if exam else None)
    if exam:
        if result.get("status") == "failed":
            await _reply(update, f"The {escape(exam.name)} scan failed before it could verify results. The API may be rate-limited; wait for its quota to reset, then try again.")
            return
        if result.get("status") == "skipped":
            await _reply(update, "A scan is already running; this check did not run. Please try again after it finishes.")
            return
        facts = result.get("verified_details", [])
        if not facts:
            await _reply(update, f"No verified {escape(exam.name)} announcement was found in this check. Unofficial or weakly supported pages are stored for review but don’t trigger alerts.")
            return
        lines = [f"<b>{escape(exam.name)} — verified findings</b>"]
        for fact in facts[:5]:
            lines.append(f"Cycle: {escape(fact['cycle'])} · Status: {escape(fact['status'])}")
            if fact["start"]: lines.append(f"Registration starts: {escape(fact['start'])}")
            if fact["deadline"]: lines.append(f"Deadline: {escape(fact['deadline'])}")
            lines.append(f"<a href=\"{escape(fact['source_url'], quote=True)}\">Official source</a>")
        await _reply(update, "\n".join(lines))
    else:
        await _reply(update, f"Scan {escape(result['status'])}: {result.get('results_found', 0)} candidate records processed.")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    from app.database.repository import ScanRepository
    from app.database.session import get_session
    async with get_session() as session:
        state = await ScanRepository.get_last_scan_summary(session)
    await _reply(update, "Last scan: " + escape(str(state)))


async def list_command(update: Update, context: ContextTypes.DEFAULT_TYPE, requested_status: str | None = None) -> None:
    if not _authorized(update): return
    from app.database.repository import AnnouncementRepository
    from app.database.models import Announcement, Exam, UserExamWatchlist, UserExamApplication
    from sqlalchemy import select
    from app.database.session import get_session
    if requested_status:
        status = requested_status
    else:
        command_text = update.effective_message.text.casefold()
        status = "OPEN" if command_text.startswith("/open") else "ALL" if command_text.startswith("/details") else "UPCOMING"
    chat = str(update.effective_chat.id)
    async with get_session() as session:
        watch = await session.execute(select(UserExamWatchlist.exam_id, UserExamWatchlist.exam_cycle).where(UserExamWatchlist.telegram_chat_id == chat, UserExamWatchlist.is_active.is_(True)))
        pairs = set(watch.all())
        if status == "OPEN":
            rows = await AnnouncementRepository.get_open_verified(session)
        elif status == "ALL":
            result = await session.execute(select(Announcement).where(
                Announcement.verification_status == "VERIFIED",
                Announcement.registration_status.in_(["OPEN", "UPCOMING"]),
            ).order_by(Announcement.registration_deadline.asc().nulls_last()))
            rows = list(result.scalars().all())
        else:
            rows = await AnnouncementRepository.get_upcoming_verified(session)
        applied = await session.execute(select(UserExamApplication.exam_id, UserExamApplication.exam_cycle).where(UserExamApplication.telegram_chat_id == chat, UserExamApplication.application_status == "APPLIED"))
        applied_pairs = set(applied.all())
        exams = await session.execute(select(Exam.id, Exam.name))
        exam_names = dict(exams.all())
    rows = [a for a in rows if (a.exam_id, a.exam_cycle) in pairs and
            (a.exam_id, a.exam_cycle) not in applied_pairs and
            (a.registration_status != "OPEN" or a.alert_eligible)]
    if not rows:
        description = "open or upcoming" if status == "ALL" else status.lower()
        await _reply(update, f"No verified {description} registrations found."); return
    messages: list[str] = []
    for row in rows[:20]:
        lines = ["🚨 <b>EXAM REGISTRATION OPEN</b>" if row.registration_status == "OPEN" else "📅 <b>UPCOMING REGISTRATION</b>", ""]
        lines.append(f"<b>Exam:</b> {escape(exam_names.get(row.exam_id, row.title or 'Exam'))}")
        lines.append(f"<b>Cycle:</b> {escape(row.exam_cycle)}")
        lines.append(f"<b>Status:</b> {escape(row.registration_status)}")
        if row.registration_start:
            lines.append(f"<b>Registration start:</b> {row.registration_start.isoformat()}")
        if row.registration_deadline:
            lines.append(f"<b>Deadline:</b> {row.registration_deadline.isoformat()}")
        if row.exam_date:
            lines.append(f"<b>Exam date:</b> {row.exam_date.isoformat()}")
        if row.official_application_url:
            lines.append(f'<b>Official application:</b> <a href="{escape(row.official_application_url, quote=True)}">Apply here</a>')
        lines.extend(["", f'<b>Source:</b> <a href="{escape(row.source_url, quote=True)}">Official notice</a>'])
        messages.append("\n".join(lines))
    batch = ""
    for item in messages:
        candidate = f"{batch}\n\n{item}" if batch else item
        if len(candidate) > 3500 and batch:
            await _reply(update, batch)
            batch = item
        else:
            batch = candidate
    if batch:
        await _reply(update, batch)


async def watchlist_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    values = await _list_watchlist(str(update.effective_chat.id))
    await _reply(update, "Monitoring:\n" + ("\n".join("• " + escape(v) for v in values) if values else "No active exams."))


async def applied_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    from sqlalchemy import select
    from app.database.models import Exam, UserExamApplication
    from app.database.session import get_session
    chat = str(update.effective_chat.id)
    async with get_session() as session:
        result = await session.execute(select(Exam.name, UserExamApplication.exam_cycle, UserExamApplication.application_status).join(UserExamApplication, Exam.id == UserExamApplication.exam_id).where(UserExamApplication.telegram_chat_id == chat))
        rows = result.all()
    await _reply(update, "Applications:\n" + ("\n".join(f"• {escape(n)} {escape(c)}: {escape(s)}" for n,c,s in rows) if rows else "No applications recorded."))


async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    await _change_watchlist(update, "ADD_EXAM", " ".join(context.args))


async def remove_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update): return
    await _change_watchlist(update, "REMOVE_EXAM", " ".join(context.args))


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _authorized(update) or not update.effective_message or not update.effective_message.text: return
    chat, message = str(update.effective_chat.id), update.effective_message.text.strip()
    await _save_message(chat, "user", message)
    from app.intelligence.groq_client import parse_intent
    history = "\n".join(await _recent_messages(chat))
    result = await asyncio.to_thread(parse_intent, message, history)
    intent = result.get("intent", "OTHER")
    if intent in {"ADD_EXAM", "REMOVE_EXAM"}:
        from app.exams.exam_config import get_all_exams
        mentioned = [exam.name for exam in get_all_exams()
                     if exam.name.casefold() in message.casefold() or
                     any(alias.casefold() in message.casefold() for alias in exam.aliases)]
        targets = mentioned or [str(result.get("exam_name") or result.get("exam_code") or "")]
        for target in targets:
            await _change_watchlist(update, intent, target)
    elif intent == "MARK_APPLIED":
        await _mark_applied(update, result)
    elif intent == "QUERY_WATCHLIST":
        await watchlist_command(update, context)
    elif intent == "QUERY_APPLIED":
        await applied_command(update, context)
    elif intent == "QUERY_UPCOMING":
        await list_command(update, context, "UPCOMING")
    elif intent == "QUERY_OPEN":
        await list_command(update, context, "OPEN")
    elif intent == "TEMPORARY_SEARCH":
        from app.exams.exam_config import find_exam_by_name
        target = find_exam_by_name(str(result.get("exam_name") or ""))
        if target:
            await _scan_for(update, target)
        else:
            await _reply(update, "Which configured exam should I check? For example: “check JEE Main now.”")
    elif intent == "CLARIFY":
        await _reply(update, escape(str(result.get("clarification_needed") or "Which exam or cycle do you mean?")))
    elif intent == "SCAN_NOW":
        await scan_command(update, context)
    elif intent == "STATUS":
        await status_command(update, context)
    else:
        await _reply(update, "I couldn’t resolve that request. Try /help or specify an exam and cycle.")
    await _save_intent(chat, message, intent)


async def _ensure_user(chat: str) -> None:
    from sqlalchemy import select
    from app.database.models import Exam, UserPreferences, UserExamWatchlist
    from app.database.session import get_session
    from app.exams.exam_config import get_active_exams
    from app.database.repository import ExamRepository
    await ExamRepository.upsert_from_config()
    async with get_session() as session:
        pref = await session.execute(select(UserPreferences).where(UserPreferences.telegram_chat_id == chat))
        if pref.scalar_one_or_none() is None:
            session.add(UserPreferences(telegram_chat_id=chat, timezone=settings.timezone))
        for cfg in get_active_exams():
            ex = (await session.execute(select(Exam).where(Exam.code == cfg.code))).scalar_one_or_none()
            if ex and (await session.execute(select(UserExamWatchlist).where(UserExamWatchlist.telegram_chat_id == chat, UserExamWatchlist.exam_id == ex.id, UserExamWatchlist.exam_cycle == cfg.cycle))).scalar_one_or_none() is None:
                session.add(UserExamWatchlist(telegram_chat_id=chat, exam_id=ex.id, exam_cycle=cfg.cycle, is_active=True, added_via="initial_setup"))


async def _list_watchlist(chat: str) -> list[str]:
    from sqlalchemy import select
    from app.database.models import Exam, UserExamWatchlist
    from app.database.session import get_session
    async with get_session() as session:
        result = await session.execute(select(Exam.name, UserExamWatchlist.exam_cycle).join(UserExamWatchlist, Exam.id == UserExamWatchlist.exam_id).where(UserExamWatchlist.telegram_chat_id == chat, UserExamWatchlist.is_active.is_(True)))
        return [f"{n} ({c})" for n,c in result.all()]


async def _change_watchlist(update: Update, intent: str, raw: str) -> None:
    from sqlalchemy import select
    from app.database.models import Exam, UserExamWatchlist
    from app.database.session import get_session
    from app.exams.exam_config import find_exam_by_name
    exam = find_exam_by_name(raw)
    if not exam:
        await _reply(update, "I don’t recognize that configured exam yet. Add its configuration before monitoring it."); return
    chat = str(update.effective_chat.id)
    async with get_session() as session:
        row = (await session.execute(select(Exam).where(Exam.code == exam.code))).scalar_one_or_none()
        if row is None:
            await _reply(update, "That exam is not in the database yet; run a scan after configuring it."); return
        item = (await session.execute(select(UserExamWatchlist).where(UserExamWatchlist.telegram_chat_id == chat, UserExamWatchlist.exam_id == row.id, UserExamWatchlist.exam_cycle == exam.cycle))).scalar_one_or_none()
        if intent == "ADD_EXAM":
            if item: item.is_active = True
            else: session.add(UserExamWatchlist(telegram_chat_id=chat, exam_id=row.id, exam_cycle=exam.cycle, is_active=True, added_via="conversation"))
            answer = f"Added {exam.name} ({exam.cycle}) to monitoring."
        else:
            if item: item.is_active = False
            answer = f"Stopped monitoring {exam.name} ({exam.cycle})."
    await _reply(update, escape(answer))


async def _mark_applied(update: Update, parsed: dict) -> None:
    from sqlalchemy import select
    from datetime import datetime, timezone
    from app.database.models import Exam, UserExamApplication
    from app.database.session import get_session
    from app.exams.exam_config import find_exam_by_name
    name = str(parsed.get("exam_code") or parsed.get("exam") or "")
    cycle = str(parsed.get("exam_cycle") or "")
    exam = find_exam_by_name(name)
    if not exam or not cycle:
        await _reply(update, "Which exam cycle did you apply for? Please include its year."); return
    async with get_session() as session:
        row = (await session.execute(select(Exam).where(Exam.code == exam.code))).scalar_one_or_none()
        if not row: await _reply(update, "Exam configuration is missing."); return
        approw = (await session.execute(select(UserExamApplication).where(UserExamApplication.telegram_chat_id == str(update.effective_chat.id), UserExamApplication.exam_id == row.id, UserExamApplication.exam_cycle == cycle))).scalar_one_or_none()
        if approw:
            approw.application_status = "APPLIED"; approw.reported_at = datetime.now(timezone.utc)
        else:
            session.add(UserExamApplication(telegram_chat_id=str(update.effective_chat.id), exam_id=row.id, exam_cycle=cycle, application_status="APPLIED", reported_at=datetime.now(timezone.utc)))
    await _reply(update, f"Recorded {escape(exam.name)} {escape(cycle)} as applied.")


async def _recent_messages(chat: str) -> list[str]:
    from sqlalchemy import select
    from app.database.models import ConversationMessage
    from app.database.session import get_session
    async with get_session() as session:
        result = await session.execute(select(ConversationMessage).where(ConversationMessage.telegram_chat_id == chat).order_by(ConversationMessage.created_at.desc()).limit(20))
        return [f"{m.message_role}: {m.message_text}" for m in reversed(result.scalars().all())]


async def _save_message(chat: str, role: str, message: str, intent: str | None = None) -> None:
    from sqlalchemy import select, delete
    from app.database.models import ConversationMessage
    from app.database.session import get_session
    async with get_session() as session:
        session.add(ConversationMessage(telegram_chat_id=chat, message_role=role, message_text=message[:4000], intent=intent))
        await session.flush()
        old = await session.execute(select(ConversationMessage.id).where(ConversationMessage.telegram_chat_id == chat).order_by(ConversationMessage.created_at.desc()).offset(20))
        ids = list(old.scalars())
        if ids:
            await session.execute(delete(ConversationMessage).where(ConversationMessage.id.in_(ids)))


async def _save_intent(chat: str, message: str, intent: str) -> None:
    from sqlalchemy import select
    from app.database.models import ConversationMessage
    from app.database.session import get_session
    async with get_session() as session:
        row = await session.execute(select(ConversationMessage).where(ConversationMessage.telegram_chat_id == chat, ConversationMessage.message_role == "user", ConversationMessage.message_text == message).order_by(ConversationMessage.created_at.desc()).limit(1))
        item = row.scalar_one_or_none()
        if item:
            item.intent = intent


def build_application() -> Application:
    app = Application.builder().token(settings.require("TELEGRAM_BOT_TOKEN")).build()
    for cmd, callback in [("start", start), ("help", help_command), ("scan", scan_command), ("status", status_command), ("details", list_command), ("open", list_command), ("upcoming", list_command), ("watchlist", watchlist_command), ("applied", applied_command), ("add", add_command), ("remove", remove_command)]:
        app.add_handler(CommandHandler(cmd, callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
    return app
