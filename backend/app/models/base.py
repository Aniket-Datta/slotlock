from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, MetaData, Uuid, func
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Consistent constraint/index naming so Alembic autogenerate stays readable
# and migrations never emit anonymous, non-reproducible names.
NAMING_CONVENTION = {
    "ix": "%(column_0_label)s_idx",
    "uq": "%(table_name)s_%(column_0_name)s_key",
    "ck": "%(table_name)s_%(constraint_name)s_check",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}


class Base(AsyncAttrs, DeclarativeBase):
    """Declarative base.

    ``AsyncAttrs`` lets relationship attributes be awaited explicitly
    (``await obj.awaitable_attrs.children``) so lazy loading never triggers a
    surprise ``MissingGreenlet`` under the async engine.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDPKMixin:
    """Primary key as a client-generated UUID (portable, no DB extension)."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    """``created_at`` stamped by the database in UTC."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


__all__ = ["Base", "NAMING_CONVENTION", "TimestampMixin", "UUIDPKMixin"]
