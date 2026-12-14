from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app.core.db import get_session_factory
from app.models import (
    Booking,
    BookingStatus,
    Event,
    Payment,
    PaymentStatus,
    Role,
    Seat,
    SeatStatus,
    User,
)
from app.services.expiry import release_expired_holds
from app.services.realtime import RedisSeatPublisher, SeatEvent, channel_for_event
from app.services.reconcile import reconcile_pending_payments
from app.worker.runner import sweep_once


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _past() -> datetime:
    return _utcnow() - timedelta(minutes=5)


def _future() -> datetime:
    return _utcnow() + timedelta(minutes=5)


async def _new_user(session, role: Role) -> User:
    user = User(
        email=f"{role.value}-{uuid.uuid4().hex}@example.com",
        password_hash="x",
        role=role,
    )
    session.add(user)
    await session.flush()
    return user


async def _new_event(session, organizer: User) -> Event:
    event = Event(organizer_id=organizer.id, title="Gig", starts_at=_future())
    session.add(event)
    await session.flush()
    return event


async def _held_seat(session, event: Event, *, until, hold_id, held_by) -> Seat:
    seat = Seat(
        event_id=event.id,
        label=f"A-{uuid.uuid4().hex[:8]}",
        price_cents=2500,
        status=SeatStatus.held,
        held_by=held_by,
        held_until=until,
        hold_id=hold_id,
    )
    session.add(seat)
    await session.flush()
    return seat


# --- expiry sweep -------------------------------------------------------------


async def test_release_expired_holds_releases_overdue(session):
    organizer = await _new_user(session, Role.organizer)
    event = await _new_event(session, organizer)
    buyer = await _new_user(session, Role.user)
    hold_id = uuid.uuid4()
    seat = await _held_seat(session, event, until=_past(), hold_id=hold_id, held_by=buyer.id)

    released = await release_expired_holds(session, now=_utcnow())

    our_release = next(item for item in released if item.seat_id == seat.id)
    assert our_release.event_id == event.id
    assert our_release.hold_id == hold_id
    await session.refresh(seat)
    assert seat.status == SeatStatus.available
    assert seat.held_by is None
    assert seat.held_until is None
    assert seat.hold_id is None


async def test_release_expired_holds_keeps_active(session):
    organizer = await _new_user(session, Role.organizer)
    event = await _new_event(session, organizer)
    buyer = await _new_user(session, Role.user)
    seat = await _held_seat(session, event, until=_future(), hold_id=uuid.uuid4(), held_by=buyer.id)

    released = await release_expired_holds(session, now=_utcnow())

    assert seat.id not in {item.seat_id for item in released}
    await session.refresh(seat)
    assert seat.status == SeatStatus.held
    assert seat.held_until is not None


async def test_release_expired_holds_is_idempotent(session):
    organizer = await _new_user(session, Role.organizer)
    event = await _new_event(session, organizer)
    buyer = await _new_user(session, Role.user)
    seat = await _held_seat(session, event, until=_past(), hold_id=uuid.uuid4(), held_by=buyer.id)

    first = await release_expired_holds(session, now=_utcnow())
    second = await release_expired_holds(session, now=_utcnow())

    assert seat.id in {item.seat_id for item in first}
    assert seat.id not in {item.seat_id for item in second}


async def test_release_expired_holds_ignores_non_held(session):
    organizer = await _new_user(session, Role.organizer)
    event = await _new_event(session, organizer)
    seat = Seat(
        event_id=event.id,
        label=f"B-{uuid.uuid4().hex[:8]}",
        price_cents=0,
        status=SeatStatus.booked,
        held_until=_past(),
    )
    session.add(seat)
    await session.flush()

    released = await release_expired_holds(session, now=_utcnow())

    assert seat.id not in {item.seat_id for item in released}
    await session.refresh(seat)
    assert seat.status == SeatStatus.booked


async def test_release_expired_holds_drains_batches(session):
    organizer = await _new_user(session, Role.organizer)
    event = await _new_event(session, organizer)
    buyer = await _new_user(session, Role.user)
    seats = [
        await _held_seat(session, event, until=_past(), hold_id=uuid.uuid4(), held_by=buyer.id)
        for _ in range(5)
    ]

    released = await release_expired_holds(session, batch_size=2, now=_utcnow())

    released_ids = {item.seat_id for item in released}
    assert {seat.id for seat in seats} <= released_ids


# --- realtime publisher -------------------------------------------------------


def test_seat_event_to_json_includes_hold_id():
    event_id = uuid.uuid4()
    seat_id = uuid.uuid4()
    hold_id = uuid.uuid4()

    payload = json.loads(
        SeatEvent("seat.released", event_id, seat_id, "available", hold_id).to_json()
    )

    assert payload == {
        "type": "seat.released",
        "event_id": str(event_id),
        "seat_id": str(seat_id),
        "status": "available",
        "hold_id": str(hold_id),
    }


def test_seat_event_to_json_null_hold_id():
    payload = json.loads(
        SeatEvent("seat.released", uuid.uuid4(), uuid.uuid4(), "available").to_json()
    )

    assert payload["hold_id"] is None


class _FakeRedis:
    def __init__(self) -> None:
        self.published: list[tuple[str, str]] = []
        self.closed = False

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1

    async def aclose(self) -> None:
        self.closed = True


async def test_publisher_publishes_one_message_per_event():
    client = _FakeRedis()
    publisher = RedisSeatPublisher(client)  # type: ignore[arg-type]
    events = [
        SeatEvent("seat.released", uuid.uuid4(), uuid.uuid4(), "available"),
        SeatEvent("seat.released", uuid.uuid4(), uuid.uuid4(), "available"),
    ]

    await publisher.publish_many(events)
    await publisher.aclose()

    assert [channel for channel, _ in client.published] == [
        channel_for_event(event.event_id) for event in events
    ]
    assert client.closed is True


# --- worker sweep integration -------------------------------------------------


async def test_sweep_once_releases_and_publishes(async_client):
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            organizer = await _new_user(session, Role.organizer)
            event = await _new_event(session, organizer)
            buyer = await _new_user(session, Role.user)
            seats = [
                await _held_seat(
                    session, event, until=_past(), hold_id=uuid.uuid4(), held_by=buyer.id
                )
                for _ in range(2)
            ]

    client = _FakeRedis()
    publisher = RedisSeatPublisher(client)  # type: ignore[arg-type]

    released_count = await sweep_once(publisher)

    assert released_count >= 2
    assert released_count == len(client.published)
    published_seat_ids = {json.loads(message)["seat_id"] for _, message in client.published}
    assert {str(seat.id) for seat in seats} <= published_seat_ids
    seat_ids = [seat.id for seat in seats]
    async with factory() as session:
        statuses = (
            (await session.execute(select(Seat.status).where(Seat.id.in_(seat_ids))))
            .scalars()
            .all()
        )
    assert statuses == [SeatStatus.available, SeatStatus.available]


# --- payment reconciliation ---------------------------------------------------


async def _seed_pending_payment() -> dict[str, object]:
    factory = get_session_factory()
    pi_id = f"pi_{uuid.uuid4().hex}"
    async with factory() as session:
        async with session.begin():
            organizer = User(
                email=f"org-{uuid.uuid4().hex}@example.com",
                password_hash="x",
                role=Role.organizer,
            )
            buyer = User(
                email=f"buyer-{uuid.uuid4().hex}@example.com",
                password_hash="x",
                role=Role.user,
            )
            session.add_all([organizer, buyer])
            await session.flush()
            event = Event(organizer_id=organizer.id, title="Gig", starts_at=_future())
            session.add(event)
            await session.flush()
            hold_id = uuid.uuid4()
            seat = Seat(
                event_id=event.id,
                label=f"A-{uuid.uuid4().hex[:8]}",
                price_cents=2500,
                status=SeatStatus.held,
                held_by=buyer.id,
                held_until=_future(),
                hold_id=hold_id,
            )
            payment = Payment(
                idempotency_key=f"key-{uuid.uuid4().hex}",
                stripe_payment_intent_id=pi_id,
                amount_cents=2500,
                currency="usd",
                status=PaymentStatus.pending,
            )
            session.add_all([seat, payment])
            await session.flush()
            ids: dict[str, object] = {
                "payment_id": payment.id,
                "seat_id": seat.id,
                "hold_id": hold_id,
                "user_id": buyer.id,
                "pi_id": pi_id,
            }
    return ids


async def test_reconcile_succeeded_confirms_booking(async_client):
    ids = await _seed_pending_payment()
    our_pi = str(ids["pi_id"])

    def retrieve(pi_id: str):
        if pi_id == our_pi:
            return {
                "status": "succeeded",
                "metadata": {
                    "hold_id": str(ids["hold_id"]),
                    "user_id": str(ids["user_id"]),
                },
            }
        return {"status": "processing"}

    summary = await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )

    assert summary.succeeded == 1
    factory = get_session_factory()
    async with factory() as session:
        payment = await session.get(Payment, ids["payment_id"])
        seat = await session.get(Seat, ids["seat_id"])
        confirmed = await session.scalar(
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.seat_id == ids["seat_id"],
                Booking.status == BookingStatus.confirmed,
            )
        )
    assert payment.status == PaymentStatus.succeeded
    assert payment.booking_id is not None
    assert seat.status == SeatStatus.booked
    assert confirmed == 1


async def test_reconcile_canceled_marks_failed(async_client):
    ids = await _seed_pending_payment()
    our_pi = str(ids["pi_id"])

    def retrieve(pi_id: str):
        return (
            {"status": "canceled", "metadata": {}} if pi_id == our_pi else {"status": "processing"}
        )

    summary = await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )

    assert summary.failed == 1
    factory = get_session_factory()
    async with factory() as session:
        payment = await session.get(Payment, ids["payment_id"])
    assert payment.status == PaymentStatus.failed


async def test_reconcile_abandoned_marks_failed(async_client):
    ids = await _seed_pending_payment()
    our_pi = str(ids["pi_id"])

    def retrieve(pi_id: str):
        if pi_id == our_pi:
            return {"status": "requires_payment_method", "metadata": {}}
        return {"status": "processing"}

    summary = await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )

    assert summary.failed == 1
    factory = get_session_factory()
    async with factory() as session:
        payment = await session.get(Payment, ids["payment_id"])
    assert payment.status == PaymentStatus.failed


async def test_reconcile_processing_leaves_pending(async_client):
    ids = await _seed_pending_payment()

    def retrieve(pi_id: str):
        return {"status": "processing"}

    await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )

    factory = get_session_factory()
    async with factory() as session:
        payment = await session.get(Payment, ids["payment_id"])
    assert payment.status == PaymentStatus.pending


async def test_reconcile_skips_recent_payment(async_client):
    ids = await _seed_pending_payment()
    our_pi = str(ids["pi_id"])
    calls: list[str] = []

    def retrieve(pi_id: str):
        calls.append(pi_id)
        return {"status": "succeeded", "metadata": {}}

    await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=3600
    )

    assert our_pi not in calls
    factory = get_session_factory()
    async with factory() as session:
        payment = await session.get(Payment, ids["payment_id"])
    assert payment.status == PaymentStatus.pending


async def test_reconcile_is_idempotent(async_client):
    ids = await _seed_pending_payment()
    our_pi = str(ids["pi_id"])

    def retrieve(pi_id: str):
        if pi_id == our_pi:
            return {
                "status": "succeeded",
                "metadata": {
                    "hold_id": str(ids["hold_id"]),
                    "user_id": str(ids["user_id"]),
                },
            }
        return {"status": "processing"}

    first = await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )
    second = await reconcile_pending_payments(
        get_session_factory(), retrieve_intent=retrieve, older_than_seconds=0
    )

    assert first.succeeded == 1
    assert second.succeeded == 0
