from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class HoldCreate(BaseModel):
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)


class HoldOut(BaseModel):
    hold_id: uuid.UUID
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID]
    expires_at: datetime


class HoldStatusOut(BaseModel):
    hold_id: uuid.UUID
    event_id: uuid.UUID
    seat_ids: list[uuid.UUID]
    expires_at: datetime
    expired: bool
    seconds_remaining: int


class ReleaseOut(BaseModel):
    hold_id: uuid.UUID
    released_seat_ids: list[uuid.UUID]
