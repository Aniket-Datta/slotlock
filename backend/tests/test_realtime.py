from __future__ import annotations

import asyncio
import json
import types
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update
from starlette.websockets import WebSocketDisconnect

from app.core.db import get_session_factory, run_after_commit
from app.core.security import create_access_token
from app.models import Role, User
from app.realtime.manager import ConnectionManager
from app.realtime.publisher import (
    close_publisher,
    publish_events,
    publish_events_after_commit,
    set_publisher,
)
from app.realtime.subscriber import RedisSubscriber, event_id_from_channel, parse_message
from app.services.realtime import RedisSeatPublisher, SeatEvent, channel_for_event


class FakeSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.sent: list[dict] = []
        self.fail = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, data: dict) -> None:
        if self.fail:
            raise RuntimeError("socket is closed")
        self.sent.append(data)


class FakePubSub:
    def __init__(self, messages: list[dict]) -> None:
        self._messages = messages
        self.patterns: list[str] = []
        self.closed = False

    async def psubscribe(self, pattern: str) -> None:
        self.patterns.append(pattern)

    async def punsubscribe(self, pattern: str) -> None:
        pass

    async def aclose(self) -> None:
        self.closed = True

    async def listen(self):
        for message in self._messages:
            yield message
        await asyncio.Event().wait()


class FakeRedis:
    def __init__(self, pubsub: FakePubSub) -> None:
        self._pubsub = pubsub
        self.closed = False

    def pubsub(self) -> FakePubSub:
        return self._pubsub

    async def aclose(self) -> None:
        self.closed = True


class RecordingPublisher:
    def __init__(self) -> None:
        self.events: list[SeatEvent] = []
        self.closed = False

    async def publish_many(self, events: list[SeatEvent]) -> None:
        self.events.extend(events)

    async def aclose(self) -> None:
        self.closed = True


class BoomPublisher:
    async def publish_many(self, events: list[SeatEvent]) -> None:
        raise RuntimeError("redis down")

    async def aclose(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _reset_publisher():
    set_publisher(None)
    yield
    set_publisher(None)


async def _wait_for(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met before timeout")


async def test_manager_connect_and_broadcast():
    manager = ConnectionManager()
    socket = FakeSocket()
    event_id = uuid.uuid4()

    await manager.connect(event_id, socket)
    delivered = await manager.broadcast(event_id, {"type": "seat.held"})

    assert socket.accepted is True
    assert delivered == 1
    assert socket.sent == [{"type": "seat.held"}]
    assert manager.connection_count(event_id) == 1


async def test_manager_prunes_sockets_that_fail():
    manager = ConnectionManager()
    good = FakeSocket()
    bad = FakeSocket()
    bad.fail = True
    event_id = uuid.uuid4()

    await manager.connect(event_id, good)
    await manager.connect(event_id, bad)
    delivered = await manager.broadcast(event_id, {"type": "seat.held"})

    assert delivered == 1
    assert manager.connection_count(event_id) == 1
    assert good.sent == [{"type": "seat.held"}]


async def test_manager_disconnect_removes_room():
    manager = ConnectionManager()
    socket = FakeSocket()
    event_id = uuid.uuid4()

    await manager.connect(event_id, socket)
    await manager.disconnect(event_id, socket)

    assert manager.connection_count(event_id) == 0


async def test_broadcast_is_isolated_per_event():
    manager = ConnectionManager()
    socket_a = FakeSocket()
    socket_b = FakeSocket()
    event_a = uuid.uuid4()
    event_b = uuid.uuid4()
    await manager.connect(event_a, socket_a)
    await manager.connect(event_b, socket_b)

    await manager.broadcast(event_a, {"type": "seat.held"})

    assert socket_a.sent == [{"type": "seat.held"}]
    assert socket_b.sent == []


def test_event_id_from_channel_parses_uuid():
    event_id = uuid.uuid4()

    assert event_id_from_channel(channel_for_event(event_id)) == event_id
    assert event_id_from_channel(channel_for_event(event_id).encode()) == event_id


def test_event_id_from_channel_rejects_garbage():
    assert event_id_from_channel("slotlock:seats") is None
    assert event_id_from_channel("slotlock:seats:not-a-uuid") is None


def test_parse_message_builds_event_and_payload():
    event_id = uuid.uuid4()
    seat_id = uuid.uuid4()
    event = SeatEvent("seat.held", event_id, seat_id, "held")
    message = {
        "type": "pmessage",
        "channel": channel_for_event(event_id).encode(),
        "data": event.to_json().encode(),
    }

    parsed = parse_message(message)

    assert parsed is not None
    parsed_event_id, payload = parsed
    assert parsed_event_id == event_id
    assert payload["seat_id"] == str(seat_id)
    assert payload["status"] == "held"


def test_parse_message_ignores_non_pmessage():
    assert parse_message({"type": "message", "channel": "x", "data": "{}"}) is None


async def test_subscriber_dispatches_pmessages_to_local_sockets():
    manager = ConnectionManager()
    socket = FakeSocket()
    event_id = uuid.uuid4()
    await manager.connect(event_id, socket)

    event = SeatEvent("seat.held", event_id, uuid.uuid4(), "held")
    message = {
        "type": "pmessage",
        "channel": channel_for_event(event_id).encode(),
        "data": event.to_json().encode(),
    }
    pubsub = FakePubSub([message])
    subscriber = RedisSubscriber(FakeRedis(pubsub), manager)  # type: ignore[arg-type]

    subscriber.start()
    try:
        await _wait_for(lambda: bool(socket.sent))
    finally:
        await subscriber.stop()

    assert socket.sent == [json.loads(event.to_json())]
    assert pubsub.patterns == ["slotlock:seats:*"]


async def test_publish_events_is_noop_without_publisher():
    await publish_events([SeatEvent("seat.held", uuid.uuid4(), uuid.uuid4(), "held")])


async def test_publish_events_forwards_to_publisher():
    publisher = RecordingPublisher()
    set_publisher(publisher)
    event = SeatEvent("seat.held", uuid.uuid4(), uuid.uuid4(), "held")

    await publish_events([event])

    assert publisher.events == [event]


async def test_publish_events_swallows_publisher_errors():
    set_publisher(BoomPublisher())
    event = SeatEvent("seat.held", uuid.uuid4(), uuid.uuid4(), "held")

    await publish_events([event])


async def test_close_publisher_closes_and_clears():
    publisher = RecordingPublisher()
    set_publisher(publisher)

    await close_publisher()

    assert publisher.closed is True


def _token() -> str:
    return create_access_token(subject=str(uuid.uuid4()), role=Role.user)


def test_ws_rejects_missing_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/events/{uuid.uuid4()}") as ws:
            ws.receive_text()


def test_ws_rejects_invalid_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/events/{uuid.uuid4()}?token=not-a-jwt") as ws:
            ws.receive_text()


def test_ws_accepts_valid_token(client):
    event_id = uuid.uuid4()

    with client.websocket_connect(f"/ws/events/{event_id}?token={_token()}") as ws:
        message = ws.receive_json()

    assert message == {"type": "connected", "event_id": str(event_id)}


FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()


class LoopbackBroker:
    """A tiny in-memory stand-in for Redis pub/sub shared across instances."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict] = asyncio.Queue()

    def deliver(self, channel: str, data: str) -> None:
        self.queue.put_nowait(
            {
                "type": "pmessage",
                "pattern": "slotlock:seats:*",
                "channel": channel,
                "data": data,
            }
        )


class LoopbackClient:
    def __init__(self, broker: LoopbackBroker) -> None:
        self._broker = broker

    async def publish(self, channel: str, data: str) -> int:
        self._broker.deliver(channel, data)
        return 1

    async def aclose(self) -> None:
        pass


class LoopbackPubSub:
    def __init__(self, broker: LoopbackBroker) -> None:
        self._broker = broker
        self.patterns: list[str] = []

    async def psubscribe(self, pattern: str) -> None:
        self.patterns.append(pattern)

    async def punsubscribe(self, pattern: str) -> None:
        pass

    async def aclose(self) -> None:
        pass

    async def listen(self):
        while True:
            yield await self._broker.queue.get()


class LoopbackRedis:
    def __init__(self, broker: LoopbackBroker) -> None:
        self._broker = broker

    def pubsub(self) -> LoopbackPubSub:
        return LoopbackPubSub(self._broker)

    async def aclose(self) -> None:
        pass


async def test_publish_on_instance_a_reaches_client_on_instance_b():
    broker = LoopbackBroker()
    event_id = uuid.uuid4()
    seat_id = uuid.uuid4()
    event = SeatEvent("seat.held", event_id, seat_id, "held")

    manager_b = ConnectionManager()
    socket_b = FakeSocket()
    await manager_b.connect(event_id, socket_b)
    subscriber_b = RedisSubscriber(LoopbackRedis(broker), manager_b)  # type: ignore[arg-type]
    subscriber_b.start()
    try:
        publisher_a = RedisSeatPublisher(LoopbackClient(broker))  # type: ignore[arg-type]
        await publisher_a.publish_many([event])
        await _wait_for(lambda: bool(socket_b.sent))
    finally:
        await subscriber_b.stop()

    assert socket_b.sent == [json.loads(event.to_json())]


async def test_publish_after_commit_defers_until_commit():
    recorder = RecordingPublisher()
    set_publisher(recorder)
    fake_session = types.SimpleNamespace(info={})
    event = SeatEvent("seat.held", uuid.uuid4(), uuid.uuid4(), "held")

    publish_events_after_commit(fake_session, [event])  # type: ignore[arg-type]
    assert recorder.events == []

    await run_after_commit(fake_session)  # type: ignore[arg-type]
    assert recorder.events == [event]


async def _organizer_headers(async_client: httpx.AsyncClient) -> dict[str, str]:
    email = f"org-{uuid.uuid4().hex}@example.com"
    registered = await async_client.post(
        "/auth/register", json={"email": email, "password": "supersecret1"}
    )
    assert registered.status_code == 201, registered.text
    factory = get_session_factory()
    async with factory() as s, s.begin():
        await s.execute(update(User).where(User.email == email).values(role=Role.organizer))
    token = (
        await async_client.post("/auth/login", json={"email": email, "password": "supersecret1"})
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _user_headers(async_client: httpx.AsyncClient) -> dict[str, str]:
    email = f"usr-{uuid.uuid4().hex}@example.com"
    registered = await async_client.post(
        "/auth/register", json={"email": email, "password": "supersecret1"}
    )
    assert registered.status_code == 201, registered.text
    token = (
        await async_client.post("/auth/login", json={"email": email, "password": "supersecret1"})
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_hold_confirm_and_release_publish_after_commit(async_client: httpx.AsyncClient):
    organizer = await _organizer_headers(async_client)
    event_resp = await async_client.post(
        "/events",
        json={"title": "Realtime Wiring", "starts_at": FUTURE, "venue": "Hall"},
        headers=organizer,
    )
    assert event_resp.status_code == 201, event_resp.text
    event_id = event_resp.json()["id"]
    layout = await async_client.post(
        f"/events/{event_id}/layout",
        json={
            "seats": [
                {"label": "A1", "price_cents": 2500},
                {"label": "A2", "price_cents": 2500},
            ]
        },
        headers=organizer,
    )
    assert layout.status_code == 201, layout.text
    seats = {seat["label"]: seat["id"] for seat in layout.json()["seats"]}
    user = await _user_headers(async_client)

    recorder = RecordingPublisher()
    set_publisher(recorder)

    first = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["A1"]]}, headers=user
    )
    assert first.status_code == 201, first.text
    assert [e.type for e in recorder.events] == ["seat.held"]
    assert recorder.events[0].seat_id == uuid.UUID(seats["A1"])

    confirmed = await async_client.post(
        f"/bookings/{first.json()['hold_id']}/confirm", headers=user
    )
    assert confirmed.status_code == 201, confirmed.text
    assert recorder.events[-1].type == "seat.booked"

    second = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["A2"]]}, headers=user
    )
    assert second.status_code == 201, second.text
    released = await async_client.post(f"/holds/{second.json()['hold_id']}/release", headers=user)
    assert released.status_code == 200, released.text
    assert recorder.events[-1].type == "seat.released"
    assert recorder.events[-1].status == "available"
