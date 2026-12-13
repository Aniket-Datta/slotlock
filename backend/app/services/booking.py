from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Booking, BookingStatus, Event, Seat, SeatStatus

# Bound the time a hold waits on row locks so a hot seat surfaces as a fast,
# retryable failure instead of piling up behind a lock.
_LOCK_TIMEOUT = "5s"
_STATEMENT_TIMEOUT = "10s"


class HoldError(Exception):
    """Base class for hold failures."""


class EventNotFoundError(HoldError):
    def __init__(self, event_id: uuid.UUID) -> None:
        self.event_id = event_id
        super().__init__(f"Event {event_id} not found")


class SeatsNotInEventError(HoldError):
    def __init__(self, seat_ids: set[uuid.UUID]) -> None:
        self.seat_ids = seat_ids
        super().__init__("One or more seats do not exist for this event")


class SeatsUnavailableError(HoldError):
    def __init__(self, taken_seat_ids: set[uuid.UUID]) -> None:
        self.taken_seat_ids = taken_seat_ids
        super().__init__("One or more seats are no longer available")


class HoldNotFoundError(HoldError):
    def __init__(self, hold_id: uuid.UUID) -> None:
        self.hold_id = hold_id
        super().__init__("Hold not found or no longer active")


class HoldLockTimeoutError(HoldError):
    def __init__(self) -> None:
        super().__init__("Timed out acquiring seat locks, please retry")


class HoldExpiredError(HoldError):
    def __init__(self, hold_id: uuid.UUID) -> None:
        self.hold_id = hold_id
        super().__init__("Hold has expired; seats can no longer be confirmed")


class BookingConflictError(HoldError):
    def __init__(self, event_id: uuid.UUID) -> None:
        self.event_id = event_id
        super().__init__("A confirmed booking already exists for one of these seats")


class BookingAccessDeniedError(HoldError):
    def __init__(self) -> None:
        super().__init__("You do not have access to this booking")


@dataclass(frozen=True)
class Hold:
    hold_id: uuid.UUID
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID]
    expires_at: datetime


@dataclass(frozen=True)
class BookingView:
    """Flattened read model for a booking plus its event and seat context."""

    id: uuid.UUID
    event_id: uuid.UUID
    seat_id: uuid.UUID
    user_id: uuid.UUID
    status: BookingStatus
    created_at: datetime
    event_title: str
    event_starts_at: datetime
    event_venue: str | None
    seat_label: str
    seat_section: str | None
    seat_row: str | None
    price_cents: int


@dataclass(frozen=True)
class Confirmation:
    event_id: uuid.UUID
    bookings: list[BookingView]


def _new_expiry():
    # Server-side clock keeps the deadline independent of app-host clock skew.
    return func.clock_timestamp() + func.make_interval(0, 0, 0, 0, 0, settings.hold_ttl_minutes, 0)


async def _bind_timeouts(session: AsyncSession) -> None:
    if session.in_transaction():
        await session.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
        await session.execute(text(f"SET LOCAL statement_timeout = '{_STATEMENT_TIMEOUT}'"))


async def _find_existing_hold(
    session: AsyncSession, *, user_id: uuid.UUID, event_id: uuid.UUID, seat_ids: list[uuid.UUID]
) -> Hold | None:
    """Return the caller's already-active hold if it exactly covers ``seat_ids``.

    Keeps a retried hold idempotent: re-requesting the same seat set returns the
    existing hold instead of a fresh 409. Correctness never depends on this — the
    atomic ``UPDATE`` below is still the sole authority.
    """
    rows = (
        await session.execute(
            select(Seat.hold_id, func.count())
            .where(
                Seat.id.in_(seat_ids),
                Seat.event_id == event_id,
                Seat.status == SeatStatus.held,
                Seat.held_by == user_id,
                Seat.held_until > func.clock_timestamp(),
            )
            .group_by(Seat.hold_id)
        )
    ).all()
    if len(rows) != 1:
        return None
    hold_id, count = rows[0]
    if hold_id is None or count != len(seat_ids):
        return None
    expires_at = await session.scalar(
        select(func.max(Seat.held_until)).where(
            Seat.hold_id == hold_id,
            Seat.held_by == user_id,
            Seat.status == SeatStatus.held,
        )
    )
    if expires_at is None:
        return None
    return Hold(hold_id=hold_id, event_id=event_id, seat_ids=seat_ids, expires_at=expires_at)


async def create_hold(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    event_id: uuid.UUID,
    seat_ids: list[uuid.UUID],
) -> Hold:
    """Atomically place an all-or-nothing hold on ``seat_ids`` for one user.

    The precondition lives inside the single ``UPDATE ... RETURNING`` so there is
    no read-then-write gap: a seat is claimable only if it is available or its
    hold has expired. If fewer rows are claimed than requested, the caller's
    transaction is rolled back (no partial hold) and :class:`SeatsUnavailableError`
    is raised.
    """
    seat_ids = sorted(set(seat_ids))
    await _bind_timeouts(session)

    event_exists = await session.scalar(select(Event.id).where(Event.id == event_id))
    if event_exists is None:
        raise EventNotFoundError(event_id)

    present = set(
        (
            await session.execute(
                select(Seat.id).where(Seat.id.in_(seat_ids), Seat.event_id == event_id)
            )
        )
        .scalars()
        .all()
    )
    missing = set(seat_ids) - present
    if missing:
        raise SeatsNotInEventError(missing)

    existing = await _find_existing_hold(
        session, user_id=user_id, event_id=event_id, seat_ids=seat_ids
    )
    if existing is not None:
        return existing

    hold_id = uuid.uuid4()
    stmt = (
        update(Seat)
        .where(
            Seat.id.in_(seat_ids),
            Seat.event_id == event_id,
            or_(
                Seat.status == SeatStatus.available,
                and_(Seat.status == SeatStatus.held, Seat.held_until < func.clock_timestamp()),
            ),
        )
        .values(
            status=SeatStatus.held,
            held_by=user_id,
            held_until=_new_expiry(),
            hold_id=hold_id,
            version=Seat.version + 1,
        )
        .returning(Seat.id, Seat.held_until)
    )
    try:
        rows = (await session.execute(stmt)).all()
    except DBAPIError as exc:
        raise HoldLockTimeoutError from exc

    claimed = {row[0] for row in rows}
    if len(claimed) != len(seat_ids):
        raise SeatsUnavailableError(set(seat_ids) - claimed)

    expires_at = max(row[1] for row in rows)
    return Hold(hold_id=hold_id, event_id=event_id, seat_ids=seat_ids, expires_at=expires_at)


async def release_hold(
    session: AsyncSession, *, user_id: uuid.UUID, hold_id: uuid.UUID
) -> list[uuid.UUID]:
    """Free every seat still belonging to ``hold_id`` and owned by ``user_id``.

    Raises :class:`HoldNotFoundError` when the hold is unknown, already released,
    expired-and-stolen, or owned by someone else.
    """
    await _bind_timeouts(session)
    stmt = (
        update(Seat)
        .where(
            Seat.hold_id == hold_id,
            Seat.held_by == user_id,
            Seat.status == SeatStatus.held,
        )
        .values(
            status=SeatStatus.available,
            held_by=None,
            held_until=None,
            hold_id=None,
            version=Seat.version + 1,
        )
        .returning(Seat.id)
    )
    try:
        released = list((await session.execute(stmt)).scalars().all())
    except DBAPIError as exc:
        raise HoldLockTimeoutError from exc
    if not released:
        raise HoldNotFoundError(hold_id)
    return released


async def get_hold(session: AsyncSession, *, user_id: uuid.UUID, hold_id: uuid.UUID) -> Hold | None:
    """Look up an active hold (seats still held by ``user_id`` under ``hold_id``)."""
    rows = (
        await session.execute(
            select(Seat.id, Seat.event_id, Seat.held_until).where(
                Seat.hold_id == hold_id,
                Seat.held_by == user_id,
                Seat.status == SeatStatus.held,
            )
        )
    ).all()
    if not rows:
        return None
    event_id = rows[0][1]
    seat_ids = sorted(row[0] for row in rows)
    expires_at = max(row[2] for row in rows)
    return Hold(hold_id=hold_id, event_id=event_id, seat_ids=seat_ids, expires_at=expires_at)


def _view_select():
    """Single joined select backing every booking read (avoids N+1)."""
    return (
        select(
            Booking,
            Event.title,
            Event.starts_at,
            Event.venue,
            Seat.label,
            Seat.section,
            Seat.row,
            Seat.price_cents,
        )
        .join(Event, Event.id == Booking.event_id)
        .join(Seat, Seat.id == Booking.seat_id)
    )


def _row_to_view(row) -> BookingView:
    booking = row[0]
    return BookingView(
        id=booking.id,
        event_id=booking.event_id,
        seat_id=booking.seat_id,
        user_id=booking.user_id,
        status=booking.status,
        created_at=booking.created_at,
        event_title=row[1],
        event_starts_at=row[2],
        event_venue=row[3],
        seat_label=row[4],
        seat_section=row[5],
        seat_row=row[6],
        price_cents=row[7],
    )


async def confirm_hold(
    session: AsyncSession, *, user_id: uuid.UUID, hold_id: uuid.UUID
) -> Confirmation:
    """Convert the caller's active hold into confirmed bookings.

    Runs inside the caller's transaction: ``SELECT ... FOR UPDATE`` the held seat
    rows **ordered by id** (consistent lock order avoids deadlocks between
    concurrent confirmations), verify they are still held by ``user_id`` and not
    expired, then flip them to ``booked`` and insert one confirmed booking per
    seat. The partial unique index ``bookings_event_seat_confirmed_key`` is the
    final backstop: a duplicate confirmed booking is rejected by PostgreSQL even
    if application logic were wrong.

    Confirming an already-consumed/expired/foreign hold yields
    :class:`HoldNotFoundError` or :class:`HoldExpiredError` (never a second
    booking row).
    """
    await _bind_timeouts(session)

    lock_stmt = (
        select(Seat)
        .where(
            Seat.hold_id == hold_id,
            Seat.held_by == user_id,
            Seat.status == SeatStatus.held,
        )
        .order_by(Seat.id)
        .with_for_update()
    )
    try:
        seats = list((await session.execute(lock_stmt)).scalars().all())
    except DBAPIError as exc:
        raise HoldLockTimeoutError from exc

    if not seats:
        raise HoldNotFoundError(hold_id)

    now = await session.scalar(select(func.clock_timestamp()))
    if any(seat.held_until is None or seat.held_until <= now for seat in seats):
        raise HoldExpiredError(hold_id)

    event_id = seats[0].event_id
    event = await session.get(Event, event_id)
    if event is None:  # pragma: no cover - FK guarantees the event exists
        raise EventNotFoundError(event_id)

    for seat in seats:
        seat.status = SeatStatus.booked
        seat.held_by = None
        seat.held_until = None
        seat.hold_id = None
        seat.version += 1
        session.add(
            Booking(
                event_id=event_id,
                seat_id=seat.id,
                user_id=user_id,
                status=BookingStatus.confirmed,
            )
        )

    try:
        await session.flush()
    except IntegrityError as exc:
        # Safety net fired: a confirmed booking for this seat already exists.
        raise BookingConflictError(event_id) from exc

    seat_ids = [seat.id for seat in seats]
    rows = (
        await session.execute(
            _view_select()
            .where(
                Booking.seat_id.in_(seat_ids),
                Booking.status == BookingStatus.confirmed,
                Booking.user_id == user_id,
            )
            .order_by(Seat.label)
        )
    ).all()
    return Confirmation(event_id=event_id, bookings=[_row_to_view(row) for row in rows])


async def list_user_bookings(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[int, list[BookingView]]:
    """Return ``(total, page)`` of a user's bookings, newest first."""
    total = await session.scalar(
        select(func.count()).select_from(Booking).where(Booking.user_id == user_id)
    )
    rows = (
        await session.execute(
            _view_select()
            .where(Booking.user_id == user_id)
            .order_by(Booking.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return int(total or 0), [_row_to_view(row) for row in rows]


async def get_user_booking(
    session: AsyncSession,
    *,
    booking_id: uuid.UUID,
    user_id: uuid.UUID,
    is_admin: bool,
) -> BookingView | None:
    """Fetch one booking for its owner (or any admin).

    Returns ``None`` when the booking does not exist; raises
    :class:`BookingAccessDeniedError` when it exists but belongs to someone else.
    """
    row = (await session.execute(_view_select().where(Booking.id == booking_id))).first()
    if row is None:
        return None
    if row[0].user_id != user_id and not is_admin:
        raise BookingAccessDeniedError
    return _row_to_view(row)
