"""Background hold-expiry sweeper that releases expired holds every few seconds."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import and_, select

from app.database import get_session_factory, write_transaction
from app.locking import expire_single_booking_in_transaction
from app.metrics import HOLDS_EXPIRED_TOTAL
from app.models import Booking, BookingStatus
from app.redis_service import RedisService, get_redis_service

logger = logging.getLogger(__name__)


async def sweep_expired_holds_once(redis: RedisService | None = None) -> int:
    """Find all PENDING bookings past `held_until` and release their seats."""
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    expired_count = 0
    touched_shows: set[int] = set()

    async with factory() as session:
        async with write_transaction(session):
            expired_bookings = (
                await session.execute(
                    select(Booking)
                    .where(
                        and_(
                            Booking.status == BookingStatus.PENDING.value,
                            Booking.held_until <= now,
                        )
                    )
                    .order_by(Booking.held_until.asc())
                    .limit(200)
                )
            ).scalars().all()

            for booking in expired_bookings:
                await expire_single_booking_in_transaction(session, booking, now)
                touched_shows.add(booking.show_id)
                expired_count += 1

    if expired_count > 0:
        HOLDS_EXPIRED_TOTAL.inc(expired_count)
        cache = redis or get_redis_service()
        for show_id in touched_shows:
            await cache.invalidate_seat_map(show_id)
        logger.info("Hold sweeper released %d expired booking(s).", expired_count)

    return expired_count


async def run_sweeper_loop(interval_seconds: float, stop_event: asyncio.Event) -> None:
    """Continuously sweep expired holds until `stop_event` is set."""
    while not stop_event.is_set():
        try:
            await sweep_expired_holds_once()
        except Exception:
            logger.exception("Error during hold-expiry sweep iteration.")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue
