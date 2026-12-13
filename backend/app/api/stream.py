"""Live update stream for open pages."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.services.live import event_stream

router = APIRouter(prefix="/api/stream", tags=["live"])


@router.get("")
async def stream_updates() -> StreamingResponse:
    """Server-Sent Events saying which seats or lists changed (no personal data)."""
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
