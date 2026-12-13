from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.core.db import get_session_factory
from app.models import Role, Seat, SeatStatus, User
from app.services import booking

FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()


async def _register(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    return await client.post("/auth/register", json={"email": email, "password": password})


async def _login_token(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    resp = await client.post("/auth/login", json={"email": email, "password": password})
    return resp.json()["access_token"]


async def _as_role(client: httpx.AsyncClient, role: Role) -> dict[str, str]:
    """Register a user, promote them in the DB, and return an auth header."""
    email = f"user-{uuid.uuid4().hex}@example.com"
    assert (await _register(client, email)).status_code == 201
    factory = get_session_factory()
    async with factory() as s, s.begin():
        await s.execute(update(User).where(User.email == email).values(role=role))
    token = await _login_token(client, email)
    return {"Authorization": f"Bearer {token}"}


async def _create_event(client: httpx.AsyncClient, headers: dict[str, str], title: str) -> str:
    resp = await client.post(
        "/events",
        json={"title": title, "starts_at": FUTURE, "venue": "Test Hall"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _add_seats(
    client: httpx.AsyncClient, headers: dict[str, str], event_id: str, labels: list[str]
) -> dict[str, str]:
    resp = await client.post(
        f"/events/{event_id}/layout",
        json={"seats": [{"label": label, "price_cents": 2500} for label in labels]},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return {seat["label"]: seat["id"] for seat in resp.json()["seats"]}


async def _plain_user(client: httpx.AsyncClient) -> dict[str, str]:
    email = f"user-{uuid.uuid4().hex}@example.com"
    assert (await _register(client, email)).status_code == 201
    token = await _login_token(client, email)
    return {"Authorization": f"Bearer {token}"}


async def _insert_users(count: int) -> list[uuid.UUID]:
    factory = get_session_factory()
    ids: list[uuid.UUID] = []
    async with factory() as s, s.begin():
        for _ in range(count):
            user = User(
                id=uuid.uuid4(),
                email=f"race-{uuid.uuid4().hex}@example.com",
                password_hash="x",
                role=Role.user,
            )
            s.add(user)
            ids.append(user.id)
    return ids


async def _seat_status(client: httpx.AsyncClient, event_id: str, label: str) -> str:
    resp = await client.get(f"/events/{event_id}/seats")
    assert resp.status_code == 200, resp.text
    return {seat["label"]: seat["status"] for seat in resp.json()["seats"]}[label]


async def test_hold_requires_auth(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post(
        "/holds", json={"event_id": str(uuid.uuid4()), "seat_ids": [str(uuid.uuid4())]}
    )
    assert resp.status_code == 401


async def test_hold_succeeds_and_marks_seat_held(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Hold Test")
    seats = await _add_seats(async_client, organizer, event_id, ["A1", "A2"])
    user = await _plain_user(async_client)

    resp = await async_client.post(
        "/holds",
        json={"event_id": event_id, "seat_ids": [seats["A1"]]},
        headers=user,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["seat_ids"] == [seats["A1"]]
    assert body["hold_id"]
    assert await _seat_status(async_client, event_id, "A1") == "held"
    assert await _seat_status(async_client, event_id, "A2") == "available"


async def test_all_or_nothing_frees_nothing_on_conflict(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "AON Test")
    seats = await _add_seats(async_client, organizer, event_id, ["B1", "B2"])
    first = await _plain_user(async_client)
    second = await _plain_user(async_client)

    held = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["B1"]]}, headers=first
    )
    assert held.status_code == 201, held.text

    conflict = await async_client.post(
        "/holds",
        json={"event_id": event_id, "seat_ids": [seats["B1"], seats["B2"]]},
        headers=second,
    )
    assert conflict.status_code == 409, conflict.text
    assert seats["B1"] in conflict.json()["detail"]["taken_seat_ids"]

    # B2 was swept into the failed attempt's UPDATE but must remain free.
    assert await _seat_status(async_client, event_id, "B2") == "available"


async def test_repeated_hold_is_idempotent(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Idempotency")
    seats = await _add_seats(async_client, organizer, event_id, ["C1"])
    user = await _plain_user(async_client)

    first = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["C1"]]}, headers=user
    )
    assert first.status_code == 201, first.text
    second = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["C1"]]}, headers=user
    )
    assert second.status_code == 201, second.text
    assert second.json()["hold_id"] == first.json()["hold_id"]


async def test_expired_hold_can_be_reclaimed(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Reclaim")
    seats = await _add_seats(async_client, organizer, event_id, ["D1"])
    previous_holder = (await _insert_users(1))[0]

    factory = get_session_factory()
    async with factory() as s, s.begin():
        await s.execute(
            update(Seat)
            .where(Seat.id == uuid.UUID(seats["D1"]))
            .values(
                status=SeatStatus.held,
                held_by=previous_holder,
                held_until=datetime.now(UTC) - timedelta(minutes=5),
                hold_id=uuid.uuid4(),
                version=Seat.version + 1,
            )
        )

    user = await _plain_user(async_client)
    resp = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["D1"]]}, headers=user
    )
    assert resp.status_code == 201, resp.text
    assert await _seat_status(async_client, event_id, "D1") == "held"


async def test_release_frees_seat_and_is_owner_only(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Release")
    seats = await _add_seats(async_client, organizer, event_id, ["E1"])
    owner = await _plain_user(async_client)
    stranger = await _plain_user(async_client)

    held = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["E1"]]}, headers=owner
    )
    hold_id = held.json()["hold_id"]

    forbidden = await async_client.post(f"/holds/{hold_id}/release", headers=stranger)
    assert forbidden.status_code == 404

    released = await async_client.post(f"/holds/{hold_id}/release", headers=owner)
    assert released.status_code == 200, released.text
    assert released.json()["released_seat_ids"] == [seats["E1"]]
    assert await _seat_status(async_client, event_id, "E1") == "available"

    again = await async_client.post(f"/holds/{hold_id}/release", headers=owner)
    assert again.status_code == 404


async def test_hold_status_reports_remaining(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Status")
    seats = await _add_seats(async_client, organizer, event_id, ["F1"])
    user = await _plain_user(async_client)

    held = await async_client.post(
        "/holds", json={"event_id": event_id, "seat_ids": [seats["F1"]]}, headers=user
    )
    hold_id = held.json()["hold_id"]

    resp = await async_client.get(f"/holds/{hold_id}", headers=user)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["expired"] is False
    assert body["seconds_remaining"] > 0
    assert body["seat_ids"] == [seats["F1"]]


async def test_hold_rejects_seat_from_other_event(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_a = await _create_event(async_client, organizer, "Event A")
    event_b = await _create_event(async_client, organizer, "Event B")
    await _add_seats(async_client, organizer, event_a, ["G1"])
    seats_b = await _add_seats(async_client, organizer, event_b, ["G1"])
    user = await _plain_user(async_client)

    resp = await async_client.post(
        "/holds",
        json={"event_id": event_a, "seat_ids": [seats_b["G1"]]},
        headers=user,
    )
    assert resp.status_code == 400, resp.text
    assert seats_b["G1"] in resp.json()["detail"]["missing_seat_ids"]
    assert await _seat_status(async_client, event_a, "G1") == "available"


async def test_concurrent_holds_same_seat_exactly_one_winner(
    async_client: httpx.AsyncClient,
) -> None:
    """Headline DoD: N concurrent hold attempts on one seat -> exactly 1 wins."""
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Race")
    seats = await _add_seats(async_client, organizer, event_id, ["R1"])
    seat_id = uuid.UUID(seats["R1"])
    event_uuid = uuid.UUID(event_id)

    contenders = await _insert_users(8)
    factory = get_session_factory()

    async def attempt(user_id: uuid.UUID) -> str:
        async with factory() as session:
            try:
                async with session.begin():
                    await booking.create_hold(
                        session, user_id=user_id, event_id=event_uuid, seat_ids=[seat_id]
                    )
                return "won"
            except booking.SeatsUnavailableError:
                return "lost"

    results = await asyncio.gather(*(attempt(uid) for uid in contenders))

    assert results.count("won") == 1, results
    assert results.count("lost") == len(contenders) - 1
    assert await _seat_status(async_client, event_id, "R1") == "held"

    async with factory() as s:
        held_rows = (
            await s.execute(
                select(Seat.hold_id, Seat.held_by).where(
                    Seat.id == seat_id, Seat.status == SeatStatus.held
                )
            )
        ).all()
    assert len(held_rows) == 1
    assert held_rows[0][1] in contenders


@pytest.mark.parametrize("method", ["get", "post"])
async def test_hold_endpoints_require_auth(method: str, async_client: httpx.AsyncClient) -> None:
    hold_id = str(uuid.uuid4())
    if method == "get":
        resp = await async_client.get(f"/holds/{hold_id}")
    else:
        resp = await async_client.post(f"/holds/{hold_id}/release")
    assert resp.status_code == 401
