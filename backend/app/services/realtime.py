from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis

# Base channel prefix; each event fans out on its own suffixed channel so a
# socket connected to one event never receives another event's seat traffic.
SEAT_EVENTS_CHANNEL = "slotlock:seats"
SEAT_EVENTS_PATTERN = f"{SEAT_EVENTS_CHANNEL}:*"


def channel_for_event(event_id: uuid.UUID) -> str:
    return f"{SEAT_EVENTS_CHANNEL}:{event_id}"


@dataclass(frozen=True)
class SeatEvent:
    """A seat state change broadcast to realtime consumers."""

    type: str
    event_id: uuid.UUID
    seat_id: uuid.UUID
    status: str
    hold_id: uuid.UUID | None = None

    def to_json(self) -> str:
        return json.dumps(
            {
                "type": self.type,
                "event_id": str(self.event_id),
                "seat_id": str(self.seat_id),
                "status": self.status,
                "hold_id": str(self.hold_id) if self.hold_id is not None else None,
            }
        )


class SeatPublisher(Protocol):
    """Anything that can broadcast seat events and release its resources."""

    async def publish_many(self, events: list[SeatEvent]) -> None: ...

    async def aclose(self) -> None: ...


class RedisSeatPublisher:
    """Publishes seat events to a Redis pub/sub channel."""

    def __init__(self, client: Redis) -> None:
        self._client = client

    @classmethod
    def from_url(cls, url: str) -> RedisSeatPublisher:
        return cls(Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=1.0))

    async def publish_many(self, events: list[SeatEvent]) -> None:
        for event in events:
            await self._client.publish(channel_for_event(event.event_id), event.to_json())

    async def aclose(self) -> None:
        await self._client.aclose()
