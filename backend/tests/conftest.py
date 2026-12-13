from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import dispose_engine, get_engine, get_session_factory
from app.main import app
from app.models import Base


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


async def _ensure_schema_or_skip() -> None:
    """Create tables if missing; skip the test when no database is reachable."""
    engine = get_engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except Exception as exc:  # noqa: BLE001 - any connect/driver error → skip
        pytest.skip(f"PostgreSQL not reachable for integration tests: {exc}")


@pytest_asyncio.fixture
async def async_client() -> AsyncIterator[httpx.AsyncClient]:
    """An httpx client driving the app in-process on the test's own event loop.

    Using ``ASGITransport`` keeps the app, the async engine, and the test on the
    same event loop, avoiding the ``asyncpg``/``pool_pre_ping`` cross-loop
    failures that arise when Starlette's ``TestClient`` runs requests in its own
    portal loop. The engine is disposed on teardown so each test starts with a
    fresh pool bound to its own loop. Skips cleanly when PostgreSQL is
    unreachable.
    """
    await _ensure_schema_or_skip()

    transport = ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            yield c
    finally:
        await dispose_engine()


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """A real-PostgreSQL session for integration tests.

    Ensures the schema exists (``create_all`` is a no-op when migrations already
    built the tables in CI) and rolls back everything on teardown so tests stay
    isolated and leave no residue. Skips cleanly when no database is reachable.
    The engine is disposed on teardown so the next test gets a pool bound to its
    own event loop.
    """
    await _ensure_schema_or_skip()

    factory = get_session_factory()
    try:
        async with factory() as s:
            try:
                yield s
            finally:
                await s.rollback()
    finally:
        await dispose_engine()
