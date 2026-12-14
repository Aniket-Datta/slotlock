import asyncio
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import stripe
from sqlalchemy import func, select

from app.core.config import settings
from app.core.db import get_session_factory
from app.models import Booking, BookingStatus, Payment, Role, User

FUTURE = (datetime.now(UTC) + timedelta(days=30)).isoformat()
TEST_WHSEC = "whsec_test_secret"


async def _register(client, email, password="supersecret1"):
    return await client.post("/auth/register", json={"email": email, "password": password})


async def _login_token(client, email, password="supersecret1"):
    resp = await client.post("/auth/login", json={"email": email, "password": password})
    return resp.json()["access_token"]


async def _as_role(client, role):
    email = f"user-{uuid.uuid4().hex}@example.com"
    resp = await _register(client, email)
    assert resp.status_code == 201
    factory = get_session_factory()
    async with factory() as session, session.begin():
        from sqlalchemy import update

        await session.execute(update(User).where(User.email == email).values(role=role))
    token = await _login_token(client, email)
    return {"Authorization": f"Bearer {token}"}


async def _buyer(client):
    email = f"buyer-{uuid.uuid4().hex}@example.com"
    resp = await _register(client, email)
    assert resp.status_code == 201
    token = await _login_token(client, email)
    factory = get_session_factory()
    async with factory() as session:
        user_id = await session.scalar(select(User.id).where(User.email == email))
    return {"Authorization": f"Bearer {token}"}, str(user_id)


async def _create_event(client, headers, title):
    resp = await client.post(
        "/events",
        json={"title": title, "starts_at": FUTURE, "venue": "Test Hall"},
        headers=headers,
    )
    assert resp.status_code == 201
    return resp.json()["id"]


async def _add_seats(client, headers, event_id, labels):
    resp = await client.post(
        f"/events/{event_id}/layout",
        json={"seats": [{"label": label, "price_cents": 2500} for label in labels]},
        headers=headers,
    )
    assert resp.status_code == 201
    return {seat["label"]: seat["id"] for seat in resp.json()["seats"]}


async def _seat_status(client, event_id, label):
    resp = await client.get(f"/events/{event_id}/seats")
    return {seat["label"]: seat["status"] for seat in resp.json()["seats"]}[label]


async def _hold(client, headers, event_id, *seat_ids):
    resp = await client.post(
        "/holds",
        json={"event_id": event_id, "seat_ids": list(seat_ids)},
        headers=headers,
    )
    assert resp.status_code == 201
    return resp.json()["hold_id"]


async def _confirmed_count(event_id, seat_ids):
    factory = get_session_factory()
    async with factory() as session:
        return await session.scalar(
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.event_id == uuid.UUID(event_id),
                Booking.seat_id.in_([uuid.UUID(seat_id) for seat_id in seat_ids]),
                Booking.status == BookingStatus.confirmed,
            )
        )


async def _get_payment(payment_id):
    factory = get_session_factory()
    async with factory() as session:
        return await session.get(Payment, uuid.UUID(payment_id))


async def _setup_hold(client, seat_count=2):
    organizer = await _as_role(client, Role.organizer)
    event_id = await _create_event(client, organizer, "Concert")
    labels = [f"A{index}" for index in range(1, seat_count + 1)]
    seats = await _add_seats(client, organizer, event_id, labels)
    seat_ids = [seats[label] for label in labels]
    buyer_headers, user_id = await _buyer(client)
    hold_id = await _hold(client, buyer_headers, event_id, *seat_ids)
    return {
        "event_id": event_id,
        "seat_ids": seat_ids,
        "buyer": buyer_headers,
        "user_id": user_id,
        "hold_id": hold_id,
    }


def _sign(payload, secret):
    timestamp = int(time.time())
    signed = f"{timestamp}.".encode() + payload
    signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={signature}"


def _event(pi_id, event_type="payment_intent.succeeded", metadata=None, event_id=None):
    body = {
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "type": event_type,
        "data": {"object": {"id": pi_id, "metadata": metadata or {}}},
    }
    return json.dumps(body).encode()


async def _checkout(client, headers, hold_id, key):
    return await client.post(
        "/checkout",
        json={"hold_id": hold_id},
        headers={**headers, "Idempotency-Key": key},
    )


async def _post_webhook(client, payload, signature=None):
    return await client.post(
        "/webhooks/stripe",
        content=payload,
        headers={"Stripe-Signature": signature or _sign(payload, TEST_WHSEC)},
    )


@pytest.fixture
def stripe_stub(monkeypatch):
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_dummy")
    monkeypatch.setattr(settings, "stripe_webhook_secret", TEST_WHSEC)
    state = {"by_key": {}, "create_count": 0, "seq": 0}

    def fake_create(**kwargs):
        key = kwargs["idempotency_key"]
        if key in state["by_key"]:
            return state["by_key"][key]
        state["seq"] += 1
        state["create_count"] += 1
        pid = f"pi_test_{uuid.uuid4().hex}"
        intent = {
            "id": pid,
            "client_secret": f"{pid}_secret",
        }
        state["by_key"][key] = intent
        return intent

    monkeypatch.setattr(stripe.PaymentIntent, "create", fake_create)
    return state


async def test_checkout_requires_auth(async_client: httpx.AsyncClient):
    resp = await async_client.post(
        "/checkout",
        json={"hold_id": str(uuid.uuid4())},
        headers={"Idempotency-Key": "k1"},
    )
    assert resp.status_code == 401


async def test_checkout_requires_idempotency_key(async_client: httpx.AsyncClient):
    buyer_headers, _ = await _buyer(async_client)
    resp = await async_client.post(
        "/checkout",
        json={"hold_id": str(uuid.uuid4())},
        headers=buyer_headers,
    )
    assert resp.status_code == 400


async def test_checkout_server_side_amount(async_client: httpx.AsyncClient, stripe_stub):
    ctx = await _setup_hold(async_client, seat_count=2)
    resp = await _checkout(async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}")
    assert resp.status_code == 201
    body = resp.json()
    assert body["amount_cents"] == 5000
    assert body["currency"] == "usd"
    assert body["client_secret"]
    assert body["payment_intent_id"].startswith("pi_test_")
    assert body["status"] == "pending"
    payment = await _get_payment(body["payment_id"])
    assert payment is not None
    assert payment.amount_cents == 5000
    assert payment.status.value == "pending"


async def test_checkout_retry_same_key_no_double_charge(
    async_client: httpx.AsyncClient, stripe_stub
):
    ctx = await _setup_hold(async_client, seat_count=2)
    key = f"key-{uuid.uuid4().hex}"
    first = await _checkout(async_client, ctx["buyer"], ctx["hold_id"], key)
    second = await _checkout(async_client, ctx["buyer"], ctx["hold_id"], key)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["payment_intent_id"] == second.json()["payment_intent_id"]
    assert stripe_stub["create_count"] == 1
    factory = get_session_factory()
    async with factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Payment).where(Payment.idempotency_key == key)
        )
    assert count == 1


async def test_checkout_invalid_hold(async_client: httpx.AsyncClient, stripe_stub):
    buyer_headers, _ = await _buyer(async_client)
    resp = await _checkout(
        async_client, buyer_headers, str(uuid.uuid4()), f"key-{uuid.uuid4().hex}"
    )
    assert resp.status_code == 404


async def test_webhook_invalid_signature_no_state_change(
    async_client: httpx.AsyncClient, stripe_stub
):
    payload = _event("pi_test_999")
    resp = await async_client.post(
        "/webhooks/stripe",
        content=payload,
        headers={"Stripe-Signature": "t=1,v1=deadbeef"},
    )
    assert resp.status_code == 400
    factory = get_session_factory()
    async with factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(Payment)
            .where(Payment.stripe_payment_intent_id == "pi_test_999")
        )
    assert count == 0


async def test_webhook_payment_succeeded_confirms_booking(
    async_client: httpx.AsyncClient, stripe_stub
):
    ctx = await _setup_hold(async_client, seat_count=2)
    checkout = await _checkout(
        async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}"
    )
    pi_id = checkout.json()["payment_intent_id"]
    metadata = {
        "hold_id": ctx["hold_id"],
        "user_id": ctx["user_id"],
        "event_id": ctx["event_id"],
        "seat_ids": ",".join(ctx["seat_ids"]),
    }
    payload = _event(pi_id, metadata=metadata)
    resp = await _post_webhook(async_client, payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "succeeded"
    assert await _confirmed_count(ctx["event_id"], ctx["seat_ids"]) == 2
    payment = await _get_payment(checkout.json()["payment_id"])
    assert payment.status.value == "succeeded"
    assert payment.booking_id is not None


async def test_webhook_duplicate_event_ignored(async_client: httpx.AsyncClient, stripe_stub):
    ctx = await _setup_hold(async_client, seat_count=2)
    checkout = await _checkout(
        async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}"
    )
    pi_id = checkout.json()["payment_intent_id"]
    metadata = {
        "hold_id": ctx["hold_id"],
        "user_id": ctx["user_id"],
        "event_id": ctx["event_id"],
        "seat_ids": ",".join(ctx["seat_ids"]),
    }
    payload = _event(pi_id, metadata=metadata, event_id=f"evt_{uuid.uuid4().hex}")
    first = await _post_webhook(async_client, payload)
    second = await _post_webhook(async_client, payload)
    assert first.status_code == 200
    assert first.json()["status"] == "succeeded"
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert await _confirmed_count(ctx["event_id"], ctx["seat_ids"]) == 2


async def test_webhook_failed_after_success_ignored(async_client: httpx.AsyncClient, stripe_stub):
    ctx = await _setup_hold(async_client, seat_count=2)
    checkout = await _checkout(
        async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}"
    )
    pi_id = checkout.json()["payment_intent_id"]
    metadata = {
        "hold_id": ctx["hold_id"],
        "user_id": ctx["user_id"],
        "event_id": ctx["event_id"],
        "seat_ids": ",".join(ctx["seat_ids"]),
    }
    ok = await _post_webhook(
        async_client, _event(pi_id, metadata=metadata, event_id=f"evt_{uuid.uuid4().hex}")
    )
    assert ok.json()["status"] == "succeeded"
    failed = await _post_webhook(
        async_client,
        _event(
            pi_id, event_type="payment_intent.payment_failed", event_id=f"evt_{uuid.uuid4().hex}"
        ),
    )
    assert failed.status_code == 200
    assert failed.json()["status"] == "ignored_stale"
    payment = await _get_payment(checkout.json()["payment_id"])
    assert payment.status.value == "succeeded"


async def test_webhook_payment_failed_marks_failed(async_client: httpx.AsyncClient, stripe_stub):
    ctx = await _setup_hold(async_client, seat_count=1)
    checkout = await _checkout(
        async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}"
    )
    pi_id = checkout.json()["payment_intent_id"]
    resp = await _post_webhook(
        async_client,
        _event(
            pi_id, event_type="payment_intent.payment_failed", event_id=f"evt_{uuid.uuid4().hex}"
        ),
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"
    payment = await _get_payment(checkout.json()["payment_id"])
    assert payment.status.value == "failed"


async def test_concurrent_checkout_same_key_single_payment(
    async_client: httpx.AsyncClient, stripe_stub
):
    ctx = await _setup_hold(async_client, seat_count=2)
    key = f"key-{uuid.uuid4().hex}"
    responses = await asyncio.gather(
        *[_checkout(async_client, ctx["buyer"], ctx["hold_id"], key) for _ in range(5)]
    )
    assert [resp.status_code for resp in responses] == [201] * 5, [resp.text for resp in responses]
    assert len({resp.json()["payment_intent_id"] for resp in responses}) == 1
    assert len({resp.json()["payment_id"] for resp in responses}) == 1
    factory = get_session_factory()
    async with factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Payment).where(Payment.idempotency_key == key)
        )
    assert count == 1


async def test_concurrent_duplicate_webhook_single_booking(
    async_client: httpx.AsyncClient, stripe_stub
):
    ctx = await _setup_hold(async_client, seat_count=2)
    checkout = await _checkout(
        async_client, ctx["buyer"], ctx["hold_id"], f"key-{uuid.uuid4().hex}"
    )
    pi_id = checkout.json()["payment_intent_id"]
    metadata = {
        "hold_id": ctx["hold_id"],
        "user_id": ctx["user_id"],
        "event_id": ctx["event_id"],
        "seat_ids": ",".join(ctx["seat_ids"]),
    }
    payload = _event(pi_id, metadata=metadata, event_id=f"evt_{uuid.uuid4().hex}")
    responses = await asyncio.gather(*[_post_webhook(async_client, payload) for _ in range(5)])
    assert [resp.status_code for resp in responses] == [200] * 5, [resp.text for resp in responses]
    assert all(
        resp.json()["status"] in {"succeeded", "duplicate", "already_succeeded"}
        for resp in responses
    )
    assert any(resp.json()["status"] == "succeeded" for resp in responses)
    assert await _confirmed_count(ctx["event_id"], ctx["seat_ids"]) == 2
    payment = await _get_payment(checkout.json()["payment_id"])
    assert payment.status.value == "succeeded"
    assert payment.stripe_event_id is not None
