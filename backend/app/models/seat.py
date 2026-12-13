from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPKMixin
from app.models.enums import SeatStatus

if TYPE_CHECKING:
    from app.models.booking import Booking
    from app.models.event import Event


class Seat(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "seats"
    __table_args__ = (
        # A seat label is unique within its event ("A-12" once per event).
        UniqueConstraint("event_id", "label", name="seats_event_id_label_key"),
        # Drives both availability reads and the expiry sweep: filter by event,
        # narrow by status, and compare held_until for expired-hold reclaim.
        Index("seats_event_status_held_until_idx", "event_id", "status", "held_until"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"),
        index=True,
    )
    section: Mapped[str | None] = mapped_column(String(50), default=None)
    row: Mapped[str | None] = mapped_column(String(20), default=None)
    label: Mapped[str] = mapped_column(String(50))
    status: Mapped[SeatStatus] = mapped_column(
        SAEnum(
            SeatStatus, native_enum=False, create_constraint=True, length=16, validate_strings=True
        ),
        default=SeatStatus.available,
        server_default=SeatStatus.available.value,
        nullable=False,
    )
    # Money stored as integer minor units (cents) — never floats.
    price_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # Hold bookkeeping (authoritative in PG; Redis is never trusted here).
    held_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
    )
    held_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
    )
    # Groups the seats reserved by one hold request so a hold can be released or
    # confirmed as a unit. Null whenever the seat is not actively held.
    hold_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        default=None,
        index=True,
    )
    # Optimistic-locking fallback / future-proofing (bumped on state change).
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    event: Mapped[Event] = relationship(back_populates="seats")
    bookings: Mapped[list[Booking]] = relationship(back_populates="seat")

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<Seat {self.label!r} status={self.status}>"
