from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Enum as SAEnum
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPKMixin
from app.models.enums import Role

if TYPE_CHECKING:
    from app.models.booking import Booking
    from app.models.event import Event


class User(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(
        SAEnum(Role, native_enum=False, create_constraint=True, length=16, validate_strings=True),
        default=Role.user,
        server_default=Role.user.value,
        nullable=False,
    )

    events: Mapped[list[Event]] = relationship(
        back_populates="organizer",
        cascade="all, delete-orphan",
    )
    bookings: Mapped[list[Booking]] = relationship(back_populates="user")

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"<User {self.email} ({self.role})>"
