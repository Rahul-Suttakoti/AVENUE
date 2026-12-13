"""Poster artwork lookup: show title -> official image URLs on District's public CDN.

Only URLs are stored, never image files. Results are kept in memory and in the `poster_art`
table (a hosted disk is wiped on every restart), on top of the starter list shipped in
`backend/app/data/district_posters.json`. Entries are kept after a title drops off District's
listing pages so shows that are still on sale keep their poster.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from app.config import get_settings
from app.database import Base, get_session_factory, write_transaction
from app.services.catalog_sync import _extract_ld_itemlists

logger = logging.getLogger(__name__)

CACHE_PATH = Path(__file__).resolve().parents[1] / "data" / "district_posters.json"
CDN_PREFIX = "https://cdn.district.in/"
REFRESH_SECONDS = 3600.0
PAGES = (
    "https://www.district.in/movies/",
    "https://www.district.in/events/",
    "https://www.district.in/events/music-in-bengaluru-book-tickets",
    "https://www.district.in/events/nightlife-in-bengaluru-book-tickets",
    "https://www.district.in/events/sports-events-in-bengaluru-book-tickets",
    "https://www.district.in/events/performances-in-bengaluru-book-tickets",
)

_posters: dict[str, dict[str, str]] | None = None
_last_refresh: float | None = None
_lock = asyncio.Lock()


class PosterArt(Base):
    __tablename__ = "poster_art"

    title_key: Mapped[str] = mapped_column(String(300), primary_key=True)
    vertical: Mapped[str] = mapped_column(Text, nullable=False)
    horizontal: Mapped[str | None] = mapped_column(Text, nullable=True)


def poster_key(title: str) -> str:
    return " ".join(title.lower().split())


def _entry(images: Any) -> dict[str, str] | None:
    urls = [images] if isinstance(images, str) else list(images or [])
    urls = [u for u in urls if isinstance(u, str) and u.startswith(CDN_PREFIX)]
    if not urls:
        return None
    vertical = next((u for u in urls if "vertical" in u), urls[0])
    horizontal = next((u for u in urls if "horizontal" in u), None)
    return {"vertical": vertical, **({"horizontal": horizontal} if horizontal else {})}


def parse_posters(page: str) -> dict[str, dict[str, str]]:
    """Extract title -> artwork URLs from a District listing page."""
    found: dict[str, dict[str, str]] = {}
    # Movie tiles: <img src="...movies-assets..." alt="Title">
    for src, alt in re.findall(
        r'<img src="(https://cdn\.district\.in/movies-assets/images/cinema/[^"]+)" alt="([^"]+)"', page
    ):
        entry = _entry(html_lib.unescape(src))
        if entry:
            found[poster_key(html_lib.unescape(alt))] = entry
    for element in _extract_ld_itemlists(page):
        item = element.get("item") if isinstance(element.get("item"), dict) else element
        title = str(item.get("name") or "").strip()
        entry = _entry(item.get("image"))
        if title and entry:
            found[poster_key(title)] = entry
    return found


def _starter_list() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


async def _load() -> dict[str, dict[str, str]]:
    known = _starter_list()
    try:
        async with get_session_factory()() as session:
            for art in (await session.execute(select(PosterArt))).scalars():
                entry = {"vertical": art.vertical}
                if art.horizontal:
                    entry["horizontal"] = art.horizontal
                known[art.title_key] = entry
    except Exception:
        logger.warning("Could not read saved posters; using the starter list.")
    return known


async def _merge(fresh: dict[str, dict[str, str]]) -> None:
    """Add artwork to the known posters (caller holds the lock) and save what changed."""
    global _posters
    if _posters is None:
        _posters = await _load()
    changed = {}
    for key, entry in fresh.items():
        merged = {**_posters.get(key, {}), **entry}
        if merged != _posters.get(key) and "vertical" in merged and len(key) <= 300:
            changed[key] = merged
    if not changed:
        return
    _posters = {**_posters, **changed}
    try:
        async with get_session_factory()() as session, write_transaction(session):
            for key, entry in changed.items():
                await session.merge(
                    PosterArt(
                        title_key=key,
                        vertical=entry["vertical"],
                        horizontal=entry.get("horizontal"),
                    )
                )
    except Exception:
        logger.warning("Could not save new posters.")


async def remember_posters(fresh: dict[str, dict[str, str]]) -> None:
    """Keep artwork found while another sync was reading District pages anyway."""
    async with _lock:
        await _merge(fresh)


async def get_posters() -> dict[str, dict[str, str]]:
    """Return known posters, refreshing from District at most once an hour."""
    global _last_refresh
    async with _lock:
        if _posters is None:
            await _merge({})
        due = _last_refresh is None or time.monotonic() - _last_refresh > REFRESH_SECONDS
        if due and get_settings().live_district_web_sync:
            _last_refresh = time.monotonic()
            async with httpx.AsyncClient(
                timeout=8.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}
            ) as client:
                pages = await asyncio.gather(*(client.get(u) for u in PAGES), return_exceptions=True)
            fresh: dict[str, dict[str, str]] = {}
            for page in pages:
                if isinstance(page, httpx.Response) and page.status_code == 200:
                    fresh.update(parse_posters(page.text))
            await _merge(fresh)
        return _posters or {}
