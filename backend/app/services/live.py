"""In-process publish/subscribe behind GET /api/stream (Server-Sent Events).

Messages only say what changed ("seats of show 12", "the show list"); clients then read the
normal, permission-checked endpoints. Nothing personal goes over the stream, so it needs no
login. With several API processes each serves its own subscribers, and the clients' slower
polling covers the rest.
"""

from __future__ import annotations

import asyncio
import json
import signal
import threading
from typing import Any, AsyncIterator

HEARTBEAT_SECONDS = 15.0
_QUEUE_SIZE = 200

_subscribers: set[asyncio.Queue[dict[str, Any] | None]] = set()


def publish(kind: str, **data: Any) -> None:
    """Tell every open page that something changed. Never blocks or raises."""
    message = {"type": kind, **data}
    for queue in list(_subscribers):
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            # A stalled reader: drop its backlog and have it reload everything instead.
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait({"type": "resync"})


def close_all() -> None:
    """End every open stream so the server can shut down promptly."""
    for queue in list(_subscribers):
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)


async def event_stream() -> AsyncIterator[str]:
    """Yield SSE frames until the client leaves or the server stops."""
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=_QUEUE_SIZE)
    _subscribers.add(queue)
    try:
        yield 'retry: 3000\ndata: {"type": "hello"}\n\n'
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                yield 'data: {"type": "ping"}\n\n'
                continue
            if message is None:
                return
            yield f"data: {json.dumps(message)}\n\n"
    finally:
        _subscribers.discard(queue)


def close_streams_on_shutdown_signal() -> None:
    """Uvicorn waits for open responses before its shutdown hooks run, and a stream never ends
    by itself, so end them as soon as the stop signal arrives."""
    if threading.current_thread() is not threading.main_thread():
        return
    loop = asyncio.get_running_loop()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        previous = signal.getsignal(number) if number is not None else None
        if not callable(previous):
            continue

        def handler(signum, frame, previous=previous):
            loop.call_soon_threadsafe(close_all)
            previous(signum, frame)

        signal.signal(number, handler)
