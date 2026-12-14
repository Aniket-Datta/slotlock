from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from redis.asyncio import Redis

from app.core.config import settings
from app.realtime.manager import ConnectionManager
from app.services.realtime import SEAT_EVENTS_PATTERN

logger = logging.getLogger(__name__)


def event_id_from_channel(channel: str | bytes) -> uuid.UUID | None:
    text = channel.decode() if isinstance(channel, bytes) else channel
    _, sep, raw = text.rpartition(":")
    if not sep:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def parse_message(message: dict[str, Any]) -> tuple[uuid.UUID, dict[str, Any]] | None:
    if message.get("type") != "pmessage":
        return None
    event_id = event_id_from_channel(message.get("channel", ""))
    if event_id is None:
        return None
    try:
        payload = json.loads(message.get("data"))
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return event_id, payload


class RedisSubscriber:
    def __init__(self, client: Redis, manager: ConnectionManager) -> None:
        self._client = client
        self._manager = manager
        self._task: asyncio.Task[None] | None = None
        self._pubsub: Any = None
        self._stopping = asyncio.Event()

    async def _listen(self) -> None:
        backoff = 0.5
        while not self._stopping.is_set():
            pubsub = self._client.pubsub()
            self._pubsub = pubsub
            try:
                await pubsub.psubscribe(SEAT_EVENTS_PATTERN)
                backoff = 0.5
                async for message in pubsub.listen():
                    parsed = parse_message(message)
                    if parsed is not None:
                        event_id, payload = parsed
                        await self._manager.broadcast(event_id, payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "realtime subscriber error; retrying in %.1fs", backoff, exc_info=True
                )
                await self._close_pubsub(pubsub)
                await self._wait(backoff)
                backoff = min(backoff * 2, 30.0)
            else:
                await self._close_pubsub(pubsub)

    async def _close_pubsub(self, pubsub: Any) -> None:
        if self._pubsub is pubsub:
            self._pubsub = None
        try:
            await pubsub.aclose()
        except Exception:
            logger.debug("failed to close realtime pubsub", exc_info=True)

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)
        except TimeoutError:
            pass

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping.clear()
            self._task = asyncio.create_task(self._listen(), name="seat-subscriber")

    async def stop(self) -> None:
        self._stopping.set()
        pubsub = self._pubsub
        self._pubsub = None
        if pubsub is not None:
            try:
                await pubsub.punsubscribe(SEAT_EVENTS_PATTERN)
            except Exception:
                logger.debug("failed to unsubscribe realtime pubsub", exc_info=True)
            try:
                await pubsub.aclose()
            except Exception:
                logger.debug("failed to close realtime pubsub", exc_info=True)
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.debug("realtime subscriber task ended with error", exc_info=True)
        try:
            await self._client.aclose()
        except Exception:
            logger.debug("failed to close realtime redis client", exc_info=True)


def start_subscriber(manager: ConnectionManager) -> RedisSubscriber:
    client = Redis.from_url(settings.redis_url, socket_connect_timeout=1.0, socket_timeout=1.0)
    subscriber = RedisSubscriber(client, manager)
    subscriber.start()
    return subscriber
