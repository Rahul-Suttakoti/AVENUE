"""District sync jobs that can be started from outside (see app/api/internal.py).

A free host puts the site to sleep when nobody visits, which also stops the in-process
schedules. An outside timer calls in to wake it and start these. They only read what is due
and share the limits and back-off of the normal schedules, so extra calls do no harm.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from app.config import get_settings
from app.database import get_session_factory
from app.services.catalog_sync import sync_district_catalog
from app.services.cinema_sync import sync_due_cities
from app.services.posters import get_posters

logger = logging.getLogger(__name__)


async def _events() -> None:
    async with get_session_factory()() as session:
        await sync_district_catalog(session)


async def _cinemas() -> None:
    await sync_due_cities(others=False)


async def _all_cities() -> None:
    await sync_due_cities(others=True)


async def _posters() -> None:
    await get_posters()


_JOBS: dict[str, Callable[[], Awaitable[None]]] = {
    "events": _events,
    "cinemas": _cinemas,
    "all-cities": _all_cities,
    "posters": _posters,
}
_GROUPS = {"all": ("events", "posters", "all-cities")}
_running: dict[str, asyncio.Task[None]] = {}


async def _run(name: str) -> None:
    try:
        await _JOBS[name]()
        logger.warning("Sync job %s finished", name)
    except Exception:
        logger.exception("Sync job %s failed", name)


def start(job: str) -> dict[str, list[str]]:
    """Start a job in the background, skipping any that is still running."""
    started: list[str] = []
    already: list[str] = []
    if not get_settings().live_district_web_sync:
        return {"started": started, "already_running": already}
    for name in _GROUPS.get(job, (job,)):
        task = _running.get(name)
        if task is not None and not task.done():
            already.append(name)
            continue
        _running[name] = asyncio.create_task(_run(name))
        started.append(name)
    return {"started": started, "already_running": already}


async def cancel_all() -> None:
    """Stop running jobs when the server shuts down."""
    tasks = [t for t in _running.values() if not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _running.clear()
