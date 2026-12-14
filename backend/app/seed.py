"""Idempotent demo seed: an organizer, a demo user, one event, and a seat grid.

Run inside the backend container (schema must already be migrated) with the demo
passwords supplied explicitly — they are never hardcoded:

    docker compose exec \
        -e SEED_ORGANIZER_PASSWORD=... -e SEED_DEMO_PASSWORD=... \
        backend python -m app.seed

Re-running is safe: rows are matched by natural keys (user email, event
``(organizer_id, title)``, seat ``(event_id, label)``) and only created when
absent. Password hashing reuses the shared ``app/core/security.py`` helper so
seeded accounts hash identically to accounts created via ``/auth/register``.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.db import dispose_engine, get_session_factory
from app.core.security import hash_password
from app.models import Event, Role, Seat, SeatStatus, User

# Demo seat layout: one section, 5 rows of 10 seats = 50 seats at $25.00.
_SECTION = "A"
_ROWS = 5
_SEATS_PER_ROW = 10
_PRICE_CENTS = 2500

ORGANIZER_EMAIL = "organizer@slotlock.dev"
DEMO_EMAIL = "demo@slotlock.dev"
EVENT_TITLE = "SlotLock Launch Night"


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} must be set to run the demo seed.")
    return value


async def _get_or_create_user(session, email: str, password: str, role: Role) -> User:
    existing = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        return existing
    user = User(email=email, password_hash=hash_password(password), role=role)
    session.add(user)
    await session.flush()
    return user


async def _get_or_create_event(session, organizer: User) -> tuple[Event, bool]:
    stmt = select(Event).where(Event.organizer_id == organizer.id, Event.title == EVENT_TITLE)
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        return existing, False
    event = Event(
        organizer_id=organizer.id,
        title=EVENT_TITLE,
        description="A demo event with a 50-seat grid to exercise holds and bookings.",
        venue="The Concurrency Hall",
        starts_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.add(event)
    await session.flush()
    return event, True


def _build_seats(event: Event) -> list[Seat]:
    seats: list[Seat] = []
    for row in range(1, _ROWS + 1):
        for num in range(1, _SEATS_PER_ROW + 1):
            seats.append(
                Seat(
                    event_id=event.id,
                    section=_SECTION,
                    row=str(row),
                    label=f"{_SECTION}{row}-{num:02d}",
                    status=SeatStatus.available,
                    price_cents=_PRICE_CENTS,
                )
            )
    return seats


async def seed() -> None:
    if settings.app_env not in {"development", "test"}:
        raise SystemExit("Demo seeding is disabled outside development/test.")
    organizer_password = _required_env("SEED_ORGANIZER_PASSWORD")
    demo_password = _required_env("SEED_DEMO_PASSWORD")

    session_factory = get_session_factory()
    async with session_factory() as session:
        async with session.begin():
            organizer = await _get_or_create_user(
                session, ORGANIZER_EMAIL, organizer_password, Role.organizer
            )
            await _get_or_create_user(session, DEMO_EMAIL, demo_password, Role.user)
            event, created = await _get_or_create_event(session, organizer)
            if created:
                session.add_all(_build_seats(event))
                print(f"Seeded event {event.title!r} with {_ROWS * _SEATS_PER_ROW} seats.")
            else:
                print(f"Event {event.title!r} already present — nothing to do.")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(seed())
