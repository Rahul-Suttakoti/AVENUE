"""Show listing, Redis-cached seat maps, and RBAC-protected waiting room endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, require_roles
from app.database import get_db, write_transaction
from app.locking import SeatNotFoundError
from app.models import AuditLog, Show, User, UserRole
from app.redis_service import get_redis_service
from app.schemas import SeatMapResponse, ShowSummaryOut, WaitingRoomStatusOut
from app.services.booking_service import get_overview, get_seat_map, list_shows
from app.services.catalog_sync import get_sync_status
from app.services.cinema_sync import note_city_viewed
from app.services.live import publish
from app.services.posters import get_posters

router = APIRouter(prefix="/api/shows", tags=["shows"])


class WaitingRoomConfigRequest(BaseModel):
    enabled: bool
    capacity: int = Field(default=25, ge=1, le=5000)


@router.get("", response_model=list[ShowSummaryOut])
async def get_shows(
    domain: str | None = Query(default=None, description="MOVIES, CONCERTS, SPORTS, or COMEDY"),
    city: str | None = Query(default=None),
    include_past: bool = Query(default=False),
    ids: list[int] | None = Query(default=None, max_length=200),
    db: AsyncSession = Depends(get_db),
) -> list[ShowSummaryOut]:
    """Public browse: list up-to-date shows optionally filtered by District domain and city."""
    if city:
        note_city_viewed(city)
    return await list_shows(db, domain=domain, city=city, include_past=include_past, ids=ids)


@router.get("/overview")
async def get_shows_overview(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    """Public counts: experiences, venues, and titles per category in each city."""
    return await get_overview(db)


@router.get("/sync-status")
async def get_catalog_sync_status() -> dict[str, object]:
    """Public status of automatic live District schedule synchronization."""
    return get_sync_status()


@router.get("/posters")
async def get_show_posters() -> dict[str, dict[str, str]]:
    """Public artwork URLs keyed by lower-cased show title."""
    return await get_posters()


@router.get("/{show_id}/seats", response_model=SeatMapResponse)
async def get_show_seat_map(
    show_id: int,
    bypass_cache: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
) -> SeatMapResponse:
    """Public browse: return seat map for a show (Redis-cached with Postgres fallback)."""
    try:
        return await get_seat_map(db, show_id, bypass_cache=bypass_cache)
    except SeatNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc


@router.post("/{show_id}/waiting-room/join", response_model=WaitingRoomStatusOut)
async def join_waiting_room(
    show_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WaitingRoomStatusOut:
    """Join or heartbeat in a show's Redis virtual waiting room as authenticated user."""
    show = (await db.execute(select(Show).where(Show.id == show_id))).scalar_one_or_none()
    if show is None:
        raise HTTPException(status_code=404, detail=f"Show {show_id} not found.")

    if not show.waiting_room_enabled:
        return WaitingRoomStatusOut(
            show_id=show_id,
            user_id=current_user.username,
            waiting_room_enabled=False,
            admitted=True,
            position=0,
            queue_length=0,
            active_shoppers=1,
            capacity=show.waiting_room_capacity,
        )

    redis = get_redis_service()
    status = await redis.waiting_room_status(
        show_id=show_id, user_id=current_user.username, capacity=show.waiting_room_capacity
    )
    return WaitingRoomStatusOut(
        show_id=show_id,
        user_id=current_user.username,
        waiting_room_enabled=True,
        admitted=status.admitted,
        position=status.position,
        queue_length=status.queue_length,
        active_shoppers=status.active_shoppers,
        capacity=show.waiting_room_capacity,
    )


@router.post("/{show_id}/waiting-room/leave")
async def leave_waiting_room(
    show_id: int,
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Leave a show's virtual waiting room so the next person in queue is promoted."""
    redis = get_redis_service()
    await redis.waiting_room_leave(show_id=show_id, user_id=current_user.username)
    return {"status": "left"}


@router.post("/{show_id}/waiting-room/config", response_model=ShowSummaryOut)
async def configure_waiting_room(
    show_id: int,
    body: WaitingRoomConfigRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> ShowSummaryOut:
    """Toggle flash-sale waiting room settings for a show (ADMIN only)."""
    async with write_transaction(db):
        show = (await db.execute(select(Show).where(Show.id == show_id))).scalar_one_or_none()
        if show is None:
            raise HTTPException(status_code=404, detail=f"Show {show_id} not found.")
        show.waiting_room_enabled = body.enabled
        show.waiting_room_capacity = body.capacity
        db.add(
            AuditLog(
                show_id=show_id,
                booking_id=None,
                event_type="ADMIN_WAITING_ROOM_UPDATED",
                actor=current_user.username,
                actor_role=current_user.role,
                detail=f"Waiting room enabled={body.enabled}, capacity={body.capacity}.",
            )
        )

    await get_redis_service().invalidate_seat_map(show_id)
    publish("shows")
    for item in await list_shows(db, ids=[show_id]):
        if item.id == show_id:
            return item
    raise HTTPException(status_code=404, detail=f"Show {show_id} not found.")
