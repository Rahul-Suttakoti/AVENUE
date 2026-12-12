"""Partner listings connector routes: admin status/sync controls and the partner webhook."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_roles
from app.database import get_db
from app.listings.base import WebhookAuthError
from app.listings.registry import get_listings_provider
from app.listings.sync import (
    apply_webhook_changes,
    get_listings_status,
    pull_listings,
    push_listings,
    run_to_dict,
)
from app.models import User, UserRole

router = APIRouter(tags=["partner-listings"])


def _provider_or_404():
    provider = get_listings_provider()
    if provider is None:
        raise HTTPException(status_code=404, detail="Partner listings connector is turned off.")
    return provider


@router.get("/api/admin/listings/status")
async def listings_status(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Connector status: provider, counts, last pull/push/webhook, recent runs (ADMIN only)."""
    return await get_listings_status(db)


@router.post("/api/admin/listings/sync")
async def listings_sync_now(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Run a pull (and a push, if enabled) right now (ADMIN only)."""
    from app.config import get_settings

    provider = _provider_or_404()
    # Serialize each run right away: the next run's rollback expires loaded rows.
    pull = run_to_dict(
        await pull_listings(db, provider, trigger="manual", actor=current_user.username)
    )
    push = (
        run_to_dict(await push_listings(db, provider, trigger="manual"))
        if get_settings().listings_push_enabled
        else None
    )
    return {"pull": pull, "push": push}


@router.post("/api/webhooks/listings/{provider_key}")
async def listings_webhook(
    provider_key: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Receive a signed change notification from the listings partner."""
    provider = _provider_or_404()
    if provider_key != provider.key:
        raise HTTPException(status_code=404, detail=f"No active provider named {provider_key!r}.")
    body = await request.body()
    try:
        changes = await provider.parse_webhook(dict(request.headers), body)
    except WebhookAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Bad webhook payload: {exc}") from exc
    try:
        run = await apply_webhook_changes(db, provider, changes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"accepted": len(changes), "run": run_to_dict(run)}
