from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models import BookingStatus


class BookingOut(BaseModel):
    """A confirmed (or otherwise) booking with flattened event/seat context.

    Flattening keeps the payload a single flat object the frontend can render
    directly without extra joins or nested lookups.
    """

    id: uuid.UUID
    event_id: uuid.UUID
    seat_id: uuid.UUID
    status: BookingStatus
    created_at: datetime
    event_title: str
    event_starts_at: datetime
    event_venue: str | None
    seat_label: str
    seat_section: str | None
    seat_row: str | None
    price_cents: int


class ConfirmOut(BaseModel):
    event_id: uuid.UUID
    bookings: list[BookingOut]


class BookingList(BaseModel):
    items: list[BookingOut]
    total: int
    limit: int
    offset: int
