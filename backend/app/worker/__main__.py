from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger("slotlock.worker")


async def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.info("SlotLock worker started (Phase 0 stub).")
    try:
        while True:
            # Phase 7 will: release expired holds + reconcile stuck payments,
            # then publish seat events to Redis.
            await asyncio.sleep(30)
            logger.info("worker heartbeat")
    except asyncio.CancelledError:
        logger.info("worker shutting down")
        raise


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
