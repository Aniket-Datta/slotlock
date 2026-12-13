"""Event and seat-map routes (Phase 3).

Public reads expose the authoritative seat map from PostgreSQL. Availability is
computed *lazily* in SQL: a seat is effectively available when its stored status
is ``available`` OR it is ``held`` but the hold has already expired
(``held_until < now()``). Doing this in the read query keeps the client and the
later concurrency phases consistent.

Organizer writes (create/update/layout/sales) are role-gated and ownership-checked
so an organizer can only touch their own events (admins may touch any).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, SessionDep, require_role
from app.models import Booking, BookingStatus, Event, Role, Seat, SeatStatus
from app.schemas.event import (
    EventCreate,
    EventDetail,
    EventList,
    EventSummary,
    EventUpdate,
    LayoutCreate,
    SalesReport,
    SeatMapOut,
    SeatOut,
)

router = APIRouter(prefix="/events", tags=["events"])

# Organizer-or-admin guard reused across all mutating/organizer routes.
OrganizerUser = Annotated[object, Depends(require_role(Role.organizer, Role.admin))]


def _effective_available():
    """SQL predicate: seat is effectively available (incl. expired holds)."""
    return or_(
        Seat.status == SeatStatus.available,
        and_(Seat.status == SeatStatus.held, Seat.held_until < func.now()),
    )


async def _load_owned_event(event_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Event:
    event = await session.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    if user.role != Role.admin and event.organizer_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not own this event",
        )
    return event


# --- public reads -----------------------------------------------------------


@router.get("", response_model=EventList)
async def list_events(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    upcoming: Annotated[bool, Query()] = True,
) -> EventList:
    where = (Event.starts_at >= func.now(),) if upcoming else ()
    total = (
        await session.execute(select(func.count()).select_from(Event).where(*where))
    ).scalar_one()
    rows = (
        (
            await session.execute(
                select(Event)
                .where(*where)
                .order_by(Event.starts_at.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return EventList(
        items=[EventSummary.model_validate(e) for e in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{event_id}", response_model=EventDetail)
async def get_event(event_id: uuid.UUID, session: SessionDep) -> EventDetail:
    event = await session.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    seat_count, available_count = (
        await session.execute(
            select(
                func.count(Seat.id),
                func.count(Seat.id).filter(_effective_available()),
            ).where(Seat.event_id == event_id)
        )
    ).one()
    return EventDetail(
        id=event.id,
        organizer_id=event.organizer_id,
        title=event.title,
        description=event.description,
        venue=event.venue,
        starts_at=event.starts_at,
        created_at=event.created_at,
        seat_count=seat_count,
        available_count=available_count,
    )


@router.get("/{event_id}/seats", response_model=SeatMapOut)
async def get_seat_map(event_id: uuid.UUID, session: SessionDep) -> SeatMapOut:
    event = await session.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    # Effective status: an expired hold is surfaced as available.
    effective_status = case(
        (_effective_available(), SeatStatus.available.value),
        else_=Seat.status,
    ).label("status")

    rows = (
        await session.execute(
            select(
                Seat.id,
                Seat.section,
                Seat.row,
                Seat.label,
                Seat.price_cents,
                effective_status,
            )
            .where(Seat.event_id == event_id)
            .order_by(Seat.label.asc())
        )
    ).all()

    seats = [SeatOut.model_validate(r._mapping) for r in rows]
    return SeatMapOut(event_id=event_id, as_of=datetime.now(UTC), seats=seats)


# --- organizer writes -------------------------------------------------------


@router.post("", response_model=EventDetail, status_code=status.HTTP_201_CREATED)
async def create_event(
    payload: EventCreate,
    current_user: CurrentUser,
    session: SessionDep,
    _: OrganizerUser,
) -> EventDetail:
    event = Event(
        organizer_id=current_user.id,
        title=payload.title,
        description=payload.description,
        venue=payload.venue,
        starts_at=payload.starts_at,
    )
    session.add(event)
    await session.flush()
    return EventDetail(
        id=event.id,
        organizer_id=event.organizer_id,
        title=event.title,
        description=event.description,
        venue=event.venue,
        starts_at=event.starts_at,
        created_at=event.created_at,
        seat_count=0,
        available_count=0,
    )


@router.put("/{event_id}", response_model=EventDetail)
async def update_event(
    event_id: uuid.UUID,
    payload: EventUpdate,
    current_user: CurrentUser,
    session: SessionDep,
    _: OrganizerUser,
) -> EventDetail:
    event = await _load_owned_event(event_id, current_user, session)
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(event, field, value)
    await session.flush()
    seat_count, available_count = (
        await session.execute(
            select(
                func.count(Seat.id),
                func.count(Seat.id).filter(_effective_available()),
            ).where(Seat.event_id == event_id)
        )
    ).one()
    return EventDetail(
        id=event.id,
        organizer_id=event.organizer_id,
        title=event.title,
        description=event.description,
        venue=event.venue,
        starts_at=event.starts_at,
        created_at=event.created_at,
        seat_count=seat_count,
        available_count=available_count,
    )


@router.post("/{event_id}/layout", response_model=SeatMapOut, status_code=status.HTTP_201_CREATED)
async def create_layout(
    event_id: uuid.UUID,
    payload: LayoutCreate,
    current_user: CurrentUser,
    session: SessionDep,
    _: OrganizerUser,
) -> SeatMapOut:
    event = await _load_owned_event(event_id, current_user, session)

    # Build the seat set from generated blocks and/or explicit seats.
    new_seats: list[Seat] = []
    seen_labels: set[str] = set()

    def _add(section: str | None, row: str | None, label: str, price_cents: int) -> None:
        if label in seen_labels:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate seat label in layout: {label}",
            )
        seen_labels.add(label)
        new_seats.append(
            Seat(
                event_id=event.id,
                section=section,
                row=row,
                label=label,
                price_cents=price_cents,
            )
        )

    for block in payload.blocks:
        for r in range(1, block.rows + 1):
            for n in range(1, block.seats_per_row + 1):
                _add(block.section, str(r), f"{block.section}{r}-{n:02d}", block.price_cents)
    for spec in payload.seats:
        _add(spec.section, spec.row, spec.label, spec.price_cents)

    if not new_seats:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Layout must produce at least one seat",
        )

    # Replacing is only safe while nothing is held or booked.
    if payload.replace:
        active = (
            await session.execute(
                select(func.count(Seat.id)).where(
                    Seat.event_id == event.id,
                    Seat.status != SeatStatus.available,
                )
            )
        ).scalar_one()
        if active:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot replace layout while seats are held or booked",
            )
        existing = (
            (await session.execute(select(Seat).where(Seat.event_id == event.id))).scalars().all()
        )
        for seat in existing:
            await session.delete(seat)
        await session.flush()

    session.add_all(new_seats)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Seat labels conflict with existing seats for this event",
        ) from exc

    rows = (
        (await session.execute(select(Seat).where(Seat.event_id == event.id).order_by(Seat.label)))
        .scalars()
        .all()
    )
    seats = [
        SeatOut(
            id=s.id,
            section=s.section,
            row=s.row,
            label=s.label,
            price_cents=s.price_cents,
            status=s.status,
        )
        for s in rows
    ]
    return SeatMapOut(event_id=event.id, as_of=datetime.now(UTC), seats=seats)


@router.get("/{event_id}/sales", response_model=SalesReport)
async def get_sales(
    event_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
    _: OrganizerUser,
) -> SalesReport:
    event = await _load_owned_event(event_id, current_user, session)

    total_seats, available, held, booked = (
        await session.execute(
            select(
                func.count(Seat.id),
                func.count(Seat.id).filter(Seat.status == SeatStatus.available),
                func.count(Seat.id).filter(Seat.status == SeatStatus.held),
                func.count(Seat.id).filter(Seat.status == SeatStatus.booked),
            ).where(Seat.event_id == event.id)
        )
    ).one()

    pending_b, confirmed_b, cancelled_b = (
        await session.execute(
            select(
                func.count(Booking.id).filter(Booking.status == BookingStatus.pending),
                func.count(Booking.id).filter(Booking.status == BookingStatus.confirmed),
                func.count(Booking.id).filter(Booking.status == BookingStatus.cancelled),
            ).where(Booking.event_id == event.id)
        )
    ).one()

    revenue_cents = (
        await session.execute(
            select(func.coalesce(func.sum(Seat.price_cents), 0))
            .select_from(Booking)
            .join(Seat, Seat.id == Booking.seat_id)
            .where(
                Booking.event_id == event.id,
                Booking.status == BookingStatus.confirmed,
            )
        )
    ).scalar_one()

    return SalesReport(
        event_id=event.id,
        total_seats=total_seats,
        available=available,
        held=held,
        booked=booked,
        pending_bookings=pending_b,
        confirmed_bookings=confirmed_b,
        cancelled_bookings=cancelled_b,
        revenue_cents=revenue_cents,
    )
