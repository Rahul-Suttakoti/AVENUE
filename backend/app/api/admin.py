"""Admin & operations routes guarded by RBAC."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_roles
from app.database import get_db, write_transaction
from app.models import (
    AuditLog,
    Booking,
    BookingSeat,
    PaymentAttempt,
    Seat,
    SeatStatus,
    Show,
    User,
    UserRole,
    WebhookEvent,
)
from app.redis_service import get_redis_service
from app.schemas import BookingOut, CreateShowRequest, ShowSummaryOut, UserOut
from app.seed import create_show_with_seats
from app.services.booking_service import get_user_bookings, list_shows
from app.services.catalog_sync import sync_district_catalog
from app.services.live import publish

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.post("/shows", response_model=ShowSummaryOut, status_code=201)
async def publish_show(
    body: CreateShowRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> ShowSummaryOut:
    """Publish a new up-to-date Movie, Concert, Sports, or Comedy show (ADMIN only)."""
    now = datetime.now(timezone.utc)
    if body.starts_at is not None:
        starts_at = (
            body.starts_at.replace(tzinfo=timezone.utc)
            if body.starts_at.tzinfo is None
            else body.starts_at.astimezone(timezone.utc)
        )
    else:
        starts_at = now + timedelta(hours=body.starts_in_hours)
    async with write_transaction(db):
        show = await create_show_with_seats(
            db,
            slug=None,
            domain=body.domain,
            title=body.title.strip(),
            category=body.category.strip(),
            city=body.city.strip(),
            venue=body.venue.strip(),
            format_tag=body.format_tag.strip(),
            starts_at=starts_at,
            description=body.description.strip(),
            vip_paise=body.vip_price_paise,
            premium_paise=body.premium_price_paise,
            standard_paise=body.standard_price_paise,
            total_seats=body.total_seats,
            waiting_room_enabled=body.waiting_room_enabled,
            waiting_room_capacity=body.waiting_room_capacity,
        )
        show_id = show.id
        db.add(
            AuditLog(
                show_id=show_id,
                booking_id=None,
                event_type="ADMIN_SHOW_PUBLISHED",
                actor=current_user.username,
                actor_role=current_user.role,
                detail=f"Published [{body.domain}] '{body.title}' in {body.city} ({body.total_seats} seats).",
            )
        )

    publish("shows")
    for item in await list_shows(db, ids=[show_id]):
        if item.id == show_id:
            return item
    raise HTTPException(status_code=500, detail="Created show could not be loaded.")


@router.post("/shows/refresh-schedule")
async def refresh_show_schedule(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int | str]:
    """Sync latest District catalog feed and roll past showtimes forward (ADMIN only)."""
    res = await sync_district_catalog(db, actor=current_user.username)
    return {
        "added_shows": res.added_shows,
        "refreshed_shows": res.rolled_forward_shows,
        "updated_shows": res.updated_metadata,
        "source": res.source,
    }


@router.post("/shows/{show_id}/reset")
async def reset_show_seats(
    show_id: int,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Reset all seats and bookings for a show back to AVAILABLE (ADMIN only)."""
    show = (await db.execute(select(Show).where(Show.id == show_id))).scalar_one_or_none()
    if show is None:
        raise HTTPException(status_code=404, detail=f"Show {show_id} not found.")
    show_title = show.title

    async with write_transaction(db):
        booking_ids = (
            await db.execute(select(Booking.id).where(Booking.show_id == show_id))
        ).scalars().all()
        if booking_ids:
            await db.execute(
                delete(WebhookEvent).where(WebhookEvent.booking_id.in_(booking_ids))
            )
            await db.execute(
                delete(PaymentAttempt).where(PaymentAttempt.booking_id.in_(booking_ids))
            )
            await db.execute(
                delete(BookingSeat).where(BookingSeat.booking_id.in_(booking_ids))
            )
        await db.execute(
            update(Seat)
            .where(Seat.show_id == show_id)
            .values(
                status=SeatStatus.AVAILABLE.value,
                held_by=None,
                held_until=None,
                booking_id=None,
                version=1,
            )
        )
        if booking_ids:
            await db.execute(delete(Booking).where(Booking.show_id == show_id))
        db.add(
            AuditLog(
                show_id=show_id,
                booking_id=None,
                event_type="ADMIN_SHOW_RESET",
                actor=current_user.username,
                actor_role=current_user.role,
                detail=f"Admin reset all seats for show #{show_id} ({show_title}) to AVAILABLE.",
            )
        )

    await get_redis_service().invalidate_seat_map(show_id)
    return {"status": "reset", "show_id": str(show_id)}


@router.get("/bookings", response_model=list[BookingOut])
async def list_all_bookings(
    show_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR)),
    db: AsyncSession = Depends(get_db),
) -> list[BookingOut]:
    """List bookings across all users (RBAC: ADMIN or AUDITOR)."""
    return await get_user_bookings(db, user_id=None, show_id=show_id, limit=limit)


@router.get("/users", response_model=list[UserOut])
async def list_users(
    _current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> list[UserOut]:
    """List registered accounts and their RBAC roles (ADMIN only)."""
    users = (await db.execute(select(User).order_by(User.id.asc()))).scalars().all()
    return [
        UserOut(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            role=u.role,  # type: ignore[arg-type]
            is_active=u.is_active,
            created_at=u.created_at,
        )
        for u in users
    ]
