from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import CurrentUser, SessionDep
from app.models import Role
from app.realtime.publisher import publish_events_after_commit
from app.schemas.booking import BookingList, BookingOut, ConfirmOut
from app.services import booking
from app.services.booking import (
    BookingAccessDeniedError,
    BookingConflictError,
    HoldExpiredError,
    HoldLockTimeoutError,
    HoldNotFoundError,
)
from app.services.realtime import SeatEvent

router = APIRouter(prefix="/bookings", tags=["bookings"])


def _to_http(exc: booking.HoldError) -> HTTPException:
    if isinstance(exc, HoldNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hold not found")
    if isinstance(exc, HoldExpiredError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Hold has expired")
    if isinstance(exc, BookingConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A confirmed booking already exists for one of these seats",
        )
    if isinstance(exc, BookingAccessDeniedError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this booking",
        )
    if isinstance(exc, HoldLockTimeoutError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Timed out acquiring seat locks, please retry",
            headers={"Retry-After": "1"},
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/{hold_id}/confirm", response_model=ConfirmOut, status_code=status.HTTP_201_CREATED)
async def confirm_hold(
    hold_id: uuid.UUID, current_user: CurrentUser, session: SessionDep
) -> ConfirmOut:
    try:
        confirmation = await booking.confirm_hold(session, user_id=current_user.id, hold_id=hold_id)
    except booking.HoldError as exc:
        raise _to_http(exc) from None
    publish_events_after_commit(
        session,
        [
            SeatEvent("seat.booked", view.event_id, view.seat_id, "booked")
            for view in confirmation.bookings
        ],
    )
    return ConfirmOut(
        event_id=confirmation.event_id,
        bookings=[BookingOut(**vars(view)) for view in confirmation.bookings],
    )


@router.get("/me", response_model=BookingList)
async def list_my_bookings(
    current_user: CurrentUser,
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> BookingList:
    total, page = await booking.list_user_bookings(
        session, user_id=current_user.id, limit=limit, offset=offset
    )
    return BookingList(
        items=[BookingOut(**vars(view)) for view in page],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{booking_id}", response_model=BookingOut)
async def get_booking(
    booking_id: uuid.UUID, current_user: CurrentUser, session: SessionDep
) -> BookingOut:
    try:
        view = await booking.get_user_booking(
            session,
            booking_id=booking_id,
            user_id=current_user.id,
            is_admin=current_user.role == Role.admin,
        )
    except BookingAccessDeniedError as exc:
        raise _to_http(exc) from None
    if view is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found")
    return BookingOut(**vars(view))
