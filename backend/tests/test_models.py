from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Base, Event, Role, Seat, SeatStatus, User


def test_metadata_registers_all_erd_tables() -> None:
    """A single ``import app.models`` must register every ERD table."""
    assert {"users", "events", "seats", "bookings", "payments"} <= set(Base.metadata.tables)


def test_seats_has_availability_index_and_label_uniqueness() -> None:
    seats = Base.metadata.tables["seats"]
    index_names = {ix.name for ix in seats.indexes}
    assert "seats_event_status_held_until_idx" in index_names
    constraint_names = {c.name for c in seats.constraints}
    assert "seats_event_id_label_key" in constraint_names


def test_bookings_has_partial_unique_confirmed_index() -> None:
    bookings = Base.metadata.tables["bookings"]
    confirmed = next(
        ix for ix in bookings.indexes if ix.name == "bookings_event_seat_confirmed_key"
    )
    assert confirmed.unique is True
    assert confirmed.dialect_options["postgresql"]["where"] is not None


async def test_create_event_with_seats_and_read_back(session: AsyncSession) -> None:
    suffix = uuid.uuid4().hex[:8]

    organizer = User(
        email=f"org-{suffix}@example.com",
        password_hash="not-a-real-hash",
        role=Role.organizer,
    )
    session.add(organizer)
    await session.flush()

    event = Event(
        organizer_id=organizer.id,
        title=f"Integration Event {suffix}",
        venue="Test Hall",
        starts_at=datetime.now(UTC) + timedelta(days=1),
    )
    session.add(event)
    await session.flush()

    session.add_all(
        [
            Seat(
                event_id=event.id,
                section="A",
                row="1",
                label=f"A1-{i:02d}",
                price_cents=1500,
            )
            for i in range(1, 4)
        ]
    )
    await session.flush()

    loaded = (
        await session.execute(
            select(Event).where(Event.id == event.id).options(selectinload(Event.seats))
        )
    ).scalar_one()

    assert loaded.organizer_id == organizer.id
    assert loaded.venue == "Test Hall"
    assert len(loaded.seats) == 3
    assert all(seat.status is SeatStatus.available for seat in loaded.seats)
    assert all(seat.held_by is None and seat.held_until is None for seat in loaded.seats)
    assert all(seat.version == 0 for seat in loaded.seats)
    assert {seat.price_cents for seat in loaded.seats} == {1500}
