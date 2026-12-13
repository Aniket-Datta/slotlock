from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Payment, PaymentStatus
from app.services import booking

logger = logging.getLogger("slotlock.worker.reconcile")

RetrieveIntent = Callable[[str], Mapping[str, Any]]

_SUCCEEDED_STATUS = "succeeded"
_FAILED_STATUSES = frozenset({"canceled", "requires_payment_method"})


@dataclass
class ReconcileSummary:
    """Counts describing a single reconciliation pass."""

    checked: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    errors: int = 0


def _field(intent: Mapping[str, Any], key: str) -> Any:
    if isinstance(intent, Mapping):
        return intent.get(key)
    try:
        return intent[key]
    except (KeyError, TypeError):
        return None


def _metadata(intent: Mapping[str, Any]) -> dict[str, Any]:
    metadata = _field(intent, "metadata")
    if not metadata:
        return {}
    try:
        return dict(metadata)
    except (TypeError, ValueError):
        return {}


def _intent_status(intent: Mapping[str, Any]) -> str:
    status = _field(intent, "status")
    return str(status) if status is not None else ""


async def reconcile_pending_payments(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    retrieve_intent: RetrieveIntent,
    limit: int = 50,
    older_than_seconds: int = 120,
) -> ReconcileSummary:
    """Reconcile pending payments against Stripe's authoritative state.

    Only payments older than ``older_than_seconds`` are considered, so freshly
    created payments are left to the webhook path. Each payment is reconciled in
    its own transaction with a ``SKIP LOCKED`` row lock, so multiple worker
    replicas can run concurrently without double-processing. A failure on one
    payment is logged and counted but never aborts the pass.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=older_than_seconds)
    async with session_factory() as session:
        candidate_ids = list(
            (
                await session.execute(
                    select(Payment.id)
                    .where(
                        Payment.status == PaymentStatus.pending,
                        Payment.stripe_payment_intent_id.is_not(None),
                        Payment.created_at <= cutoff,
                    )
                    .order_by(Payment.created_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

    summary = ReconcileSummary()
    for payment_id in candidate_ids:
        summary.checked += 1
        try:
            outcome = await _reconcile_one(session_factory, payment_id, retrieve_intent)
        except Exception:
            summary.errors += 1
            logger.exception("reconciliation failed for payment %s", payment_id)
            continue
        if outcome == _SUCCEEDED_STATUS:
            summary.succeeded += 1
        elif outcome == "failed":
            summary.failed += 1
        else:
            summary.skipped += 1
    return summary


async def _reconcile_one(
    session_factory: async_sessionmaker[AsyncSession],
    payment_id: uuid.UUID,
    retrieve_intent: RetrieveIntent,
) -> str:
    async with session_factory() as session:
        async with session.begin():
            payment = await session.scalar(
                select(Payment).where(Payment.id == payment_id).with_for_update(skip_locked=True)
            )
            if payment is None or payment.status != PaymentStatus.pending:
                return "skipped"
            pi_id = payment.stripe_payment_intent_id
            if not pi_id:
                return "skipped"
            intent = await asyncio.to_thread(retrieve_intent, pi_id)
            status = _intent_status(intent)
            if status == _SUCCEEDED_STATUS:
                await _apply_success(session, payment, intent)
                return _SUCCEEDED_STATUS
            if status in _FAILED_STATUSES:
                payment.status = PaymentStatus.failed
                return "failed"
            return "skipped"


async def _apply_success(
    session: AsyncSession,
    payment: Payment,
    intent: Mapping[str, Any],
) -> None:
    metadata = _metadata(intent)
    hold_id = metadata.get("hold_id")
    user_id = metadata.get("user_id")
    if hold_id and user_id:
        try:
            confirmation = await booking.confirm_hold(
                session,
                user_id=uuid.UUID(str(user_id)),
                hold_id=uuid.UUID(str(hold_id)),
            )
            if confirmation.bookings:
                payment.booking_id = confirmation.bookings[0].id
        except booking.HoldError:
            logger.warning(
                "payment %s succeeded at Stripe but hold %s could not be confirmed "
                "(seats may have expired); needs manual review",
                payment.id,
                hold_id,
            )
    payment.status = PaymentStatus.succeeded
