"""Dedicated audit logging service separated from booking/ticketing logic."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import write_transaction
from app.models import AuditLog
from app.schemas import AuditLogOut


async def record_audit_event(
    session: AsyncSession,
    *,
    event_type: str,
    actor: str,
    actor_role: str,
    detail: str,
    show_id: int | None = None,
    booking_id: str | None = None,
) -> None:
    """Persist an immutable audit log entry inside its own transaction."""
    async with write_transaction(session):
        session.add(
            AuditLog(
                show_id=show_id,
                booking_id=booking_id,
                event_type=event_type,
                actor=actor,
                actor_role=actor_role,
                detail=detail,
            )
        )


async def list_audit_events(
    session: AsyncSession,
    *,
    show_id: int | None = None,
    event_type: str | None = None,
    actor: str | None = None,
    limit: int = 100,
) -> list[AuditLogOut]:
    """Query audit events with optional filters for AUDITOR and ADMIN roles."""
    stmt = select(AuditLog)
    if show_id is not None:
        stmt = stmt.where(AuditLog.show_id == show_id)
    if event_type:
        stmt = stmt.where(AuditLog.event_type == event_type)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)

    stmt = stmt.order_by(AuditLog.id.desc()).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        AuditLogOut(
            id=r.id,
            show_id=r.show_id,
            booking_id=r.booking_id,
            event_type=r.event_type,
            actor=r.actor,
            actor_role=r.actor_role,
            detail=r.detail,
            created_at=r.created_at,
        )
        for r in rows
    ]
