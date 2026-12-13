"""Machine-only endpoint for the outside timer that keeps District data fresh."""

from __future__ import annotations

import hmac
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, status

from app.config import get_settings
from app.services import sync_jobs

router = APIRouter(prefix="/api/internal", tags=["internal"], include_in_schema=False)


@router.post("/sync/run", status_code=status.HTTP_202_ACCEPTED)
async def run_sync(
    job: Literal["events", "cinemas", "posters", "all"] = Query(default="events"),
    x_sync_cron_token: str = Header(default=""),
) -> dict[str, list[str]]:
    """Start a District sync in the background. Off unless SYNC_CRON_TOKEN is set."""
    expected = get_settings().sync_cron_token
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    if not hmac.compare_digest(x_sync_cron_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid sync token.")
    return sync_jobs.start(job)
