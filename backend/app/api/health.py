from __future__ import annotations

import redis.asyncio as aioredis
from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import settings
from app.core.db import get_session_factory

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, object]:
    """Liveness/readiness probe.

    Always returns HTTP 200 so the container is considered up; the body reports
    whether the database and cache are reachable. Never raises.
    """
    db_ok = False
    redis_ok = False

    try:
        session_factory = get_session_factory()
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    try:
        client = aioredis.from_url(settings.redis_url)
        try:
            redis_ok = bool(await client.ping())
        finally:
            await client.aclose()
    except Exception:
        redis_ok = False

    return {"status": "ok", "db": db_ok, "redis": redis_ok}
