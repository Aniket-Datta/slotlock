from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.core.db import get_session_factory
from app.models import Booking, BookingStatus, Role, Seat, User

FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()


async def _register(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    return await client.post("/auth/register", json={"email": email, "password": password})


async def _login_token(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    resp = await client.post("/auth/login", json={"email": email, "password": password})
    return resp.json()["access_token"]


async def _as_role(client: httpx.AsyncClient, role: Role) -> dict[str, str]:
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


async def _seat_status(client: httpx.AsyncClient, event_id: str, label: str) -> str:
    resp = await client.get(f"/events/{event_id}/seats")
    assert resp.status_code == 200, resp.text
    return {seat["label"]: seat["status"] for seat in resp.json()["seats"]}[label]


async def _hold(client: httpx.AsyncClient, user: dict[str, str], event_id: str, *seat_ids: str):
    resp = await client.post(
        "/holds", json={"event_id": event_id, "seat_ids": list(seat_ids)}, headers=user
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["hold_id"]


async def _confirmed_count(event_id: str, seat_ids: list[str]) -> int:
    factory = get_session_factory()
    async with factory() as s:
        return int(
            await s.scalar(
                select(func.count())
                .select_from(Booking)
                .where(
                    Booking.event_id == uuid.UUID(event_id),
                    Booking.seat_id.in_([uuid.UUID(sid) for sid in seat_ids]),
                    Booking.status == BookingStatus.confirmed,
                )
            )
            or 0
        )


async def test_confirm_requires_auth(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post(f"/bookings/{uuid.uuid4()}/confirm")
    assert resp.status_code == 401


async def test_bookings_me_requires_auth(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.get("/bookings/me")
    assert resp.status_code == 401


async def test_confirm_creates_bookings_and_books_seats(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Confirm")
    seats = await _add_seats(async_client, organizer, event_id, ["A1", "A2", "A3"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["A1"], seats["A2"])

    resp = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["event_id"] == event_id
    assert {b["seat_id"] for b in body["bookings"]} == {seats["A1"], seats["A2"]}
    assert all(b["status"] == "confirmed" for b in body["bookings"])
    assert all(b["event_title"] == "Confirm" for b in body["bookings"])
    assert all(b["price_cents"] == 2500 for b in body["bookings"])

    assert await _seat_status(async_client, event_id, "A1") == "booked"
    assert await _seat_status(async_client, event_id, "A2") == "booked"
    assert await _seat_status(async_client, event_id, "A3") == "available"

    mine = await async_client.get("/bookings/me", headers=user)
    assert mine.status_code == 200, mine.text
    listing = mine.json()
    assert listing["total"] == 2
    assert {item["seat_id"] for item in listing["items"]} == {seats["A1"], seats["A2"]}


async def test_double_confirm_rejected_without_duplicate(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Double")
    seats = await _add_seats(async_client, organizer, event_id, ["B1"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["B1"])

    first = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    assert first.status_code == 201, first.text

    second = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    assert second.status_code == 404, second.text

    assert await _confirmed_count(event_id, [seats["B1"]]) == 1


async def test_confirm_expired_hold_rejected(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Expired")
    seats = await _add_seats(async_client, organizer, event_id, ["C1"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["C1"])

    factory = get_session_factory()
    async with factory() as s, s.begin():
        await s.execute(
            update(Seat)
            .where(Seat.id == uuid.UUID(seats["C1"]))
            .values(held_until=datetime.now(UTC) - timedelta(minutes=1))
        )

    resp = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    assert resp.status_code == 409, resp.text
    assert await _confirmed_count(event_id, [seats["C1"]]) == 0
    assert await _seat_status(async_client, event_id, "C1") == "available"


async def test_confirm_unknown_hold_404(async_client: httpx.AsyncClient) -> None:
    user = await _plain_user(async_client)
    resp = await async_client.post(f"/bookings/{uuid.uuid4()}/confirm", headers=user)
    assert resp.status_code == 404


async def test_confirm_other_users_hold_404(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Owner")
    seats = await _add_seats(async_client, organizer, event_id, ["D1"])
    owner = await _plain_user(async_client)
    stranger = await _plain_user(async_client)
    hold_id = await _hold(async_client, owner, event_id, seats["D1"])

    resp = await async_client.post(f"/bookings/{hold_id}/confirm", headers=stranger)
    assert resp.status_code == 404, resp.text
    assert await _confirmed_count(event_id, [seats["D1"]]) == 0


async def test_safety_net_blocks_duplicate_confirmed_booking(
    async_client: httpx.AsyncClient,
) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "SafetyNet")
    seats = await _add_seats(async_client, organizer, event_id, ["E1"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["E1"])
    assert (
        await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    ).status_code == 201

    factory = get_session_factory()
    async with factory() as s:
        owner_id = await s.scalar(
            select(Booking.user_id).where(
                Booking.event_id == uuid.UUID(event_id),
                Booking.seat_id == uuid.UUID(seats["E1"]),
            )
        )
    assert owner_id is not None
    with pytest.raises(IntegrityError):
        async with factory() as s, s.begin():
            s.add(
                Booking(
                    event_id=uuid.UUID(event_id),
                    seat_id=uuid.UUID(seats["E1"]),
                    user_id=owner_id,
                    status=BookingStatus.confirmed,
                )
            )

    assert await _confirmed_count(event_id, [seats["E1"]]) == 1


async def test_concurrent_confirms_of_independent_holds_both_succeed(
    async_client: httpx.AsyncClient,
) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Parallel")
    seats = await _add_seats(async_client, organizer, event_id, ["P1", "P2"])
    first = await _plain_user(async_client)
    second = await _plain_user(async_client)
    hold_one = await _hold(async_client, first, event_id, seats["P1"])
    hold_two = await _hold(async_client, second, event_id, seats["P2"])

    async def confirm(hold_id: str, user: dict[str, str]) -> int:
        resp = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
        return resp.status_code

    results = await asyncio.gather(
        confirm(hold_one, first),
        confirm(hold_two, second),
    )
    assert results == [201, 201], results
    assert await _confirmed_count(event_id, [seats["P1"]]) == 1
    assert await _confirmed_count(event_id, [seats["P2"]]) == 1


async def test_concurrent_confirm_same_hold_one_wins(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Race")
    seats = await _add_seats(async_client, organizer, event_id, ["R1", "R2"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["R1"], seats["R2"])

    async def confirm() -> int:
        resp = await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
        return resp.status_code

    results = sorted(await asyncio.gather(confirm(), confirm()))
    assert results[0] == 201, results
    assert results[1] in (404, 503), results
    assert await _confirmed_count(event_id, [seats["R1"], seats["R2"]]) == 2


async def test_get_booking_owner_admin_and_missing(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Read")
    seats = await _add_seats(async_client, organizer, event_id, ["F1"])
    owner = await _plain_user(async_client)
    stranger = await _plain_user(async_client)
    admin = await _as_role(async_client, Role.admin)
    hold_id = await _hold(async_client, owner, event_id, seats["F1"])
    confirmed = await async_client.post(f"/bookings/{hold_id}/confirm", headers=owner)
    booking_id = confirmed.json()["bookings"][0]["id"]

    mine = await async_client.get(f"/bookings/{booking_id}", headers=owner)
    assert mine.status_code == 200, mine.text
    assert mine.json()["id"] == booking_id

    forbidden = await async_client.get(f"/bookings/{booking_id}", headers=stranger)
    assert forbidden.status_code == 403, forbidden.text

    as_admin = await async_client.get(f"/bookings/{booking_id}", headers=admin)
    assert as_admin.status_code == 200, as_admin.text

    missing = await async_client.get(f"/bookings/{uuid.uuid4()}", headers=owner)
    assert missing.status_code == 404


async def test_confirm_consumes_the_hold(async_client: httpx.AsyncClient) -> None:
    organizer = await _as_role(async_client, Role.organizer)
    event_id = await _create_event(async_client, organizer, "Consume")
    seats = await _add_seats(async_client, organizer, event_id, ["G1"])
    user = await _plain_user(async_client)
    hold_id = await _hold(async_client, user, event_id, seats["G1"])

    assert (
        await async_client.post(f"/bookings/{hold_id}/confirm", headers=user)
    ).status_code == 201
    gone = await async_client.get(f"/holds/{hold_id}", headers=user)
    assert gone.status_code == 404
