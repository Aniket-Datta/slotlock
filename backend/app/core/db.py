from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings


def _normalized_url() -> str:
    """Force the async driver so a plain postgresql:// URL still works."""
    url = settings.database_url
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Create the process-wide engine lazily (once)."""
    global _engine, _session_factory
    if _engine is None:
        _engine = create_async_engine(
            _normalized_url(),
            pool_pre_ping=True,
            echo=settings.debug and settings.app_env == "development",
        )
        _session_factory = async_sessionmaker(
            _engine,
            expire_on_commit=False,
            autoflush=False,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


logger = logging.getLogger(__name__)

_AFTER_COMMIT_KEY = "after_commit"


def add_after_commit(session: AsyncSession, callback: Callable[[], Awaitable[None]]) -> None:
    """Register an async side effect to run only after a successful commit."""
    session.info.setdefault(_AFTER_COMMIT_KEY, []).append(callback)


async def run_after_commit(session: AsyncSession) -> None:
    """Run and clear the after-commit callbacks registered on ``session``."""
    for callback in session.info.pop(_AFTER_COMMIT_KEY, []):
        try:
            await callback()
        except Exception:
            logger.exception("after-commit callback failed")


async def get_session() -> AsyncIterator[AsyncSession]:
    """Per-request session: one transaction per request, commit on success.

    After-commit callbacks (``add_after_commit``) run only once the commit
    succeeds, so side effects never announce rolled-back state.
    """
    async with get_session_factory()() as session:
        async with session.begin():
            yield session
        await run_after_commit(session)


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
