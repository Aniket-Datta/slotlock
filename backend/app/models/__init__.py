from __future__ import annotations

# Import every model module so that a single ``from app.models import Base``
# (used by Alembic's env.py and the app) registers all tables on
# ``Base.metadata`` for autogenerate and create_all.
from app.models.base import NAMING_CONVENTION, Base, TimestampMixin, UUIDPKMixin
from app.models.booking import Booking
from app.models.enums import BookingStatus, PaymentStatus, Role, SeatStatus
from app.models.event import Event
from app.models.payment import Payment
from app.models.seat import Seat
from app.models.user import User

__all__ = [
    "NAMING_CONVENTION",
    "Base",
    "Booking",
    "BookingStatus",
    "Event",
    "Payment",
    "PaymentStatus",
    "Role",
    "Seat",
    "SeatStatus",
    "TimestampMixin",
    "UUIDPKMixin",
    "User",
]
