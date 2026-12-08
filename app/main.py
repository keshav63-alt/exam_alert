"""Long-running Telegram bot and exam monitoring service."""
from __future__ import annotations

import asyncio
import signal

from app.config import settings
from app.core.logging import get_logger
from app.database.repository import ExamRepository
from app.database.session import close_engine
from app.notifications.telegram_bot import build_application
from app.scheduler.jobs import create_scheduler

log = get_logger(__name__)


async def run() -> None:
    settings.require("TELEGRAM_BOT_TOKEN")
    settings.require("TELEGRAM_CHAT_ID")
    await ExamRepository.upsert_from_config()
    bot_app = build_application()
    scheduler = create_scheduler() if settings.run_local_scheduler else None
    await bot_app.initialize()
    await bot_app.start()
    if bot_app.updater:
        await bot_app.updater.start_polling(allowed_updates=["message"])
    if scheduler:
        scheduler.start()
    log.info(
        "application.started scheduler_enabled=%s full_scan_days=%d timezone=%s",
        settings.run_local_scheduler,
        settings.full_scan_interval_days,
        settings.timezone,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    except asyncio.CancelledError:
        # On Windows, Ctrl+C cancels the task running under asyncio.run().
        # Consume that cancellation here so cleanup completes without a traceback.
        log.info("application.interrupted")
    finally:
        log.info("application.shutting_down")
        if scheduler:
            scheduler.shutdown(wait=False)
        if bot_app.updater and bot_app.updater.running:
            await bot_app.updater.stop()
        if bot_app.running:
            await bot_app.stop()
        await bot_app.shutdown()
        await close_engine()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
