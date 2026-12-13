from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class ReleasedSeat:
    """A seat returned to the pool by the expiry sweep."""

    seat_id: uuid.UUID
    event_id: uuid.UUID
    hold_id: uuid.UUID | None


_SWEEP_SQL = text(
    """
    WITH expired AS (
        SELECT id, event_id, hold_id
        FROM seats
        WHERE status = 'held'
          AND held_until IS NOT NULL
          AND held_until < :now
        ORDER BY held_until
        LIMIT :batch_size
        FOR UPDATE SKIP LOCKED
    )
    UPDATE seats AS s
    SET status = 'available',
        held_by = NULL,
        held_until = NULL,
        hold_id = NULL,
        version = s.version + 1
    FROM expired
    WHERE s.id = expired.id
    RETURNING s.id, expired.event_id, expired.hold_id
    """
)


async def release_expired_holds(
    session: AsyncSession,
    *,
    batch_size: int = 500,
    now: datetime | None = None,
) -> list[ReleasedSeat]:
    """Release every hold whose ``held_until`` has passed.

    Safe to run from multiple worker replicas at once: the inner ``SELECT`` takes
    row locks with ``FOR UPDATE SKIP LOCKED``, so concurrent replicas claim
    disjoint batches and never block on one another. The outer ``UPDATE`` keeps a
    literal ``status = 'held'`` guard, so re-running the sweep releases nothing
    twice (idempotent).

    Batches are drained until a sweep returns fewer than ``batch_size`` rows, so a
    large backlog clears in a single call. ``now`` is injectable for tests;
    production omits it and uses the current UTC time.
    """
    moment = now or datetime.now(UTC)
    released: list[ReleasedSeat] = []
    while True:
        rows = (await session.execute(_SWEEP_SQL, {"now": moment, "batch_size": batch_size})).all()
        released.extend(
            ReleasedSeat(seat_id=row[0], event_id=row[1], hold_id=row[2]) for row in rows
        )
        if len(rows) < batch_size:
            break
    return released
