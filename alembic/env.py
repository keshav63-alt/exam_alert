"""
Alembic environment configuration.

- Reads SUPABASE_DB_URL from .env via app.config.settings (never hardcoded).
- Uses our SQLAlchemy models' metadata for autogenerate.
- Runs in async mode to match the asyncpg driver.
"""

from __future__ import annotations

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# ── Make sure the project root is on sys.path ─────────────────────────────────
# This file lives at <root>/alembic/env.py; parent.parent = project root.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# ── Load .env before importing app modules ────────────────────────────────────
from dotenv import load_dotenv
load_dotenv(_ROOT / ".env", override=False)

# ── Import our models so autogenerate can see all tables ─────────────────────
from app.database.models import Base  # noqa: F401 — registers all ORM classes
from app.config import settings

# ── Alembic config object ─────────────────────────────────────────────────────
config = context.config

# Wire up Python logging from alembic.ini
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Our metadata target for --autogenerate
target_metadata = Base.metadata


def _get_url() -> str:
    """Return the DB URL, coercing to asyncpg driver if needed."""
    url = settings.supabase_db_url
    if not url:
        raise RuntimeError(
            "SUPABASE_DB_URL is not set in .env. "
            "Cannot run Alembic migrations without it."
        )
    # Alembic autogenerate needs the asyncpg variant
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


# ── Offline mode (generates SQL without connecting) ───────────────────────────

def run_migrations_offline() -> None:
    url = _get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


# ── Online mode (connects to Postgres and runs migrations) ────────────────────

def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    url = _get_url()
    connectable = async_engine_from_config(
        {"sqlalchemy.url": url},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


# ── Entry point ───────────────────────────────────────────────────────────────

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
