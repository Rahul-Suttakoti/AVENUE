"""Automatic District-style catalog synchronization engine.

Keeps Movies, Concerts, Sports, and Comedy shows continuously up to date:
1. Fetches the latest catalog feed from `DISTRICT_FEED_URL` (if configured) or the
   hot-reloaded local feed (`backend/app/data/district_feed.json`).
2. When `live_district_web_sync` is enabled, concurrently polls public District pages
   (`district.in/movies`, `district.in/events`) and ingests newly released movies
   (across 30-day multi-theater schedules) and live scheduled events with INR pricing.
3. Automatically rolls expired showtimes forward cleanly without duplicating existing
   theater slots. Live District events are the exception: they keep District's real date,
   follow its date/price changes, and drop out of the listings once they have started.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_session_factory, write_transaction
from app.models import (
    AuditLog,
    Booking,
    BookingStatus,
    PaymentStatus,
    Seat,
    SeatStatus,
    Show,
)
from app.services.live import publish
from app.seed import _row_label_for_index, _tier_for_row, bulk_insert_shows

logger = logging.getLogger(__name__)

DEFAULT_FEED_PATH = Path(__file__).resolve().parents[1] / "data" / "district_feed.json"
IST_OFFSET = timedelta(hours=5, minutes=30)
LIVE_EVENT_SLUG_PREFIX = "live-ev-"
LIVE_EVENT_DESCRIPTION_PREFIX = "Live event synced directly from District"

_LAST_SYNC_STATE: dict[str, Any] = {
    "last_synced_at": None,
    "source": "pending",
    "added_shows": 0,
    "rolled_forward_shows": 0,
    "updated_metadata": 0,
    "live_items_discovered": 0,
}

# Multi-city theater templates used when a brand-new live District movie drops
LIVE_MOVIE_SCREENS = [
    ("Mumbai", "PVR ICON IMAX · Lower Parel, Mumbai", 140, 14, "IMAX 3D · M-Ticket · F&B"),
    ("Delhi NCR", "PVR Select Citywalk · Saket, New Delhi", 120, 12, "Laser 4K · Dolby Atmos · M-Ticket"),
    ("Bengaluru", "PVR IMAX · Vega City, Bengaluru", 140, 14, "IMAX · Recliner · F&B"),
    ("Hyderabad", "AMB Cinemas · Gachibowli, Hyderabad", 120, 12, "Dolby Atmos · Laser · M-Ticket"),
]


def _movie_languages_for_title(title: str) -> str:
    low = title.lower()
    if "ramayana" in low:
        return "Hindi / English"
    if "vrushakarma" in low:
        return "Telugu / Hindi"
    if "idupu" in low or "makkal" in low:
        return "Tamil"
    if "hubballi" in low:
        return "Kannada"
    if "bhaarath" in low:
        return "Tamil / Telugu"
    if "alias" in low:
        return "Telugu / Kannada"
    if "mayan" in low:
        return "Tamil / English"
    return "Hindi / English"


@dataclass
class CatalogSyncResult:
    """Summary of an automatic catalog sync run."""

    added_shows: int
    rolled_forward_shows: int
    updated_metadata: int
    source: str
    live_items_discovered: int = 0


def get_sync_status() -> dict[str, Any]:
    """Return latest automatic sync telemetry."""
    settings = get_settings()
    return {
        **_LAST_SYNC_STATE,
        "live_sync_enabled": settings.live_district_web_sync,
        "sync_interval_seconds": settings.catalog_sync_interval_seconds,
    }


def _normalize_city(raw_city: str) -> str:
    clean = (raw_city or "").strip()
    lower = clean.lower()
    if lower in ("bangalore", "bengaluru"):
        return "Bengaluru"
    if lower in ("new delhi", "delhi", "gurugram", "gurgaon", "noida"):
        return "Delhi NCR"
    if lower in ("navi mumbai", "thane", "mumbai"):
        return "Mumbai"
    return clean or "Bengaluru"


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


def _extract_ld_itemlists(html: str) -> list[dict[str, Any]]:
    """Parse JSON-LD ItemList blocks from District HTML pages."""
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    results: list[dict[str, Any]] = []
    for raw in blocks:
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("@type") == "ItemList":
            results.extend(obj.get("itemListElement") or [])
    return results


# First match wins. Whole words only, so "Brunch" is not a run and "Playlist" is not a play.
_EVENT_KINDS: tuple[tuple[str, str, str], ...] = (
    (
        "SPORTS",
        "Combat Sports",
        r"mma|ufc|(kick)?boxing|muay thai|wrestling|fight(s| night)?|contender series",
    ),
    ("SPORTS", "Horse Racing", r"horse rac(e|es|ing)|turf club|derby day"),
    (
        "SPORTS",
        "Live Match",
        r"odi|t20|ipl|isl|cricket|football|tennis|badminton|shuttle\w*|kabaddi|hockey|"
        r"basketball|volleyball|grand prix|fc vs",
    ),
    ("SPORTS", "Run", r"marathon|run|\d+k run"),
    (
        "COMEDY",
        "Live Stage",
        r"comedy|comedian|stand-?up|theatrical|theatre|play|improv|poetry|symphony",
    ),
    # There is no food or nightlife section, so these stay under Concerts with an honest label.
    ("CONCERTS", "Food & Drink", r"feast|brunch|breakfast|dinner|lunch"),
    ("CONCERTS", "New Year Party", r"nye|new year('s)?"),
)


def _infer_event_domain(title: str) -> tuple[str, str]:
    """Pick the section and label for a District event, which only gives us its title."""
    text = title.lower().replace("\u2019", "'")
    for domain, category, pattern in _EVENT_KINDS:
        if re.search(rf"\b(?:{pattern})\b", text):
            return domain, category
    return "CONCERTS", "Live Event"


def parse_district_movies_html(html: str, now: datetime) -> list[dict[str, Any]]:
    """Convert live district.in/movies JSON-LD items into 30-day multi-theater show specs."""
    items = _extract_ld_itemlists(html)
    # Schedule starting today in IST (+05:30)
    today_ist = (now.astimezone(timezone(IST_OFFSET))).date()
    show_specs: list[dict[str, Any]] = []
    daily_times = ["10:15", "14:30", "19:45"]

    seen_titles: set[str] = set()
    for entry in items[:8]:
        title = str(entry.get("name") or "").strip()
        if not title or title.lower() in seen_titles:
            continue
        seen_titles.add(title.lower())
        base_slug = _slugify(title)

        for scr_idx, (city, venue, total_seats, per_row, amenity_tag) in enumerate(
            LIVE_MOVIE_SCREENS
        ):
            is_imax = "IMAX" in venue
            vip = 95000 if is_imax else 65000
            prem = 52000 if is_imax else 36000
            std = 28000 if is_imax else 22000
            langs_prefix = _movie_languages_for_title(title)
            format_tag = f"{langs_prefix} · {amenity_tag}"
            for day_offset in range(14):
                day_str = (today_ist + timedelta(days=day_offset)).strftime("%Y-%m-%d")
                for slot_idx, hhmm in enumerate(daily_times):
                    show_specs.append(
                        {
                            "slug": f"live-mv-{base_slug}-{scr_idx}-d{day_offset:02d}-s{slot_idx}",
                            "domain": "MOVIES",
                            "title": title,
                            "category": "Feature Film",
                            "city": city,
                            "venue": venue,
                            "format_tag": format_tag,
                            "starts_at": f"{day_str}T{hhmm}:00+05:30",
                            "description": f"Live theatrical release synced from District: {title}.",
                            "vip_paise": vip,
                            "premium_paise": prem,
                            "standard_paise": std,
                            "total_seats": total_seats,
                            "seats_per_row": per_row,
                            "waiting_room_enabled": False,
                            "waiting_room_capacity": 40,
                        }
                    )
    return show_specs


def parse_district_events_html(html: str, now: datetime) -> list[dict[str, Any]]:
    """Convert live district.in/events JSON-LD Event entries into show specs."""
    items = _extract_ld_itemlists(html)
    event_specs: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    for entry in items:
        ev = entry.get("item") if isinstance(entry.get("item"), dict) else entry
        if not isinstance(ev, dict):
            continue
        title = str(ev.get("name") or "").strip()
        url = str(ev.get("url") or "")
        if not title:
            continue
        start_raw = ev.get("startDate")
        if not start_raw:
            continue
        try:
            start_dt = datetime.fromisoformat(str(start_raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)

        loc = ev.get("location") or {}
        venue_name = str(loc.get("name") or "City Arena").strip()
        addr = loc.get("address") or {}
        city = _normalize_city(str(addr.get("addressLocality") or "Bengaluru"))
        full_venue = venue_name if city.lower() in venue_name.lower() else f"{venue_name} · {city}"

        domain, category = _infer_event_domain(title)
        raw_price = str((ev.get("offers") or {}).get("price") or "").strip()
        try:
            base_inr = max(199, int(float(raw_price)))
            price_known = True
        except ValueError:
            base_inr = 499
            price_known = False
        standard_paise = base_inr * 100
        premium_paise = int(standard_paise * 1.8)
        vip_paise = int(standard_paise * 3.0)

        slug = f"{LIVE_EVENT_SLUG_PREFIX}{_slugify(url.split('/')[-1] or title)}"[:120]
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)

        seats = 192 if domain == "SPORTS" else (140 if domain == "CONCERTS" else 90)
        per_row = 16 if domain == "SPORTS" else (14 if domain == "CONCERTS" else 10)

        event_specs.append(
            {
                "slug": slug,
                "domain": domain,
                "title": title[:200],
                "category": category,
                "city": city,
                "venue": full_venue[:200],
                "format_tag": "Live Experience · M-Ticket",
                "starts_at": start_dt.isoformat(),
                "description": f"{LIVE_EVENT_DESCRIPTION_PREFIX} ({city}).",
                "price_known": price_known,
                "vip_paise": vip_paise,
                "premium_paise": premium_paise,
                "standard_paise": standard_paise,
                "total_seats": seats,
                "seats_per_row": per_row,
                "waiting_room_enabled": domain == "SPORTS",
                "waiting_room_capacity": 60,
            }
        )
    return event_specs


# Politeness towards District: never read it twice within MIN_GAP, and after a failed read wait
# FIRST_PAUSE, doubling up to MAX_PAUSE while it keeps failing.
DISTRICT_MIN_GAP = 300.0
DISTRICT_FIRST_PAUSE = 1800.0
DISTRICT_MAX_PAUSE = 6 * 3600.0
_next_district_read = 0.0
_district_failures = 0


def _note_district_read(ok: bool) -> None:
    global _next_district_read, _district_failures
    _district_failures = 0 if ok else _district_failures + 1
    wait = DISTRICT_MIN_GAP
    if not ok:
        wait = min(DISTRICT_FIRST_PAUSE * 2 ** (_district_failures - 1), DISTRICT_MAX_PAUSE)
        logger.warning("District events sync paused for %.0f minutes after a failed read", wait / 60)
    _next_district_read = time.monotonic() + wait


async def _fetch_live_district_items(
    now: datetime, existing_movie_titles: set[str]
) -> tuple[list[dict[str, Any]], int]:
    """Fetch public District web listings and convert unseen titles/events."""
    urls = (
        "https://www.district.in/movies",
        "https://www.district.in/events",
    )
    discovered: list[dict[str, Any]] = []
    live_titles_count = 0
    if time.monotonic() < _next_district_read:
        return discovered, live_titles_count

    ok = False
    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as client:
            responses = await asyncio.gather(*(client.get(u) for u in urls), return_exceptions=True)

        ok = all(isinstance(r, httpx.Response) and r.status_code == 200 for r in responses)
        movies_resp, events_resp = responses[0], responses[1]
        if isinstance(movies_resp, httpx.Response) and movies_resp.status_code == 200:
            live_movies = parse_district_movies_html(movies_resp.text, now)
            unseen_movies = [
                m for m in live_movies if m["title"].strip().lower() not in existing_movie_titles
            ]
            live_titles_count += len({m["title"] for m in live_movies})
            discovered.extend(unseen_movies)

        if isinstance(events_resp, httpx.Response) and events_resp.status_code == 200:
            live_events = parse_district_events_html(events_resp.text, now)
            live_titles_count += len(live_events)
            discovered.extend(live_events)
    except Exception:
        ok = False
        logger.warning("Live District web fetch failed; continuing with synced local feed.")
    _note_district_read(ok)

    return discovered, live_titles_count


async def _load_feed_items(feed_path: Path | None = None) -> tuple[list[dict[str, Any]], str]:
    settings = get_settings()
    if settings.district_feed_url:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(settings.district_feed_url)
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list):
                    return data, settings.district_feed_url
        except Exception:
            logger.warning(
                "Remote DISTRICT_FEED_URL fetch failed; falling back to local District feed."
            )

    path = feed_path or DEFAULT_FEED_PATH
    if not path.exists():
        return [], "none"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return (raw if isinstance(raw, list) else []), str(path.name)


def _as_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def _is_live_district_event(show: Show) -> bool:
    """True only for events ingested from district.in (not feed, admin or partner shows)."""
    return (
        show.external_source is None
        and show.slug.startswith(LIVE_EVENT_SLUG_PREFIX)
        and show.description.startswith(LIVE_EVENT_DESCRIPTION_PREFIX)
    )


def _system_audit(show: Show, event_type: str, actor: str, detail: str) -> AuditLog:
    return AuditLog(
        show_id=show.id,
        booking_id=None,
        event_type=event_type,
        actor=actor,
        actor_role="SYSTEM" if actor == "system" else "ADMIN",
        detail=detail,
    )


async def _follow_district_date(
    session: AsyncSession, show: Show, item: dict[str, Any], actor: str
) -> bool:
    """Move an event to District's date, unless someone has paid for or is holding seats."""
    new_start = _as_utc(datetime.fromisoformat(str(item["starts_at"])))
    old_start = _as_utc(show.starts_at)
    if new_start == old_start:
        return False

    paid = await session.scalar(
        select(func.count())
        .select_from(Booking)
        .where(
            Booking.show_id == show.id,
            or_(
                Booking.status == BookingStatus.CONFIRMED.value,
                Booking.payment_status.in_(
                    [PaymentStatus.PAID.value, PaymentStatus.PROCESSING.value]
                ),
            ),
        )
    )
    if paid:
        detail = (
            f"District moved '{show.title}' from {old_start.isoformat()} to "
            f"{new_start.isoformat()}; date kept because it has paid bookings."
        )
        # The sync runs every minute, so record each distinct change only once.
        already_logged = await session.scalar(
            select(AuditLog.id)
            .where(
                AuditLog.show_id == show.id,
                AuditLog.event_type == "DISTRICT_DATE_CHANGE_KEPT",
                AuditLog.detail == detail,
            )
            .limit(1)
        )
        if already_logged is None:
            session.add(_system_audit(show, "DISTRICT_DATE_CHANGE_KEPT", actor, detail))
        return False

    held = await session.scalar(
        select(func.count())
        .select_from(Seat)
        .where(Seat.show_id == show.id, Seat.status == SeatStatus.HELD.value)
    )
    if held:
        return False  # A checkout is in progress; the next sync tries again.

    show.starts_at = new_start
    session.add(
        _system_audit(
            show,
            "DISTRICT_DATE_UPDATED",
            actor,
            f"'{show.title}' moved from {old_start.isoformat()} to {new_start.isoformat()}.",
        )
    )
    return True


async def _follow_district_prices(
    session: AsyncSession, show: Show, item: dict[str, Any], actor: str
) -> bool:
    """Re-price AVAILABLE seats only; held and booked seats keep their price."""
    if not item.get("price_known"):
        return False

    num_rows = -(-int(item["total_seats"]) // int(item["seats_per_row"]))
    changed_seats = 0
    for row_idx in range(num_rows):
        _, price = _tier_for_row(
            show.domain,
            row_idx,
            num_rows,
            item["vip_paise"],
            item["premium_paise"],
            item["standard_paise"],
        )
        result = await session.execute(
            update(Seat)
            .where(
                Seat.show_id == show.id,
                Seat.row_label == _row_label_for_index(row_idx),
                Seat.status == SeatStatus.AVAILABLE.value,
                Seat.price_paise != price,
            )
            .values(price_paise=price, version=Seat.version + 1)
            .execution_options(synchronize_session=False)
        )
        changed_seats += result.rowcount or 0
    if not changed_seats:
        return False

    session.add(
        _system_audit(
            show,
            "DISTRICT_PRICE_UPDATED",
            actor,
            f"'{show.title}' now from INR {item['standard_paise'] // 100}; "
            f"{changed_seats} available seats re-priced.",
        )
    )
    return True


async def sync_district_catalog(
    session: AsyncSession,
    *,
    feed_items: list[dict[str, Any]] | None = None,
    feed_path: Path | None = None,
    actor: str = "system",
) -> CatalogSyncResult:
    """Idempotently sync shows from District web + local feed and roll past dates forward."""
    now = datetime.now(timezone.utc)
    settings = get_settings()

    if feed_items is not None:
        items, source = list(feed_items), "inline-feed"
    else:
        items, source = await _load_feed_items(feed_path=feed_path)

    live_discovered = 0
    if feed_items is None and feed_path is None and settings.live_district_web_sync:
        existing_movie_titles = {
            t.strip().lower()
            for t in (
                await session.execute(select(Show.title).where(Show.domain == "MOVIES"))
            ).scalars().all()
        }
        live_specs, live_discovered = await _fetch_live_district_items(now, existing_movie_titles)
        if live_specs:
            items.extend(live_specs)
            source = f"{source}+district.in"

    added = 0
    rolled = 0
    updated_meta = 0
    to_insert: list[dict[str, Any]] = []
    queued_slugs: set[str] = set()

    async with write_transaction(session):
        # Partner-connector shows are owned by app/listings and never touched here.
        existing_shows = (
            await session.execute(
                select(Show)
                .where(Show.external_source.is_(None))
                .execution_options(populate_existing=True)
            )
        ).scalars().all()
        by_slug = {s.slug: s for s in existing_shows}

        for item in items:
            slug = str(item["slug"])
            existing = by_slug.get(slug)
            if existing is None:
                if (
                    slug.startswith(LIVE_EVENT_SLUG_PREFIX)
                    and item.get("starts_at")
                    and _as_utc(datetime.fromisoformat(str(item["starts_at"]))) <= now
                ):
                    continue  # Already started on District: nothing to sell.
                if slug not in queued_slugs:
                    to_insert.append(item)
                    queued_slugs.add(slug)
            else:
                changed = False
                for field in ("title", "category", "city", "venue", "format_tag", "description"):
                    if field in item and getattr(existing, field) != item[field]:
                        setattr(existing, field, item[field])
                        changed = True
                if "price_known" in item and _is_live_district_event(existing):
                    changed |= await _follow_district_date(session, existing, item, actor)
                    changed |= await _follow_district_prices(session, existing, item, actor)
                if changed:
                    updated_meta += 1

        # Events saved earlier follow the current section rules, listed today or not.
        for show in existing_shows:
            if _is_live_district_event(show):
                section = _infer_event_domain(show.title)
                if (show.domain, show.category) != section:
                    show.domain, show.category = section
                    updated_meta += 1

        # Also avoid adding a movie title already queued in to_insert twice
        if to_insert:
            added = await bulk_insert_shows(session, to_insert, now)

        # Roll any past showtimes forward without colliding with an already-scheduled slot
        refreshed_shows = list(existing_shows)
        new_slugs = [str(item["slug"]) for item in to_insert]
        for i in range(0, len(new_slugs), 500):
            refreshed_shows += (
                await session.execute(select(Show).where(Show.slug.in_(new_slugs[i : i + 500])))
            ).scalars().all()
        occupied_slots = {
            (
                s.domain,
                s.title,
                s.city,
                s.venue,
                (
                    s.starts_at
                    if s.starts_at.tzinfo is not None
                    else s.starts_at.replace(tzinfo=timezone.utc)
                ),
            )
            for s in refreshed_shows
        }
        ended_already_logged = set(
            (
                await session.execute(
                    select(AuditLog.show_id).where(AuditLog.event_type == "DISTRICT_EVENT_ENDED")
                )
            ).scalars().all()
        )
        for show in refreshed_shows:
            show_dt = show.starts_at
            if show_dt.tzinfo is None:
                show_dt = show_dt.replace(tzinfo=timezone.utc)
            if show_dt < now - timedelta(hours=1):
                if _is_live_district_event(show):
                    # Finished: stays in the past, so it leaves the listings. Never deleted,
                    # so ticket history is intact.
                    if show.id not in ended_already_logged:
                        session.add(
                            _system_audit(
                                show,
                                "DISTRICT_EVENT_ENDED",
                                actor,
                                f"'{show.title}' started {show_dt.isoformat()}; "
                                "removed from upcoming listings.",
                            )
                        )
                    continue
                old_key = (show.domain, show.title, show.city, show.venue, show_dt)
                occupied_slots.discard(old_key)
                while show_dt < now + timedelta(hours=2) or (
                    (show.domain, show.title, show.city, show.venue, show_dt) in occupied_slots
                ):
                    show_dt += timedelta(days=1)
                occupied_slots.add((show.domain, show.title, show.city, show.venue, show_dt))
                show.starts_at = show_dt
                rolled += 1

        if added > 0 or rolled > 0 or updated_meta > 0:
            session.add(
                AuditLog(
                    show_id=None,
                    booking_id=None,
                    event_type="CATALOG_AUTO_SYNCED",
                    actor=actor,
                    actor_role="SYSTEM" if actor == "system" else "ADMIN",
                    detail=(
                        f"Synced District catalog ({source}): "
                        f"{added} added, {rolled} rolled forward, {updated_meta} updated."
                    ),
                )
            )

    if added or rolled or updated_meta:
        publish("shows")
    _LAST_SYNC_STATE.update(
        {
            "last_synced_at": now.isoformat(),
            "source": source,
            "added_shows": added,
            "rolled_forward_shows": rolled,
            "updated_metadata": updated_meta,
            "live_items_discovered": live_discovered,
        }
    )

    return CatalogSyncResult(
        added_shows=added,
        rolled_forward_shows=rolled,
        updated_metadata=updated_meta,
        source=source,
        live_items_discovered=live_discovered,
    )


async def run_catalog_sync_loop(interval_seconds: float, stop_event: asyncio.Event) -> None:
    """Periodically sync District catalog updates until `stop_event` is set."""
    factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with factory() as session:
                res = await sync_district_catalog(session)
                if res.added_shows or res.rolled_forward_shows or res.updated_metadata:
                    logger.info(
                        "Catalog auto-sync (%s): added=%d rolled=%d updated=%d live=%d",
                        res.source,
                        res.added_shows,
                        res.rolled_forward_shows,
                        res.updated_metadata,
                        res.live_items_discovered,
                    )
        except Exception:
            logger.exception("Error during automatic District catalog sync.")

        wait = interval_seconds * random.uniform(1.0, 1.2)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=wait)
        except asyncio.TimeoutError:
            continue
