from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.api.deps import CurrentUser, SessionDep
from app.schemas.payment import CheckoutCreate, CheckoutOut, WebhookAck
from app.services import payment

router = APIRouter(tags=["payments"])


def _to_http(exc: payment.PaymentError) -> HTTPException:
    if isinstance(exc, payment.CheckoutHoldInvalidError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, payment.WebhookSignatureError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/checkout", response_model=CheckoutOut, status_code=status.HTTP_201_CREATED)
async def checkout(
    body: CheckoutCreate,
    current_user: CurrentUser,
    session: SessionDep,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> CheckoutOut:
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    try:
        result = await payment.create_checkout(
            session,
            user_id=current_user.id,
            hold_id=body.hold_id,
            idempotency_key=idempotency_key,
        )
    except payment.PaymentError as exc:
        raise _to_http(exc) from None
    return CheckoutOut(
        payment_id=result.payment_id,
        client_secret=result.client_secret,
        payment_intent_id=result.payment_intent_id,
        amount_cents=result.amount_cents,
        currency=result.currency,
        status=result.status,
    )


@router.post("/webhooks/stripe", response_model=WebhookAck)
async def stripe_webhook(request: Request, session: SessionDep) -> WebhookAck:
    payload = await request.body()
    signature = request.headers.get("Stripe-Signature")
    try:
        result = await payment.handle_webhook_event(session, payload=payload, signature=signature)
    except payment.PaymentError as exc:
        raise _to_http(exc) from None
    return WebhookAck(received=True, status=result.status)
