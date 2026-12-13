"""Idempotent demo seed: an organizer, a demo user, one event, and a seat grid.

Run inside the backend container (schema must already be migrated):

    docker compose exec backend python -m app.seed

Re-running is safe: rows are matched by natural keys (user email, event
``(organizer_id, title)``, seat ``(event_id, label)``) and only created when
absent. Password hashing is inlined here on purpose; Phase 2 introduces the
shared ``app/core/security.py`` and this script will reuse it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from passlib.context import CryptContext
from sqlalchemy import select

from app.core.db import dispose_engine, get_session_factory
from app.models import Event, Role, Seat, SeatStatus, User

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Demo seat layout: one section, 5 rows of 10 seats = 50 seats at $25.00.
_SECTION = "A"
_ROWS = 5
_SEATS_PER_ROW = 10
_PRICE_CENTS = 2500

ORGANIZER_EMAIL = "organizer@slotlock.dev"
ORGANIZER_PASSWORD = "organizer1234"  # noqa: S105 - demo-only credential
DEMO_EMAIL = "demo@slotlock.dev"
DEMO_PASSWORD = "demo1234"  # noqa: S105 - demo-only credential
EVENT_TITLE = "SlotLock Launch Night"


async def _get_or_create_user(session, email: str, password: str, role: Role) -> User:
    existing = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        return existing
    user = User(email=email, password_hash=_pwd.hash(password), role=role)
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
    session_factory = get_session_factory()
    async with session_factory() as session:
        async with session.begin():
            organizer = await _get_or_create_user(
                session, ORGANIZER_EMAIL, ORGANIZER_PASSWORD, Role.organizer
            )
            await _get_or_create_user(session, DEMO_EMAIL, DEMO_PASSWORD, Role.user)
            event, created = await _get_or_create_event(session, organizer)
            if created:
                session.add_all(_build_seats(event))
                print(f"Seeded event {event.title!r} with {_ROWS * _SEATS_PER_ROW} seats.")
            else:
                print(f"Event {event.title!r} already present — nothing to do.")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(seed())
