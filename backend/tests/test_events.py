"""Event & seat-map read/write integration tests (Phase 3).

Everything runs end-to-end against the real app and a real PostgreSQL via the
``async_client`` fixture (httpx + ASGITransport, so app + engine + test share one
event loop). Organizer-only routes need an ``organizer`` role; since ``register``
always creates a plain ``user`` (no privilege escalation over the wire), tests
elevate the role directly in the DB and then log in. Direct DB mutations are
committed through a short-lived session opened on the *same* loop so the app
(which uses its own per-request session) observes them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.core.db import get_session_factory
from app.models import Role, Seat, SeatStatus, User

FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()
PAST = (datetime.now(UTC) - timedelta(days=1)).isoformat()


def _unique_email() -> str:
    return f"test-{uuid.uuid4().hex}@example.com"


async def _register(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    return await client.post("/auth/register", json={"email": email, "password": password})


async def _login_token(
    client: httpx.AsyncClient, email: str, password: str = "supersecret1"
) -> str:
    resp = await client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


async def _set_role(email: str, role: Role) -> None:
    """Promote a user directly in the DB (commit so the app sees it)."""
    factory = get_session_factory()
    async with factory() as s:
        await s.execute(update(User).where(User.email == email).values(role=role))
        await s.commit()


async def _organizer(client: httpx.AsyncClient) -> tuple[str, dict[str, str]]:
    """Register + elevate + login an organizer; return (email, auth header)."""
    email = _unique_email()
    assert (await _register(client, email)).status_code == 201
    await _set_role(email, Role.organizer)
    token = await _login_token(client, email)
    return email, {"Authorization": f"Bearer {token}"}


async def _plain_user(client: httpx.AsyncClient) -> dict[str, str]:
    email = _unique_email()
    assert (await _register(client, email)).status_code == 201
    token = await _login_token(client, email)
    return {"Authorization": f"Bearer {token}"}


async def _create_event(
    client: httpx.AsyncClient, headers: dict[str, str], title: str = "Concert"
) -> str:
    resp = await client.post(
        "/events",
        headers=headers,
        json={"title": title, "starts_at": FUTURE, "venue": "Main Hall"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# --- create / RBAC ----------------------------------------------------------


async def test_organizer_can_create_event(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    resp = await async_client.post(
        "/events",
        headers=headers,
        json={"title": "Gala", "starts_at": FUTURE, "venue": "Hall A"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "Gala"
    assert body["venue"] == "Hall A"
    assert body["seat_count"] == 0
    assert body["available_count"] == 0
    assert "organizer_id" in body


async def test_plain_user_cannot_create_event(async_client: httpx.AsyncClient) -> None:
    headers = await _plain_user(async_client)
    resp = await async_client.post(
        "/events",
        headers=headers,
        json={"title": "Nope", "starts_at": FUTURE},
    )
    assert resp.status_code == 403


async def test_create_event_requires_auth(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.post("/events", json={"title": "Nope", "starts_at": FUTURE})
    assert resp.status_code == 401


async def test_create_event_rejects_blank_title(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    resp = await async_client.post(
        "/events", headers=headers, json={"title": "", "starts_at": FUTURE}
    )
    assert resp.status_code == 422


# --- update / ownership -----------------------------------------------------


async def test_owner_can_update_event(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    resp = await async_client.put(f"/events/{event_id}", headers=headers, json={"title": "Renamed"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["title"] == "Renamed"
    # Unset fields are untouched (partial update).
    assert resp.json()["venue"] == "Main Hall"


async def test_non_owner_cannot_update_event(async_client: httpx.AsyncClient) -> None:
    _, owner_headers = await _organizer(async_client)
    event_id = await _create_event(async_client, owner_headers)

    _, other_headers = await _organizer(async_client)
    resp = await async_client.put(
        f"/events/{event_id}", headers=other_headers, json={"title": "Hijacked"}
    )
    assert resp.status_code == 403


async def test_update_missing_event_404(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    resp = await async_client.put(f"/events/{uuid.uuid4()}", headers=headers, json={"title": "X"})
    assert resp.status_code == 404


# --- layout -----------------------------------------------------------------


async def test_layout_generates_seats_from_blocks(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    resp = await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={"blocks": [{"section": "A", "rows": 2, "seats_per_row": 3, "price_cents": 2500}]},
    )
    assert resp.status_code == 201, resp.text
    seats = resp.json()["seats"]
    assert len(seats) == 6
    labels = [s["label"] for s in seats]
    assert labels == ["A1-01", "A1-02", "A1-03", "A2-01", "A2-02", "A2-03"]
    assert all(s["status"] == "available" for s in seats)
    assert all(s["price_cents"] == 2500 for s in seats)

    # Event detail now reflects the seat counts.
    detail = await async_client.get(f"/events/{event_id}")
    assert detail.status_code == 200
    assert detail.json()["seat_count"] == 6
    assert detail.json()["available_count"] == 6


async def test_layout_duplicate_label_rejected(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    resp = await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={
            "seats": [
                {"label": "X1", "price_cents": 100},
                {"label": "X1", "price_cents": 100},
            ]
        },
    )
    assert resp.status_code == 400


async def test_layout_conflict_with_existing_without_replace(
    async_client: httpx.AsyncClient,
) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    first = await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={"seats": [{"label": "S1", "price_cents": 100}]},
    )
    assert first.status_code == 201
    # Re-adding the same label without replace violates the unique constraint.
    dup = await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={"seats": [{"label": "S1", "price_cents": 100}]},
    )
    assert dup.status_code == 409


async def test_layout_empty_rejected(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    resp = await async_client.post(f"/events/{event_id}/layout", headers=headers, json={})
    assert resp.status_code == 400


# --- public list / pagination -----------------------------------------------


async def test_list_events_pagination_and_upcoming(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    marker = uuid.uuid4().hex[:8]
    for i in range(3):
        await _create_event(async_client, headers, title=f"evt-{marker}-{i}")

    resp = await async_client.get("/events", params={"limit": 2, "offset": 0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert len(body["items"]) <= 2
    assert body["total"] >= 3


async def test_list_events_excludes_past_when_upcoming(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    resp = await async_client.post(
        "/events",
        headers=headers,
        json={"title": "Past Show", "starts_at": PAST, "venue": "Old"},
    )
    assert resp.status_code == 201
    past_id = resp.json()["id"]

    upcoming = await async_client.get("/events", params={"upcoming": True, "limit": 100})
    ids_upcoming = {e["id"] for e in upcoming.json()["items"]}
    assert past_id not in ids_upcoming

    allev = await async_client.get("/events", params={"upcoming": False, "limit": 100})
    ids_all = {e["id"] for e in allev.json()["items"]}
    assert past_id in ids_all


async def test_get_event_404(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.get(f"/events/{uuid.uuid4()}")
    assert resp.status_code == 404


# --- seat-map effective availability (headline DoD) -------------------------


async def test_seat_map_expired_hold_reads_available(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    layout = await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={"seats": [{"label": "H1", "price_cents": 500}, {"label": "H2", "price_cents": 500}]},
    )
    assert layout.status_code == 201
    seats = {s["label"]: s["id"] for s in layout.json()["seats"]}

    # H1: an EXPIRED hold -> must read as available.
    # H2: an ACTIVE hold  -> must read as held.
    factory = get_session_factory()
    async with factory() as s:
        await s.execute(
            update(Seat)
            .where(Seat.id == uuid.UUID(seats["H1"]))
            .values(status=SeatStatus.held, held_until=datetime.now(UTC) - timedelta(minutes=5))
        )
        await s.execute(
            update(Seat)
            .where(Seat.id == uuid.UUID(seats["H2"]))
            .values(status=SeatStatus.held, held_until=datetime.now(UTC) + timedelta(minutes=5))
        )
        await s.commit()

    resp = await async_client.get(f"/events/{event_id}/seats")
    assert resp.status_code == 200, resp.text
    by_label = {s["label"]: s for s in resp.json()["seats"]}
    assert by_label["H1"]["status"] == "available"  # expired hold surfaced as available
    assert by_label["H2"]["status"] == "held"  # active hold stays held
    assert "as_of" in resp.json()

    # Event detail availability counts the expired-hold seat as available too.
    detail = await async_client.get(f"/events/{event_id}")
    assert detail.json()["seat_count"] == 2
    assert detail.json()["available_count"] == 1


async def test_seat_map_missing_event_404(async_client: httpx.AsyncClient) -> None:
    resp = await async_client.get(f"/events/{uuid.uuid4()}/seats")
    assert resp.status_code == 404


# --- sales report -----------------------------------------------------------


async def test_sales_report_counts(async_client: httpx.AsyncClient) -> None:
    _, headers = await _organizer(async_client)
    event_id = await _create_event(async_client, headers)
    await async_client.post(
        f"/events/{event_id}/layout",
        headers=headers,
        json={"blocks": [{"section": "A", "rows": 1, "seats_per_row": 4, "price_cents": 1000}]},
    )
    resp = await async_client.get(f"/events/{event_id}/sales", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_seats"] == 4
    assert body["available"] == 4
    assert body["held"] == 0
    assert body["booked"] == 0
    assert body["confirmed_bookings"] == 0
    assert body["revenue_cents"] == 0


async def test_sales_report_forbidden_for_non_owner(async_client: httpx.AsyncClient) -> None:
    _, owner_headers = await _organizer(async_client)
    event_id = await _create_event(async_client, owner_headers)
    _, other_headers = await _organizer(async_client)
    resp = await async_client.get(f"/events/{event_id}/sales", headers=other_headers)
    assert resp.status_code == 403


@pytest.mark.parametrize("path", ["", "/sales"])
async def test_organizer_routes_require_auth(async_client: httpx.AsyncClient, path: str) -> None:
    # Unauthenticated access to organizer-scoped routes is rejected.
    if path == "":
        resp = await async_client.post("/events", json={"title": "x", "starts_at": FUTURE})
    else:
        resp = await async_client.get(f"/events/{uuid.uuid4()}/sales")
    assert resp.status_code == 401
