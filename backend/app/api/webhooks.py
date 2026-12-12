"""Payment webhook endpoint (secret-authenticated) and RBAC-guarded mock adversarial gateway."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_roles
from app.config import get_settings
from app.database import get_db
from app.locking import SeatBookingError
from app.models import User, UserRole
from app.schemas import (
    AdversarialWebhookRequest,
    AdversarialWebhookResponse,
    WebhookPayload,
    WebhookResultOut,
)
from app.services.payment_service import (
    process_payment_webhook,
    simulate_adversarial_webhooks,
)

router = APIRouter(tags=["webhooks"])


@router.post("/api/webhooks/payment", response_model=WebhookResultOut)
async def receive_payment_webhook(
    payload: WebhookPayload,
    x_webhook_secret: str | None = Header(default=None, alias="X-Webhook-Secret"),
    db: AsyncSession = Depends(get_db),
) -> WebhookResultOut:
    """Receive gateway payment webhooks idempotently (authenticated via X-Webhook-Secret)."""
    expected = get_settings().webhook_secret
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Webhook-Secret header.")

    try:
        return await process_payment_webhook(db, payload)
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/api/mock-gateway/adversarial", response_model=AdversarialWebhookResponse)
async def trigger_adversarial_webhooks(
    body: AdversarialWebhookRequest,
    _current_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> AdversarialWebhookResponse:
    """Simulate duplicate, out-of-order, or expired webhooks (RBAC: ADMIN only)."""
    try:
        return await simulate_adversarial_webhooks(
            db,
            booking_id=body.booking_id,
            mode=body.mode,
            delay_ms=body.delay_ms,
        )
    except SeatBookingError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
