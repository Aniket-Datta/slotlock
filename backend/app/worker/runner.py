from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

import stripe

from app.core.config import settings
from app.core.db import dispose_engine, get_session_factory
from app.services.expiry import ReleasedSeat, release_expired_holds
from app.services.realtime import RedisSeatPublisher, SeatEvent, SeatPublisher
from app.services.reconcile import reconcile_pending_payments

logger = logging.getLogger("slotlock.worker")

EXPIRY_INTERVAL_SECONDS = 5
EXPIRY_BATCH_SIZE = 500


def _seat_events(released: list[ReleasedSeat]) -> list[SeatEvent]:
    return [
        SeatEvent(
            type="seat.released",
            event_id=seat.event_id,
            seat_id=seat.seat_id,
            status="available",
            hold_id=seat.hold_id,
        )
        for seat in released
    ]


async def sweep_once(publisher: SeatPublisher) -> int:
    """Release expired holds in a single committed transaction, then publish.

    Returns the number of seats released. Publishing happens only after the
    transaction commits, so consumers never observe seats that were rolled back.
    """
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            released = await release_expired_holds(session, batch_size=EXPIRY_BATCH_SIZE)
    if released:
        await publisher.publish_many(_seat_events(released))
        logger.info("released %d expired seat(s) back to the pool", len(released))
    return len(released)


async def reconcile_once() -> int:
    """Reconcile recently pending payments against Stripe. No-op without a key."""
    if not settings.stripe_secret_key:
        return 0

    def retrieve(pi_id: str) -> object:
        stripe.api_key = settings.stripe_secret_key
        return stripe.PaymentIntent.retrieve(pi_id)

    summary = await reconcile_pending_payments(
        get_session_factory(),
        retrieve_intent=retrieve,
    )
    if summary.checked:
        logger.info(
            "reconciled %d payment(s): %d succeeded, %d failed, %d skipped, %d errors",
            summary.checked,
            summary.succeeded,
            summary.failed,
            summary.skipped,
            summary.errors,
        )
    return summary.checked


def _install_signal_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)


async def run() -> None:
    """Run the sweep + reconcile loop until a shutdown signal arrives."""
    stop = asyncio.Event()
    _install_signal_handlers(stop)
    publisher = RedisSeatPublisher.from_url(settings.redis_url)
    logger.info("worker started; sweeping every %ds", EXPIRY_INTERVAL_SECONDS)
    try:
        while not stop.is_set():
            try:
                await sweep_once(publisher)
            except Exception:
                logger.exception("expiry sweep failed")
            try:
                await reconcile_once()
            except Exception:
                logger.exception("payment reconciliation failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=EXPIRY_INTERVAL_SECONDS)
    finally:
        await publisher.aclose()
        await dispose_engine()
        logger.info("worker stopped")
