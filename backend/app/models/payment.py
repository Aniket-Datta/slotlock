from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPKMixin
from app.models.enums import PaymentStatus

if TYPE_CHECKING:
    from app.models.booking import Booking


class Payment(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "payments"

    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="SET NULL"),
        default=None,
        index=True,
    )
    # Client-supplied Idempotency-Key: a retried /checkout returns the first
    # result instead of creating a second PaymentIntent (Phase 6).
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True)
    # Stripe event id used as the webhook-inbox idempotency key. Nullable until
    # the first webhook lands; multiple NULLs are allowed under a unique index.
    stripe_event_id: Mapped[str | None] = mapped_column(
        String(255),
        unique=True,
        default=None,
    )
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(
        String(255),
        default=None,
        index=True,
    )
    amount_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    currency: Mapped[str] = mapped_column(String(3), default="usd", server_default="usd")
    status: Mapped[PaymentStatus] = mapped_column(
        SAEnum(
            PaymentStatus,
            native_enum=False,
            create_constraint=True,
            length=16,
            validate_strings=True,
        ),
        default=PaymentStatus.pending,
        server_default=PaymentStatus.pending.value,
        nullable=False,
    )

    booking: Mapped[Booking | None] = relationship(back_populates="payment")

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<Payment {self.idempotency_key} status={self.status}>"
