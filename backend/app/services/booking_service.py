"""Booking service: seat map reads (Redis cached), holds, and releases (INR paise)."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import write_transaction
from app.locking import (
    SeatBookingError,
    SeatConflictError,
    SeatNotFoundError,
    claim_seats_in_transaction,
    expire_single_booking_in_transaction,
    resolve_lock_strategy,
)
from app.metrics import (
    HOLD_ATTEMPTS_TOTAL,
    HOLD_LATENCY_SECONDS,
    SEAT_MAP_CACHE_TOTAL,
)
from app.models import (
    AuditLog,
    Booking,
    BookingSeat,
    BookingSeatState,
    BookingStatus,
    PaymentStatus,
    Seat,
    SeatStatus,
    Show,
)
from app.redis_service import RedisService, get_redis_service
from app.schemas import (
    BookingOut,
    BookingSeatOut,
    CancellationPreviewOut,
    SeatMapResponse,
    SeatOut,
    ShowSummaryOut,
)
from app.services.cancellation_service import build_preview_out, evaluate_cancellation
from app.services.cinema_sync import ensure_seats, unopened_stats


def _normalize_seat_status(
    seat: Seat, now: datetime
) -> tuple[str, str | None, datetime | None, str | None]:
    """Treat any hold past `held_until` as AVAILABLE immediately on read."""
    if seat.status == SeatStatus.HELD.value and seat.held_until is not None:
        held_until = seat.held_until
        if held_until.tzinfo is None:
            held_until = held_until.replace(tzinfo=timezone.utc)
        if held_until <= now:
            return SeatStatus.AVAILABLE.value, None, None, None
        return SeatStatus.HELD.value, seat.held_by, held_until, seat.booking_id
    return seat.status, seat.held_by, seat.held_until, seat.booking_id


def _build_show_summary(show: Show, seats: list[Seat], now: datetime) -> ShowSummaryOut:
    available = 0
    held = 0
    booked = 0
    min_price = min((s.price_paise for s in seats), default=0)
    for seat in seats:
        eff_status, _, _, _ = _normalize_seat_status(seat, now)
        if eff_status == SeatStatus.AVAILABLE.value:
            available += 1
        elif eff_status == SeatStatus.HELD.value:
            held += 1
        else:
            booked += 1

    return ShowSummaryOut(
        id=show.id,
        slug=show.slug,
        domain=show.domain,  # type: ignore[arg-type]
        title=show.title,
        category=show.category,
        city=show.city,
        venue=show.venue,
        format_tag=show.format_tag,
        starts_at=show.starts_at,
        description=show.description,
        waiting_room_enabled=show.waiting_room_enabled,
        waiting_room_capacity=show.waiting_room_capacity,
        external_source=show.external_source,
        min_price_paise=min_price,
        available_count=available,
        held_count=held,
        booked_count=booked,
        total_count=len(seats),
    )


async def list_shows(
    session: AsyncSession,
    *,
    domain: str | None = None,
    city: str | None = None,
    include_past: bool = False,
    ids: list[int] | None = None,
) -> list[ShowSummaryOut]:
    """List shows still open for booking, using a single SQL aggregation query over seats.

    `ids` returns exactly those shows instead, started or withdrawn ones included, so tickets
    and admin screens can always name them.
    """

    now = datetime.now(timezone.utc)
    if ids is not None:
        conditions = [Show.id.in_(ids)]
    else:
        conditions = [or_(Show.external_status.is_(None), Show.external_status != "REMOVED")]
        if domain:
            conditions.append(Show.domain == domain.upper())
        if city:
            conditions.append(Show.city == city)
        if not include_past:
            conditions.append(Show.starts_at > now)

    shows = (
        await session.execute(select(Show).where(*conditions).order_by(Show.starts_at.asc()))
    ).scalars().all()
    if not shows:
        return []

    show_ids = select(Show.id).where(*conditions)
    avail_cond = or_(
        Seat.status == SeatStatus.AVAILABLE.value,
        and_(Seat.status == SeatStatus.HELD.value, Seat.held_until <= now),
    )
    held_cond = and_(Seat.status == SeatStatus.HELD.value, Seat.held_until > now)
    booked_cond = Seat.status == SeatStatus.BOOKED.value

    agg_rows = (
        await session.execute(
            select(
                Seat.show_id,
                func.min(Seat.price_paise).label("min_price"),
                func.count(Seat.id).label("total_count"),
                func.sum(case((avail_cond, 1), else_=0)).label("available_count"),
                func.sum(case((held_cond, 1), else_=0)).label("held_count"),
                func.sum(case((booked_cond, 1), else_=0)).label("booked_count"),
            )
            .where(Seat.show_id.in_(show_ids))
            .group_by(Seat.show_id)
        )
    ).all()

    stats_by_show = {
        row.show_id: (
            int(row.min_price or 0),
            int(row.available_count or 0),
            int(row.held_count or 0),
            int(row.booked_count or 0),
            int(row.total_count or 0),
        )
        for row in agg_rows
    }

    # Imported cinema showtimes have no seat rows until someone opens them.
    for show_id, (price, total) in (await unopened_stats(session, show_ids)).items():
        stats_by_show.setdefault(show_id, (price, total, 0, 0, total))

    summaries: list[ShowSummaryOut] = []
    for show in shows:
        min_p, avail, held, booked, total = stats_by_show.get(show.id, (0, 0, 0, 0, 0))
        summaries.append(
            ShowSummaryOut(
                id=show.id,
                slug=show.slug,
                domain=show.domain,  # type: ignore[arg-type]
                title=show.title,
                category=show.category,
                city=show.city,
                venue=show.venue,
                format_tag=show.format_tag,
                starts_at=show.starts_at,
                description=show.description,
                waiting_room_enabled=show.waiting_room_enabled,
                waiting_room_capacity=show.waiting_room_capacity,
                external_source=show.external_source,
                min_price_paise=min_p,
                available_count=avail,
                held_count=held,
                booked_count=booked,
                total_count=total,
            )
        )
    return summaries


async def get_overview(session: AsyncSession) -> dict[str, object]:
    """Counts for the Welcome page and city picker, without sending any showtimes."""
    rows = (
        await session.execute(
            select(Show.domain, Show.title, Show.city, Show.venue)
            .where(
                or_(Show.external_status.is_(None), Show.external_status != "REMOVED"),
                Show.starts_at > datetime.now(timezone.utc),
            )
            .distinct()
        )
    ).all()
    titles_by_city: dict[str, dict[str, set[str]]] = {}
    for domain, title, city, _venue in rows:
        titles_by_city.setdefault(city, {}).setdefault(domain, set()).add(title)
    cities = {
        city: {domain: len(titles) for domain, titles in by_domain.items()}
        for city, by_domain in titles_by_city.items()
    }
    return {
        "experiences": len({(domain, title) for domain, title, _city, _venue in rows}),
        "venues": len({venue for *_rest, venue in rows}),
        "cities": cities,
    }


async def get_seat_map(
    session: AsyncSession,
    show_id: int,
    *,
    bypass_cache: bool = False,
    redis: RedisService | None = None,
) -> SeatMapResponse:
    """Return the seat map for a show, reading from Redis cache when valid."""
    cache = redis or get_redis_service()
    now = datetime.now(timezone.utc)

    if not bypass_cache:
        cached_raw = await cache.get_seat_map(show_id)
        if cached_raw is not None:
            data = json.loads(cached_raw)
            has_expired_hold = any(
                s["status"] == SeatStatus.HELD.value
                and s["held_until"] is not None
                and datetime.fromisoformat(s["held_until"]) <= now
                for s in data["seats"]
            )
            if not has_expired_hold:
                SEAT_MAP_CACHE_TOTAL.labels(status="HIT").inc()
                data["cache_status"] = "HIT"
                return SeatMapResponse.model_validate(data)

    await ensure_seats(session, show_id)
    version = cache.seat_map_version(show_id)
    show = (await session.execute(select(Show).where(Show.id == show_id))).scalar_one_or_none()
    if show is None:
        raise SeatNotFoundError(f"Show {show_id} not found.")

    seats = (
        await session.execute(
            select(Seat).where(Seat.show_id == show_id).order_by(Seat.id.asc())
        )
    ).scalars().all()

    seats_out: list[SeatOut] = []
    for seat in seats:
        eff_status, held_by, held_until, booking_id = _normalize_seat_status(seat, now)
        seats_out.append(
            SeatOut(
                id=seat.id,
                show_id=seat.show_id,
                label=seat.label,
                row_label=seat.row_label,
                seat_number=seat.seat_number,
                tier=seat.tier,
                price_paise=seat.price_paise,
                status=eff_status,  # type: ignore[arg-type]
                held_by=held_by,
                held_until=held_until,
                booking_id=booking_id,
            )
        )

    cache_label = "BYPASSED" if bypass_cache else "MISS"
    SEAT_MAP_CACHE_TOTAL.labels(status=cache_label).inc()

    response = SeatMapResponse(
        show=_build_show_summary(show, list(seats), now),
        seats=seats_out,
        cache_status=cache_label,  # type: ignore[arg-type]
        generated_at=now,
    )

    ttl = get_settings().seat_map_cache_ttl_seconds
    await cache.set_seat_map(show_id, response.model_dump_json(), ttl_seconds=ttl, version=version)
    return response


async def serialize_booking(session: AsyncSession, booking: Booking) -> BookingOut:
    """Load a booking's seat details and return BookingOut."""
    rows = (
        await session.execute(
            select(Seat)
            .join(BookingSeat, BookingSeat.seat_id == Seat.id)
            .where(BookingSeat.booking_id == booking.id)
            .order_by(Seat.id.asc())
        )
    ).scalars().all()

    return BookingOut(
        id=booking.id,
        show_id=booking.show_id,
        user_id=booking.user_id,
        status=booking.status,
        lock_strategy=booking.lock_strategy,
        total_paise=booking.total_paise,
        currency="INR",
        held_until=booking.held_until,
        payment_status=booking.payment_status,
        confirmed_at=booking.confirmed_at,
        deduction_percent=booking.deduction_percent,
        deduction_paise=booking.deduction_paise,
        refund_paise=booking.refund_paise,
        cancelled_at=booking.cancelled_at,
        created_at=booking.created_at,
        seats=[
            BookingSeatOut(
                seat_id=s.id,
                label=s.label,
                tier=s.tier,
                price_paise=s.price_paise,
            )
            for s in rows
        ],
    )


async def hold_seats(
    session: AsyncSession,
    *,
    show_id: int,
    seat_ids: list[int],
    user_id: str,
    actor_role: str = "CUSTOMER",
    lock_mode: str = "auto",
    hold_ttl_seconds: int | None = None,
    redis: RedisService | None = None,
) -> BookingOut:
    """Hold one or more seats atomically and invalidate the show's seat-map cache."""
    settings = get_settings()
    ttl = hold_ttl_seconds or settings.hold_ttl_seconds
    strategy = resolve_lock_strategy(lock_mode, len(set(seat_ids)))
    start = time.perf_counter()

    show_row = (
        await session.execute(select(Show.id, Show.external_status, Show.starts_at).where(Show.id == show_id))
    ).one_or_none()
    if show_row is None:
        raise SeatNotFoundError(f"Show {show_id} not found.")
    if show_row.external_status == "REMOVED":
        raise SeatBookingError(
            "This show was withdrawn by its listing partner and is no longer on sale.",
            status_code=410,
        )
    starts_at = show_row.starts_at
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)
    if starts_at <= datetime.now(timezone.utc):
        raise SeatBookingError(
            "This show has already started, so it can no longer be booked.", status_code=410
        )

    try:
        async with write_transaction(session):
            booking, seats = await claim_seats_in_transaction(
                session,
                show_id=show_id,
                seat_ids=seat_ids,
                user_id=user_id,
                actor_role=actor_role,
                lock_mode=lock_mode,
                hold_ttl_seconds=ttl,
            )
        HOLD_ATTEMPTS_TOTAL.labels(strategy=strategy, outcome="success").inc()
    except SeatConflictError:
        HOLD_ATTEMPTS_TOTAL.labels(strategy=strategy, outcome="conflict").inc()
        raise
    except SeatBookingError:
        HOLD_ATTEMPTS_TOTAL.labels(strategy=strategy, outcome="error").inc()
        raise
    finally:
        HOLD_LATENCY_SECONDS.labels(strategy=strategy).observe(time.perf_counter() - start)

    cache = redis or get_redis_service()
    await cache.invalidate_seat_map(show_id)

    return BookingOut(
        id=booking.id,
        show_id=booking.show_id,
        user_id=booking.user_id,
        status=booking.status,
        lock_strategy=booking.lock_strategy,
        total_paise=booking.total_paise,
        currency="INR",
        held_until=booking.held_until,
        payment_status=booking.payment_status,
        confirmed_at=booking.confirmed_at,
        deduction_percent=booking.deduction_percent,
        deduction_paise=booking.deduction_paise,
        refund_paise=booking.refund_paise,
        cancelled_at=booking.cancelled_at,
        created_at=booking.created_at,
        seats=[
            BookingSeatOut(
                seat_id=s.id,
                label=s.label,
                tier=s.tier,
                price_paise=s.price_paise,
            )
            for s in seats
        ],
    )


async def release_hold(
    session: AsyncSession,
    *,
    booking_id: str,
    user_id: str,
    is_admin: bool = False,
    redis: RedisService | None = None,
) -> BookingOut:
    """Cancel a PENDING hold (owner or ADMIN) and immediately return seats to AVAILABLE."""
    now = datetime.now(timezone.utc)
    async with write_transaction(session):
        booking = (
            await session.execute(select(Booking).where(Booking.id == booking_id))
        ).scalar_one_or_none()
        if booking is None:
            raise SeatNotFoundError(f"Booking {booking_id} not found.")
        if booking.user_id != user_id and not is_admin:
            raise SeatBookingError("You can only release your own seat holds.", status_code=403)
        if booking.status != BookingStatus.PENDING.value:
            raise SeatBookingError(
                f"Cannot release booking in state {booking.status}.", status_code=409
            )
        await expire_single_booking_in_transaction(session, booking, now, cancelled=True)

    cache = redis or get_redis_service()
    await cache.invalidate_seat_map(booking.show_id)
    return await serialize_booking(session, booking)


async def get_cancellation_preview(
    session: AsyncSession,
    *,
    booking_id: str,
    user_id: str,
) -> CancellationPreviewOut:
    """Compute live cancellation eligibility, deduction %, refund INR, and terms."""
    booking = (
        await session.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if booking is None:
        raise SeatNotFoundError(f"Booking {booking_id} not found.")
    if booking.user_id != user_id:
        raise SeatBookingError("You can only view cancellation terms for your own tickets.", status_code=403)

    show = (
        await session.execute(select(Show).where(Show.id == booking.show_id))
    ).scalar_one_or_none()
    if show is None:
        raise SeatNotFoundError(f"Show {booking.show_id} not found.")

    now = datetime.now(timezone.utc)
    quote = evaluate_cancellation(booking, show, now)
    return build_preview_out(booking, show, quote)


async def cancel_confirmed_booking(
    session: AsyncSession,
    *,
    booking_id: str,
    user_id: str,
    accepted_terms: bool,
    redis: RedisService | None = None,
) -> BookingOut:
    """Cancel a confirmed booking after explicit T&Cs acceptance, calculate deduction, and free seats."""
    if not accepted_terms:
        raise SeatBookingError(
            "Please accept the Cancellation Terms & Conditions before confirming.",
            status_code=400,
        )

    now = datetime.now(timezone.utc)
    async with write_transaction(session):
        booking = (
            await session.execute(select(Booking).where(Booking.id == booking_id))
        ).scalar_one_or_none()
        if booking is None:
            raise SeatNotFoundError(f"Booking {booking_id} not found.")
        if booking.user_id != user_id:
            raise SeatBookingError("You can only cancel your own tickets.", status_code=403)
        if booking.status != BookingStatus.CONFIRMED.value:
            raise SeatBookingError(
                f"Cannot cancel ticket in state {booking.status}.", status_code=409
            )

        show = (
            await session.execute(select(Show).where(Show.id == booking.show_id))
        ).scalar_one_or_none()
        if show is None:
            raise SeatNotFoundError(f"Show {booking.show_id} not found.")

        quote = evaluate_cancellation(booking, show, now)
        if not quote.cancellable:
            raise SeatBookingError(quote.reason, status_code=409)

        seat_rows = (
            await session.execute(
                select(Seat).where(Seat.booking_id == booking.id).order_by(Seat.id.asc())
            )
        ).scalars().all()
        seat_labels = ", ".join(s.label for s in seat_rows)

        booking.status = BookingStatus.CANCELLED.value
        booking.payment_status = PaymentStatus.REFUNDED.value
        booking.deduction_percent = quote.deduction_percent
        booking.deduction_paise = quote.deduction_paise
        booking.refund_paise = quote.refund_paise
        booking.cancelled_at = now
        booking.updated_at = now

        # Immediately free every seat back to AVAILABLE & release active BookingSeat rows
        await session.execute(
            update(Seat)
            .where(Seat.booking_id == booking.id)
            .values(
                status=SeatStatus.AVAILABLE.value,
                held_by=None,
                held_until=None,
                booking_id=None,
                version=Seat.version + 1,
            )
        )
        await session.execute(
            update(BookingSeat)
            .where(BookingSeat.booking_id == booking.id)
            .values(state=BookingSeatState.RELEASED.value)
        )

        session.add(
            AuditLog(
                show_id=booking.show_id,
                booking_id=booking.id,
                event_type="TICKET_CANCELLED_REFUNDED",
                actor=user_id,
                actor_role="CUSTOMER",
                detail=(
                    f"Ticket {booking.id[:8]} cancelled by {user_id}. "
                    f"Paid INR {booking.total_paise / 100:.2f}, "
                    f"deduction {quote.deduction_percent}% (INR {quote.deduction_paise / 100:.2f}), "
                    f"refund INR {quote.refund_paise / 100:.2f}. Freed seats: {seat_labels}."
                ),
            )
        )

    cache = redis or get_redis_service()
    await cache.invalidate_seat_map(booking.show_id)
    return await serialize_booking(session, booking)


async def get_user_bookings(
    session: AsyncSession,
    *,
    user_id: str | None = None,
    show_id: int | None = None,
    limit: int = 25,
) -> list[BookingOut]:
    """List bookings filtered by user and/or show, newest first."""
    stmt = select(Booking)
    if user_id is not None:
        stmt = stmt.where(Booking.user_id == user_id)
    if show_id is not None:
        stmt = stmt.where(Booking.show_id == show_id)
    stmt = stmt.order_by(Booking.created_at.desc()).limit(limit)

    bookings = (await session.execute(stmt)).scalars().all()
    return [await serialize_booking(session, b) for b in bookings]
