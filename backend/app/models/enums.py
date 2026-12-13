from __future__ import annotations

import enum


class Role(enum.StrEnum):
    """Account roles used for RBAC (Phase 2)."""

    user = "user"
    organizer = "organizer"
    admin = "admin"


class SeatStatus(enum.StrEnum):
    """Authoritative seat lifecycle state in PostgreSQL.

    Values are lowercase on purpose: the concurrency-critical raw SQL in later
    phases (atomic hold ``UPDATE``, confirm ``SELECT ... FOR UPDATE``) compares
    against these exact string literals.
    """

    available = "available"
    held = "held"
    booked = "booked"


class BookingStatus(enum.StrEnum):
    """Booking lifecycle. ``confirmed`` is guarded by a partial unique index."""

    pending = "pending"
    confirmed = "confirmed"
    cancelled = "cancelled"


class PaymentStatus(enum.StrEnum):
    """Payment lifecycle mirrored from Stripe PaymentIntent outcomes."""

    pending = "pending"
    succeeded = "succeeded"
    failed = "failed"
    refunded = "refunded"


__all__ = ["BookingStatus", "PaymentStatus", "Role", "SeatStatus"]
