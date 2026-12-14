from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import stripe
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models import Payment, PaymentStatus, Seat
from app.services import booking


class PaymentError(Exception):
    pass


class CheckoutHoldInvalidError(PaymentError):
    def __init__(self) -> None:
        super().__init__("Hold is missing, expired, or not owned by the caller")


class WebhookSignatureError(PaymentError):
    def __init__(self) -> None:
        super().__init__("Webhook signature verification failed")


@dataclass(frozen=True)
class CheckoutResult:
    payment_id: uuid.UUID
    client_secret: str
    payment_intent_id: str
    amount_cents: int
    currency: str
    status: PaymentStatus


@dataclass(frozen=True)
class WebhookResult:
    status: str


_CURRENCY = "usd"


async def _seat_total(session: AsyncSession, seat_ids: list[uuid.UUID]) -> int:
    total = await session.scalar(
        select(func.coalesce(func.sum(Seat.price_cents), 0)).where(Seat.id.in_(seat_ids))
    )
    return int(total or 0)


async def create_checkout(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    hold_id: uuid.UUID,
    idempotency_key: str,
) -> CheckoutResult:
    hold = await booking.get_hold(session, user_id=user_id, hold_id=hold_id)
    if hold is None:
        raise CheckoutHoldInvalidError

    amount_cents = await _seat_total(session, hold.seat_ids)

    payment = await session.scalar(
        select(Payment).where(Payment.idempotency_key == idempotency_key)
    )
    if payment is None:
        try:
            # A concurrent request with the same key can win the unique insert.
            # The savepoint rolls back only this failed insert so the outer
            # transaction stays usable and we can reuse the winner's row.
            async with session.begin_nested():
                payment = Payment(
                    idempotency_key=idempotency_key,
                    amount_cents=amount_cents,
                    currency=_CURRENCY,
                    status=PaymentStatus.pending,
                )
                session.add(payment)
                await session.flush()
        except IntegrityError:
            payment = await session.scalar(
                select(Payment).where(Payment.idempotency_key == idempotency_key)
            )

    stripe.api_key = settings.stripe_secret_key
    intent = stripe.PaymentIntent.create(
        amount=amount_cents,
        currency=_CURRENCY,
        metadata={
            "hold_id": str(hold_id),
            "user_id": str(user_id),
            "event_id": str(hold.event_id),
            "seat_ids": ",".join(str(seat_id) for seat_id in hold.seat_ids),
        },
        idempotency_key=idempotency_key,
    )

    if payment.stripe_payment_intent_id is None:
        payment.stripe_payment_intent_id = intent["id"]
    await session.flush()

    return CheckoutResult(
        payment_id=payment.id,
        client_secret=intent["client_secret"],
        payment_intent_id=intent["id"],
        amount_cents=payment.amount_cents,
        currency=payment.currency,
        status=payment.status,
    )


async def handle_webhook_event(
    session: AsyncSession,
    *,
    payload: bytes,
    signature: str | None,
) -> WebhookResult:
    try:
        stripe.Webhook.construct_event(payload, signature, settings.stripe_webhook_secret)
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise WebhookSignatureError from exc

    event = json.loads(payload)

    event_id = event["id"]
    event_type = event["type"]

    already = await session.scalar(select(Payment).where(Payment.stripe_event_id == event_id))
    if already is not None:
        return WebhookResult(status="duplicate")

    if event_type not in ("payment_intent.succeeded", "payment_intent.payment_failed"):
        return WebhookResult(status="ignored")

    intent = event["data"]["object"]
    payment = await session.scalar(
        select(Payment).where(Payment.stripe_payment_intent_id == intent["id"])
    )
    if payment is None:
        return WebhookResult(status="unknown_payment")

    try:
        # Savepoint so a concurrent delivery of the same event (unique
        # stripe_event_id) rolls back only this write, not the transaction.
        async with session.begin_nested():
            payment.stripe_event_id = event_id
            await session.flush()
    except IntegrityError:
        return WebhookResult(status="duplicate")

    if event_type == "payment_intent.succeeded":
        if payment.status == PaymentStatus.succeeded:
            return WebhookResult(status="already_succeeded")
        metadata = intent.get("metadata") or {}
        hold_id = metadata.get("hold_id")
        user_id = metadata.get("user_id")
        if hold_id and user_id:
            try:
                confirmation = await booking.confirm_hold(
                    session,
                    user_id=uuid.UUID(user_id),
                    hold_id=uuid.UUID(hold_id),
                )
                if confirmation.bookings:
                    payment.booking_id = confirmation.bookings[0].id
            except booking.HoldNotFoundError:
                pass
        payment.status = PaymentStatus.succeeded
        return WebhookResult(status="succeeded")

    if payment.status == PaymentStatus.pending:
        payment.status = PaymentStatus.failed
        return WebhookResult(status="failed")
    return WebhookResult(status="ignored_stale")
