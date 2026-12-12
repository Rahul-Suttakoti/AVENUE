"""Dedicated Audit Center routes (strictly separated and RBAC-restricted to AUDITOR & ADMIN)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_roles
from app.database import get_db
from app.models import User, UserRole
from app.schemas import AuditLogOut
from app.services.audit_service import list_audit_events

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/logs", response_model=list[AuditLogOut])
async def get_audit_logs(
    show_id: int | None = Query(default=None),
    event_type: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _current_user: User = Depends(require_roles(UserRole.AUDITOR, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> list[AuditLogOut]:
    """Read immutable system audit events (RBAC: AUDITOR or ADMIN only)."""
    return await list_audit_events(
        db,
        show_id=show_id,
        event_type=event_type.strip() if event_type else None,
        actor=actor.strip() if actor else None,
        limit=limit,
    )
