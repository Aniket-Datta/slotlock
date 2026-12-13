"""Pydantic v2 request/response schemas for events and seat maps (Phase 3).

Response shapes are deliberately stable: ``SeatMapOut`` is the "reference truth"
that the Phase 8 WebSocket layer patches, and ``SeatOut.status`` already reflects
*effective* availability (an expired hold reads as ``available``) so the client
and later phases never diverge.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import SeatStatus

# --- requests ---------------------------------------------------------------


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    starts_at: datetime
    venue: str | None = Field(default=None, max_length=200)
    description: str | None = None


class EventUpdate(BaseModel):
    """Partial update; only provided fields are changed."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    starts_at: datetime | None = None
    venue: str | None = Field(default=None, max_length=200)
    description: str | None = None


class LayoutBlock(BaseModel):
    """A rectangular block of seats generated as ``{section}{row}-{nn}``."""

    section: str = Field(min_length=1, max_length=50)
    rows: int = Field(ge=1, le=200)
    seats_per_row: int = Field(ge=1, le=200)
    price_cents: int = Field(default=0, ge=0)


class SeatSpec(BaseModel):
    """An explicitly-specified seat (for irregular layouts)."""

    label: str = Field(min_length=1, max_length=50)
    section: str | None = Field(default=None, max_length=50)
    row: str | None = Field(default=None, max_length=20)
    price_cents: int = Field(default=0, ge=0)


class LayoutCreate(BaseModel):
    """Define a seat layout via generated blocks and/or explicit seats.

    ``replace=True`` wipes an event's existing seats first (only permitted while
    no seat is held or booked). At least one seat must be produced.
    """

    blocks: list[LayoutBlock] = Field(default_factory=list)
    seats: list[SeatSpec] = Field(default_factory=list)
    replace: bool = False


# --- responses --------------------------------------------------------------


class EventSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    venue: str | None
    starts_at: datetime
    created_at: datetime


class EventDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organizer_id: uuid.UUID
    title: str
    description: str | None
    venue: str | None
    starts_at: datetime
    created_at: datetime
    seat_count: int
    available_count: int


class EventList(BaseModel):
    items: list[EventSummary]
    total: int
    limit: int
    offset: int


class SeatOut(BaseModel):
    id: uuid.UUID
    section: str | None
    row: str | None
    label: str
    price_cents: int
    status: SeatStatus  # effective status (expired holds read as available)


class SeatMapOut(BaseModel):
    event_id: uuid.UUID
    as_of: datetime  # server time the snapshot was computed (WS gap handling)
    seats: list[SeatOut]


class SalesReport(BaseModel):
    event_id: uuid.UUID
    total_seats: int
    available: int
    held: int
    booked: int
    pending_bookings: int
    confirmed_bookings: int
    cancelled_bookings: int
    revenue_cents: int  # sum of seat price for confirmed bookings
