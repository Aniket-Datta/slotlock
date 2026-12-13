"""add seat hold_id

Revision ID: 0002_seat_hold_id
Revises: 0001_initial_schema
Create Date: 2026-12-13 15:55:18.004266

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_seat_hold_id"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("seats", sa.Column("hold_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("seats_hold_id_idx"), "seats", ["hold_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("seats_hold_id_idx"), table_name="seats")
    op.drop_column("seats", "hold_id")
