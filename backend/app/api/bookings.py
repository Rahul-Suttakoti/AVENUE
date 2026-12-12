"""Booking lifecycle routes protected by JWT authentication and strict RBAC.

Only CUSTOMER accounts can hold, pay for, or manage personal ticket bookings.
Handlers (ADMIN) and Reviewers (AUDITOR) are blocked (403) from buying tickets.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_roles
from app.database import get_db
from app.locking import SeatBookingError
from app.models import User, UserRole
from app.schemas import (
    BookingOut,
    CancelTicketRequest,
    CancellationPreviewOut,
    HoldSeatsRequest,
    PayBookingRequest,
    PaymentAttemptOut,
)
from app.services.booking_service import (
    cancel_confirmed_booking,
    get_cancellation_preview,
    get_user_bookings,
    hold_seats,
    release_hold,
)
from app.services.payment_service import initiate_payment

router = APIRouter(prefix="/api/bookings", tags=["bookings"])


@router.post("/hold", response_model=BookingOut, status_code=201)
async def create_seat_hold(
    body: HoldSeatsRequest,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> BookingOut:
    """Atomically hold one or more seats for ~5 minutes (RBAC: CUSTOMER only)."""
    try:
        return await hold_seats(
            db,
            show_id=body.show_id,
            seat_ids=body.seat_ids,
            user_id=current_user.username,
            actor_role=current_user.role,
            lock_mode=body.lock_mode,
            hold_ttl_seconds=body.hold_ttl_seconds,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{booking_id}/release", response_model=BookingOut)
async def release_seat_hold(
    booking_id: str,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> BookingOut:
    """Cancel a PENDING hold owned by the CUSTOMER and return seats to AVAILABLE."""
    try:
        return await release_hold(
            db,
            booking_id=booking_id,
            user_id=current_user.username,
            is_admin=False,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/{booking_id}/cancellation-preview", response_model=CancellationPreviewOut)
async def preview_ticket_cancellation(
    booking_id: str,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> CancellationPreviewOut:
    """Preview deduction %, refund amount, and cancellation Terms & Conditions (CUSTOMER only)."""
    try:
        return await get_cancellation_preview(
            db,
            booking_id=booking_id,
            user_id=current_user.username,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{booking_id}/cancel", response_model=BookingOut)
async def cancel_ticket(
    booking_id: str,
    body: CancelTicketRequest,
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> BookingOut:
    """Cancel a CONFIRMED ticket with T&Cs acceptance, refund deduction, and instant seat release."""
    try:
        return await cancel_confirmed_booking(
            db,
            booking_id=booking_id,
            user_id=current_user.username,
            accepted_terms=body.accepted_terms,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/{booking_id}/pay", response_model=PaymentAttemptOut)
async def pay_for_booking(
    booking_id: str,
    body: PayBookingRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> PaymentAttemptOut:
    """Process an idempotent INR payment for a booking owned by the CUSTOMER."""
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=400,
            detail="Missing required Idempotency-Key header for payment.",
        )

    try:
        return await initiate_payment(
            db,
            booking_id=booking_id,
            user_id=current_user.username,
            idempotency_key=idempotency_key.strip(),
            outcome=body.outcome,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("", response_model=list[BookingOut])
async def list_my_bookings(
    show_id: int | None = Query(default=None),
    current_user: User = Depends(require_roles(UserRole.CUSTOMER)),
    db: AsyncSession = Depends(get_db),
) -> list[BookingOut]:
    """List recent bookings belonging strictly to the authenticated CUSTOMER."""
    return await get_user_bookings(db, user_id=current_user.username, show_id=show_id)
