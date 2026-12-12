"""Defense-in-depth seat locking engine.

Layer 1 (Optimistic): Atomic conditional SQL UPDATE (`WHERE status = 'AVAILABLE'`).
Layer 2 (Pessimistic): Deterministic sorted-ID row locking (`SELECT ... FOR UPDATE`).
Layer 3 (Constraint): Partial unique indexes on `booking_seats` (`uq_one_active_seat_per_show`
and `uq_one_confirmed_booking_per_seat`) so the database rejects any duplicate even if
application code contains a bug.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuditLog,
    Booking,
    BookingSeat,
    BookingSeatState,
    BookingStatus,
    PaymentStatus,
    Seat,
    SeatStatus,
)


class SeatBookingError(Exception):
    """Base domain exception for seat booking operations."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class SeatNotFoundError(SeatBookingError):
    """Raised when one or more requested seats do not exist for the show."""

    def __init__(self, message: str = "One or more seats were not found.") -> None:
        super().__init__(message, status_code=404)


class SeatConflictError(SeatBookingError):
    """Raised when a requested seat is already held or booked."""

    def __init__(self, message: str = "Seat is already held or booked by another user.") -> None:
        super().__init__(message, status_code=409)


class HoldExpiredError(SeatBookingError):
    """Raised when attempting to confirm or pay for an expired hold."""

    def __init__(self, message: str = "Your seat hold has expired. Please select seats again.") -> None:
        super().__init__(message, status_code=410)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_lock_strategy(lock_mode: str, seat_count: int) -> str:
    """Resolve `auto` into optimistic (single seat) or pessimistic (group booking)."""
    if lock_mode in ("optimistic", "pessimistic"):
        return lock_mode
    return "optimistic" if seat_count == 1 else "pessimistic"


async def release_expired_holds_for_seats(
    session: AsyncSession,
    show_id: int,
    seat_ids: Iterable[int],
    now: datetime,
) -> int:
    """Inline expiry check: release any expired holds on the target seats.

    Correctness never depends on the background sweeper running on time.
    """
    target_ids = sorted(set(seat_ids))
    if not target_ids:
        return 0

    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

    stmt = select(Seat).where(
        and_(
            Seat.show_id == show_id,
            Seat.id.in_(target_ids),
            Seat.status == SeatStatus.HELD.value,
            Seat.held_until <= now,
        )
    )
    if dialect != "sqlite":
        stmt = stmt.order_by(Seat.id.asc()).with_for_update(skip_locked=False)

    expired_seats = (await session.execute(stmt)).scalars().all()
    if not expired_seats:
        return 0

    expired_booking_ids = {s.booking_id for s in expired_seats if s.booking_id}

    for seat in expired_seats:
        seat.status = SeatStatus.AVAILABLE.value
        seat.held_by = None
        seat.held_until = None
        seat.booking_id = None
        seat.version += 1

    if expired_booking_ids:
        await session.execute(
            update(Booking)
            .where(
                and_(
                    Booking.id.in_(expired_booking_ids),
                    Booking.status == BookingStatus.PENDING.value,
                )
            )
            .values(
                status=BookingStatus.EXPIRED.value,
                payment_status=PaymentStatus.FAILED.value,
                updated_at=now,
            )
        )
        await session.execute(
            update(BookingSeat)
            .where(
                and_(
                    BookingSeat.booking_id.in_(expired_booking_ids),
                    BookingSeat.state == BookingSeatState.HELD.value,
                )
            )
            .values(state=BookingSeatState.RELEASED.value)
        )
        # Also release any sibling seats belonging to those expired bookings
        await session.execute(
            update(Seat)
            .where(
                and_(
                    Seat.booking_id.in_(expired_booking_ids),
                    Seat.status == SeatStatus.HELD.value,
                )
            )
            .values(
                status=SeatStatus.AVAILABLE.value,
                held_by=None,
                held_until=None,
                booking_id=None,
                version=Seat.version + 1,
            )
        )

    session.add(
        AuditLog(
            show_id=show_id,
            booking_id=next(iter(expired_booking_ids), None),
            event_type="HOLD_EXPIRED_INLINE",
            actor="system",
            actor_role="SYSTEM",
            detail=f"Inline expiry freed {len(expired_seats)} expired seat(s) before new hold.",
        )
    )
    return len(expired_seats)


async def claim_seats_in_transaction(
    session: AsyncSession,
    *,
    show_id: int,
    seat_ids: list[int],
    user_id: str,
    actor_role: str = "CUSTOMER",
    lock_mode: str,
    hold_ttl_seconds: int,
    now: datetime | None = None,
) -> tuple[Booking, list[Seat]]:
    """Claim one or more seats inside an active write transaction.

    Caller must manage the enclosing transaction (`write_transaction(session)`).
    """
    current_time = now or datetime.now(timezone.utc)
    ordered_ids = sorted(set(seat_ids))
    if not ordered_ids:
        raise SeatBookingError("At least one seat_id is required.", status_code=400)

    strategy = resolve_lock_strategy(lock_mode, len(ordered_ids))
    held_until = current_time + timedelta(seconds=hold_ttl_seconds)

    # Ensure expired holds on these seats are freed inline before claiming
    await release_expired_holds_for_seats(session, show_id, ordered_ids, current_time)

    # Verify all requested seats exist for this show
    seats_query = select(Seat).where(and_(Seat.show_id == show_id, Seat.id.in_(ordered_ids)))
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

    if strategy == "pessimistic":
        # Layer 2: Pessimistic row locking in deterministic ascending seat_id order
        # to eliminate deadlocks on overlapping multi-seat selections.
        seats_query = seats_query.order_by(Seat.id.asc())
        if dialect != "sqlite":
            seats_query = seats_query.with_for_update()

    found_seats = (await session.execute(seats_query)).scalars().all()
    if len(found_seats) != len(ordered_ids):
        raise SeatNotFoundError("One or more requested seats do not exist for this show.")

    total_paise = sum(s.price_paise for s in found_seats)
    booking = Booking(
        show_id=show_id,
        user_id=user_id,
        status=BookingStatus.PENDING.value,
        lock_strategy=strategy,
        total_paise=total_paise,
        held_until=held_until,
        payment_status=PaymentStatus.UNPAID.value,
    )
    session.add(booking)
    await session.flush()  # Populate booking.id

    if strategy == "optimistic":
        # Layer 1: Single atomic conditional SQL UPDATE.
        # Affects 0 rows (or < len(ordered_ids)) if any seat was claimed concurrently.
        upd = (
            update(Seat)
            .where(
                and_(
                    Seat.show_id == show_id,
                    Seat.id.in_(ordered_ids),
                    or_(
                        Seat.status == SeatStatus.AVAILABLE.value,
                        and_(
                            Seat.status == SeatStatus.HELD.value,
                            Seat.held_until <= current_time,
                        ),
                    ),
                )
            )
            .values(
                status=SeatStatus.HELD.value,
                held_by=user_id,
                held_until=held_until,
                booking_id=booking.id,
                version=Seat.version + 1,
            )
            .execution_options(synchronize_session=False)
        )
        result = await session.execute(upd)
        if result.rowcount != len(ordered_ids):
            raise SeatConflictError(
                "One or more selected seats were just claimed by another user."
            )
    else:
        # Pessimistic path: rows are already locked in sorted order (on Postgres)
        # or serialized by SQLite write transaction.
        unavailable = [
            s.label
            for s in found_seats
            if not (
                s.status == SeatStatus.AVAILABLE.value
                or (
                    s.status == SeatStatus.HELD.value
                    and s.held_until is not None
                    and _ensure_utc(s.held_until) <= current_time
                )
            )
        ]
        if unavailable:
            raise SeatConflictError(
                f"Seat(s) {', '.join(unavailable)} are already held or booked."
            )

        for seat in found_seats:
            seat.status = SeatStatus.HELD.value
            seat.held_by = user_id
            seat.held_until = held_until
            seat.booking_id = booking.id
            seat.version += 1

    # Layer 3: Insert into `booking_seats` protected by partial unique indexes.
    for seat in found_seats:
        session.add(
            BookingSeat(
                show_id=show_id,
                seat_id=seat.id,
                booking_id=booking.id,
                state=BookingSeatState.HELD.value,
            )
        )

    try:
        await session.flush()
    except IntegrityError as exc:
        raise SeatConflictError(
            "Database unique constraint blocked a duplicate seat claim."
        ) from exc

    # Refresh seats cleanly in deterministic order
    refreshed = (
        await session.execute(
            select(Seat)
            .where(and_(Seat.show_id == show_id, Seat.id.in_(ordered_ids)))
            .order_by(Seat.id.asc())
            .execution_options(populate_existing=True)
        )
    ).scalars().all()

    labels = ", ".join(s.label for s in refreshed)
    session.add(
        AuditLog(
            show_id=show_id,
            booking_id=booking.id,
            event_type="SEAT_HELD",
            actor=user_id,
            actor_role=actor_role,
            detail=f"Held [{labels}] via {strategy} lock until {held_until.isoformat()}.",
        )
    )
    return booking, list(refreshed)


async def confirm_booking_in_transaction(
    session: AsyncSession,
    *,
    booking_id: str,
    now: datetime | None = None,
) -> Booking:
    """Transition a PENDING booking and its HELD seats to CONFIRMED / BOOKED."""
    current_time = now or datetime.now(timezone.utc)
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"

    stmt = select(Booking).where(Booking.id == booking_id)
    if dialect != "sqlite":
        stmt = stmt.with_for_update()

    booking = (await session.execute(stmt)).scalar_one_or_none()
    if booking is None:
        raise SeatNotFoundError(f"Booking {booking_id} not found.")

    if booking.status == BookingStatus.CONFIRMED.value:
        return booking

    if booking.status in (BookingStatus.EXPIRED.value, BookingStatus.CANCELLED.value):
        raise HoldExpiredError("Booking has already expired or been cancelled.")

    if _ensure_utc(booking.held_until) <= current_time:
        # Expired before payment completed -> release seats immediately
        await expire_single_booking_in_transaction(session, booking, current_time)
        raise HoldExpiredError()

    booking.status = BookingStatus.CONFIRMED.value
    booking.payment_status = PaymentStatus.PAID.value
    booking.confirmed_at = current_time
    booking.updated_at = current_time

    await session.execute(
        update(Seat)
        .where(
            and_(
                Seat.booking_id == booking.id,
                Seat.status == SeatStatus.HELD.value,
            )
        )
        .values(
            status=SeatStatus.BOOKED.value,
            held_until=None,
            version=Seat.version + 1,
        )
    )

    await session.execute(
        update(BookingSeat)
        .where(BookingSeat.booking_id == booking.id)
        .values(state=BookingSeatState.CONFIRMED.value)
    )

    try:
        await session.flush()
    except IntegrityError as exc:
        raise SeatConflictError(
            "Database unique constraint prevented double confirmation."
        ) from exc

    session.add(
        AuditLog(
            show_id=booking.show_id,
            booking_id=booking.id,
            event_type="BOOKING_CONFIRMED",
            actor=booking.user_id,
            actor_role="CUSTOMER",
            detail=f"Booking {booking.id[:8]} confirmed; seats permanently BOOKED.",
        )
    )
    return booking


async def expire_single_booking_in_transaction(
    session: AsyncSession,
    booking: Booking,
    now: datetime,
    *,
    cancelled: bool = False,
) -> None:
    """Release a single PENDING booking and return its seats to AVAILABLE."""
    new_status = BookingStatus.CANCELLED.value if cancelled else BookingStatus.EXPIRED.value
    booking.status = new_status
    booking.payment_status = PaymentStatus.FAILED.value
    booking.updated_at = now

    await session.execute(
        update(Seat)
        .where(and_(Seat.booking_id == booking.id, Seat.status == SeatStatus.HELD.value))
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
        .where(
            and_(
                BookingSeat.booking_id == booking.id,
                BookingSeat.state == BookingSeatState.HELD.value,
            )
        )
        .values(state=BookingSeatState.RELEASED.value)
    )
    session.add(
        AuditLog(
            show_id=booking.show_id,
            booking_id=booking.id,
            event_type="BOOKING_CANCELLED" if cancelled else "HOLD_EXPIRED",
            actor=booking.user_id,
            actor_role="CUSTOMER" if cancelled else "SYSTEM",
            detail=f"Booking {booking.id[:8]} transitioned to {new_status}; seats returned to AVAILABLE.",
        )
    )
