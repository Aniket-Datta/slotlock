from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Index, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPKMixin
from app.models.enums import BookingStatus

if TYPE_CHECKING:
    from app.models.event import Event
    from app.models.payment import Payment
    from app.models.seat import Seat
    from app.models.user import User


class Booking(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "bookings"
    __table_args__ = (
        # Safety net: a seat can be CONFIRMED-booked at most once per event,
        # enforced by the database itself — not by application logic alone.
        # Partial index so cancelled/pending rows don't collide (Phase 5).
        Index(
            "bookings_event_seat_confirmed_key",
            "event_id",
            "seat_id",
            unique=True,
            postgresql_where=text("status = 'confirmed'"),
        ),
        Index("bookings_user_id_idx", "user_id"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"),
        index=True,
    )
    seat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("seats.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[BookingStatus] = mapped_column(
        SAEnum(
            BookingStatus,
            native_enum=False,
            create_constraint=True,
            length=16,
            validate_strings=True,
        ),
        default=BookingStatus.pending,
        server_default=BookingStatus.pending.value,
        nullable=False,
    )

    event: Mapped[Event] = relationship(back_populates="bookings")
    seat: Mapped[Seat] = relationship(back_populates="bookings")
    user: Mapped[User] = relationship(back_populates="bookings")
    payment: Mapped[Payment | None] = relationship(
        back_populates="booking",
        uselist=False,
    )

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<Booking seat={self.seat_id} status={self.status}>"
