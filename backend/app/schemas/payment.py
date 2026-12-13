from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.models import PaymentStatus


class CheckoutCreate(BaseModel):
    hold_id: uuid.UUID


class CheckoutOut(BaseModel):
    payment_id: uuid.UUID
    client_secret: str
    payment_intent_id: str
    amount_cents: int
    currency: str
    status: PaymentStatus


class WebhookAck(BaseModel):
    received: bool
    status: str
