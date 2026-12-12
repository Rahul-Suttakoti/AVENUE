"""Standalone background worker running the hold-expiry sweeper loop."""

from __future__ import annotations

import asyncio
import logging
import signal

from app.config import get_settings
from app.database import Base, get_engine
from app.services.catalog_sync import run_catalog_sync_loop
from app.services.sweeper import run_sweeper_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


async def main() -> None:
    settings = get_settings()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logging.info(
        "Starting standalone worker: sweeper=%.1fs, catalog_sync=%.1fs.",
        settings.sweeper_interval_seconds,
        settings.catalog_sync_interval_seconds,
    )
    try:
        await asyncio.gather(
            run_sweeper_loop(settings.sweeper_interval_seconds, stop_event),
            run_catalog_sync_loop(settings.catalog_sync_interval_seconds, stop_event),
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
