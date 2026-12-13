from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_engine, get_session_factory
from app.main import app
from app.models import Base


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """A real-PostgreSQL session for integration tests.

    Ensures the schema exists (``create_all`` is a no-op when migrations already
    built the tables in CI) and rolls back everything on teardown so tests stay
    isolated and leave no residue. Skips cleanly when no database is reachable.
    """
    engine = get_engine()
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except Exception as exc:  # noqa: BLE001 - any connect/driver error → skip
        pytest.skip(f"PostgreSQL not reachable for integration tests: {exc}")

    factory = get_session_factory()
    async with factory() as s:
        try:
            yield s
        finally:
            await s.rollback()
