from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPKMixin

if TYPE_CHECKING:
    from app.models.booking import Booking
    from app.models.seat import Seat
    from app.models.user import User


class Event(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "events"

    organizer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    venue: Mapped[str | None] = mapped_column(String(200), default=None)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    organizer: Mapped[User] = relationship(back_populates="events")
    seats: Mapped[list[Seat]] = relationship(
        back_populates="event",
        cascade="all, delete-orphan",
    )
    bookings: Mapped[list[Booking]] = relationship(back_populates="event")

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<Event {self.title!r} starts_at={self.starts_at.isoformat()}>"
