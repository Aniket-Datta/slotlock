from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import add_after_commit
from app.services.realtime import RedisSeatPublisher, SeatEvent, SeatPublisher

logger = logging.getLogger(__name__)

_publisher: SeatPublisher | None = None


def set_publisher(publisher: SeatPublisher | None) -> None:
    global _publisher
    _publisher = publisher


def get_publisher() -> SeatPublisher | None:
    return _publisher


def init_publisher() -> SeatPublisher:
    global _publisher
    if _publisher is None:
        _publisher = RedisSeatPublisher.from_url(settings.redis_url)
    return _publisher


async def publish_events(events: list[SeatEvent]) -> None:
    publisher = _publisher
    if publisher is None or not events:
        return
    try:
        await publisher.publish_many(events)
    except Exception:
        logger.warning("failed to publish %d seat event(s)", len(events), exc_info=True)


def publish_events_after_commit(session: AsyncSession, events: list[SeatEvent]) -> None:
    """Defer publishing until the request transaction commits successfully."""
    if not events:
        return
    add_after_commit(session, lambda: publish_events(events))


async def close_publisher() -> None:
    global _publisher
    publisher = _publisher
    _publisher = None
    if publisher is None:
        return
    try:
        await publisher.aclose()
    except Exception:
        logger.warning("failed to close seat publisher", exc_info=True)
