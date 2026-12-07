"""
Async SQLAlchemy engine and session factory.

Usage:
    from app.database.session import get_session

    async with get_session() as session:
        result = await session.execute(select(Exam))
        exams = result.scalars().all()

The engine is created lazily on first use so importing this module
does not require SUPABASE_DB_URL to be set at import time.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.exceptions import ConfigurationError
from app.core.logging import get_logger

log = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _get_db_url() -> str:
    """Read SUPABASE_DB_URL from settings, fail clearly if missing."""
    from app.config import settings
    url = settings.supabase_db_url
    if not url:
        raise ConfigurationError(
            "SUPABASE_DB_URL is not set. "
            "Add it to your .env file before starting the database layer."
        )
    # Ensure the asyncpg driver prefix is present
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        log.warning(
            "session.driver_coerced "
            "SUPABASE_DB_URL was using plain postgresql://, "
            "switched to postgresql+asyncpg:// automatically."
        )
    return url


def get_engine() -> AsyncEngine:
    """Return (and lazily create) the shared async engine."""
    global _engine
    if _engine is None:
        url = _get_db_url()
        _engine = create_async_engine(
            url,
            echo=False,          # set True temporarily to see SQL in logs
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,  # detect stale connections
        )
        log.info("database.engine_created")
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return (and lazily create) the shared session factory."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
        log.info("database.session_factory_created")
    return _session_factory


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager that yields a database session.
    Commits on clean exit, rolls back on exception.

    Usage:
        async with get_session() as session:
            session.add(obj)
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def close_engine() -> None:
    """Dispose the engine — call during graceful shutdown."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
        log.info("database.engine_closed")
