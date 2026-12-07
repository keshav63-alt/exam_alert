"""Routine and comprehensive exam monitoring pipeline."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from app.core.logging import get_logger
from app.database.repository import AnnouncementRepository, ExamRepository, ScanRepository
from app.database.session import get_session
from app.exams.exam_config import ExamConfig, get_active_exams
from app.exams.query_builder import ScanMode
from app.database.hashing import source_content_hash
from app.intelligence.groq_client import extract_from_page
from app.search.extractor import search_exam
from app.services.notification_service import enqueue_if_allowed, process_outbox
from app.verification import verify

log = get_logger(__name__)
_scan_lock = asyncio.Lock()


async def _watched_exams(chat_id: str) -> list[tuple[ExamConfig, str]]:
    """Use DB watchlist, falling back to the configured launch set once."""
    from sqlalchemy import select
    from app.database.models import Exam, UserExamWatchlist

    async with get_session() as session:
        result = await session.execute(
            select(Exam, UserExamWatchlist.exam_cycle)
            .join(UserExamWatchlist, UserExamWatchlist.exam_id == Exam.id)
            .where(UserExamWatchlist.telegram_chat_id == chat_id,
                   UserExamWatchlist.is_active.is_(True))
        )
        rows = list(result.all())
    if rows:
        from app.exams.exam_config import get_exam_by_code
        return [(get_exam_by_code(exam.code), cycle) for exam, cycle in rows]
    return [(exam, exam.cycle) for exam in get_active_exams()]


async def run_scan(mode: ScanMode = ScanMode.ROUTINE, chat_id: str | None = None,
                   exam_code: str | None = None) -> dict[str, Any]:
    """Run one non-overlapping scan and persist its result."""
    from app.config import settings
    chat_id = chat_id or settings.telegram_chat_id
    # Scheduled scans should not pile up behind an active scan. An explicit
    # one-exam request is user initiated, so queue it and run as soon as the
    # current full/routine scan releases the lock.
    if _scan_lock.locked() and not exam_code:
        log.info("scan.skipped reason=another_scan_running mode=%s", mode.value)
        return {"status": "skipped", "results_found": 0}
    async with _scan_lock:
        await ExamRepository.upsert_from_config()
        if exam_code:
            from app.exams.exam_config import get_exam_by_code
            selected = get_exam_by_code(exam_code)
            watch = [(selected, selected.cycle)]
        else:
            watch = await _watched_exams(chat_id) if chat_id else [(e, e.cycle) for e in get_active_exams()]
        scan_id = await ScanRepository.start_scan(None, scan_type=mode.value)
        count = 0
        failures = 0
        quota_exhausted = False
        failure_messages: list[str] = []
        verified_details: list[dict[str, Any]] = []
        try:
            for exam, cycle in watch:
                exam_id = await _exam_id(exam.code)
                try:
                    pages = await asyncio.to_thread(search_exam, exam, mode)
                    # Unofficial results remain discovery leads, but are not
                    # useful for LLM extraction: they cannot authorize alerts.
                    official_pages = [page for page in pages if page.is_official]
                    pages = official_pages[:settings.max_groq_pages_per_exam]
                    if not pages:
                        log.info("scan.no_official_candidates exam=%s mode=%s", exam.code, mode.value)
                    for page in pages:
                        page_hash = source_content_hash(page.content)
                        if await AnnouncementRepository.source_is_unchanged(
                            exam_id, cycle, page.url, page_hash
                        ):
                            log.debug("scan.source_unchanged exam=%s url=%s", exam.code, page.url)
                            continue
                        extraction = await asyncio.to_thread(extract_from_page, page, cycle, exam.name)
                        if not extraction:
                            continue
                        # Cycle is taken from configuration/watchlist if extraction omitted it.
                        if not extraction.exam_cycle:
                            extraction.exam_cycle = cycle
                        outcome = verify(extraction, page, exam)
                        announcement, is_new = await AnnouncementRepository.upsert(
                            exam_id, extraction.exam_cycle or cycle, extraction, page, outcome
                        )
                        count += 1
                        if outcome.status.value == "VERIFIED":
                            verified_details.append({
                                "exam": exam.name,
                                "cycle": extraction.exam_cycle or cycle,
                                "status": extraction.registration_status.value,
                                "start": str(extraction.registration_start) if extraction.registration_start else None,
                                "deadline": str(extraction.registration_deadline) if extraction.registration_deadline else None,
                                "source_url": page.url,
                            })
                        if (not exam_code and announcement.alert_eligible and
                                extraction.registration_status.value == "OPEN" and (is_new or announcement)):
                            await enqueue_if_allowed(
                                chat_id, exam_id, extraction.exam_cycle or cycle,
                                announcement.id, "REGISTRATION_OPEN",
                                f"OPEN:{exam.code}:{extraction.exam_cycle or cycle}",
                            )
                except Exception as exc:
                    failures += 1
                    failure_messages.append(f"{exam.code}: {str(exc)[:500]}")
                    if "429" in str(exc) or "rate limit" in str(exc).casefold():
                        quota_exhausted = True
                    log.exception("scan.exam_failed exam=%s", exam.code)
                if quota_exhausted:
                    log.warning("scan.stopped reason=provider_quota_limit exam=%s", exam.code)
                    break
            status = "failed" if failures else "completed"
            await ScanRepository.finish_scan(scan_id, status, count,
                error_message="; ".join(failure_messages)[:2000] if failures else None,
                metadata={"mode": mode.value, "exams_processed": len(watch), "exam_failures": failures})
            await process_outbox(_telegram_send)
            return {"status": status, "results_found": count, "exams_processed": len(watch), "exam_failures": failures, "error_message": "; ".join(failure_messages), "verified_details": verified_details}
        except Exception as exc:
            await ScanRepository.finish_scan(scan_id, "failed", count, str(exc), {"mode": mode.value})
            raise


async def _exam_id(code: str):
    from app.database.models import Exam
    from sqlalchemy import select
    async with get_session() as session:
        result = await session.execute(select(Exam.id).where(Exam.code == code))
        return result.scalar_one()


async def _telegram_send(chat_id: str, message: str) -> str:
    from app.config import settings
    from telegram import Bot
    bot = Bot(settings.require("TELEGRAM_BOT_TOKEN"))
    sent = await bot.send_message(chat_id=chat_id, text=message, parse_mode="HTML", disable_web_page_preview=True)
    return str(sent.message_id)
