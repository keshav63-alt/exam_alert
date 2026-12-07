"""
Shared pytest fixtures and configuration.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session", autouse=True)
def use_null_pool_for_tests():
    """
    Replace the default connection pool with NullPool during the test session.
    NullPool creates and closes a fresh connection per operation, which avoids
    the 'Event loop is closed' error when asyncpg tries to clean up pooled
    connections after a pytest-asyncio function-scoped loop ends.

    This fixture runs automatically for all tests that touch the DB engine.
    """
    import app.database.session as s
    from sqlalchemy.pool import NullPool

    original_create = s.create_async_engine

    def patched_create(url, **kwargs):
        kwargs["poolclass"] = NullPool
        kwargs.pop("pool_size", None)
        kwargs.pop("max_overflow", None)
        kwargs.pop("pool_pre_ping", None)
        return original_create(url, **kwargs)

    s.create_async_engine = patched_create
    yield
    s.create_async_engine = original_create
    # Reset cached engine so the real pool is used when the app runs
    s._engine = None
    s._session_factory = None
