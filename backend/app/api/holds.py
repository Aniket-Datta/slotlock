from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.models import Seat
from app.realtime.publisher import publish_events_after_commit
from app.schemas.hold import HoldCreate, HoldOut, HoldStatusOut, ReleaseOut
from app.services import booking
from app.services.booking import (
    EventNotFoundError,
    HoldLockTimeoutError,
    HoldNotFoundError,
    SeatsNotInEventError,
    SeatsUnavailableError,
)
from app.services.realtime import SeatEvent

router = APIRouter(prefix="/holds", tags=["holds"])


def _to_http(exc: booking.HoldError) -> HTTPException:
    if isinstance(exc, SeatsUnavailableError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "One or more seats are no longer available",
                "taken_seat_ids": sorted(str(s) for s in exc.taken_seat_ids),
            },
        )
    if isinstance(exc, SeatsNotInEventError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "One or more seats do not exist for this event",
                "missing_seat_ids": sorted(str(s) for s in exc.seat_ids),
            },
        )
    if isinstance(exc, EventNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    if isinstance(exc, HoldNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hold not found")
    if isinstance(exc, HoldLockTimeoutError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Timed out acquiring seat locks, please retry",
            headers={"Retry-After": "1"},
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("", response_model=HoldOut, status_code=status.HTTP_201_CREATED)
async def create_hold(
    payload: HoldCreate, current_user: CurrentUser, session: SessionDep
) -> HoldOut:
    try:
        hold = await booking.create_hold(
            session,
            user_id=current_user.id,
            event_id=payload.event_id,
            seat_ids=payload.seat_ids,
        )
    except booking.HoldError as exc:
        raise _to_http(exc) from None
    publish_events_after_commit(
        session,
        [
            SeatEvent("seat.held", hold.event_id, seat_id, "held", hold.hold_id)
            for seat_id in hold.seat_ids
        ],
    )
    return HoldOut(
        hold_id=hold.hold_id,
        event_id=hold.event_id,
        seat_ids=hold.seat_ids,
        expires_at=hold.expires_at,
    )


@router.post("/{hold_id}/release", response_model=ReleaseOut)
async def release_hold(
    hold_id: uuid.UUID, current_user: CurrentUser, session: SessionDep
) -> ReleaseOut:
    try:
        released = await booking.release_hold(session, user_id=current_user.id, hold_id=hold_id)
    except booking.HoldError as exc:
        raise _to_http(exc) from None
    event_id = await session.scalar(select(Seat.event_id).where(Seat.id == released[0]))
    if event_id is not None:
        publish_events_after_commit(
            session,
            [SeatEvent("seat.released", event_id, seat_id, "available") for seat_id in released],
        )
    return ReleaseOut(hold_id=hold_id, released_seat_ids=released)


@router.get("/{hold_id}", response_model=HoldStatusOut)
async def get_hold(
    hold_id: uuid.UUID, current_user: CurrentUser, session: SessionDep
) -> HoldStatusOut:
    hold = await booking.get_hold(session, user_id=current_user.id, hold_id=hold_id)
    if hold is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hold not found")
    now = datetime.now(UTC)
    remaining = (hold.expires_at - now).total_seconds()
    return HoldStatusOut(
        hold_id=hold.hold_id,
        event_id=hold.event_id,
        seat_ids=hold.seat_ids,
        expires_at=hold.expires_at,
        expired=remaining <= 0,
        seconds_remaining=max(0, int(remaining)),
    )
