"""Real cinemas and showtimes for selected cities, read from District's public movie pages.

Only pages robots.txt allows are read (no query strings), one at a time with a pause. Those
pages carry the current day's sessions, so a city's placeholder movie showtimes are hidden
only for days that have real ones, and come back by themselves for other days.

Seats are not created up front: a showtime keeps its capacity and prices in
`cinema_showtimes`, and its seat rows are inserted the first time someone opens it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import DateTime, ForeignKey, Integer, String, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.config import get_settings
from app.database import Base, get_session_factory, is_sqlite_url, write_transaction
from app.models import AuditLog, Booking, Seat, SeatStatus, Show, ShowDomain
from app.services.live import publish
from app.services.posters import CDN_PREFIX, parse_posters, poster_key, remember_posters
from app.seed import _row_label_for_index, _seats_per_row_for_total, _tier_for_row

logger = logging.getLogger(__name__)

SOURCE = "district-cinemas"
ACTIVE = "ACTIVE"
REMOVED = "REMOVED"
PLACEHOLDER_REFRESH_SECONDS = 900.0
IST = timezone(timedelta(hours=5, minutes=30))
BASE_URL = "https://www.district.in"
CITY_SLUGS = {
    "Ahmedabad": "ahmedabad",
    "Bengaluru": "bengaluru",
    "Chandigarh": "chandigarh",
    "Chennai": "chennai",
    "Delhi NCR": "delhi-ncr",
    "Goa": "goa",
    "Hyderabad": "hyderabad",
    "Jaipur": "jaipur",
    "Kolkata": "kolkata",
    "Lucknow": "lucknow",
    "Mumbai": "mumbai",
    "Pune": "pune",
}
# Every other city District lists, biggest first. Delhi's suburbs are part of "Delhi NCR".
OTHER_CITY_SLUGS: dict[str, str] = json.loads(
    (Path(__file__).resolve().parents[1] / "data" / "district_cities.json").read_text(encoding="utf-8")
)
ALL_CITY_SLUGS = {**CITY_SLUGS, **OTHER_CITY_SLUGS}
PAUSE_SECONDS = 0.8
MIN_SEATS, MAX_SEATS = 40, 196
FULL_DAY_TITLES = 15


class DistrictBusy(Exception):
    """District asked us to slow down, or keeps failing: leave every city alone for a while."""


# City -> when someone last loaded its listings.
_viewed: dict[str, datetime] = {}


def note_city_viewed(city: str) -> None:
    if city in ALL_CITY_SLUGS:
        _viewed[city] = datetime.now(timezone.utc)


def _is_being_viewed(city: str, now: datetime) -> bool:
    return city in _viewed and now - _viewed[city] < timedelta(minutes=5)


class CinemaShowtime(Base):
    """Capacity and prices of an imported showtime, used until its seats exist."""

    __tablename__ = "cinema_showtimes"

    show_id: Mapped[int] = mapped_column(
        ForeignKey("shows.id", ondelete="CASCADE"), primary_key=True
    )
    movie_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    total_seats: Mapped[int] = mapped_column(Integer, nullable=False)
    vip_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    premium_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    standard_paise: Mapped[int] = mapped_column(Integer, nullable=False)


class CityRead(Base):
    """When a city's District pages were last read, also when nothing was on sale there."""

    __tablename__ = "district_city_reads"

    city: Mapped[str] = mapped_column(String(80), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


@dataclass
class CinemaSession:
    external_id: str
    movie_id: str
    title: str
    venue: str
    format_tag: str
    starts_at: datetime
    total_seats: int
    vip_paise: int
    premium_paise: int
    standard_paise: int


def configured_cities() -> list[str]:
    wanted = [c.strip() for c in get_settings().cinema_sync_cities.split(",")]
    return [c for c in wanted if c in CITY_SLUGS]


def other_cities() -> list[str]:
    """The once-a-day cities, biggest first. Empty while that import is switched off."""
    settings = get_settings()
    if not (settings.cinema_sync_all_cities and settings.cinema_sync_cities.strip()):
        return []
    main = configured_cities()
    return [c for c in OTHER_CITY_SLUGS if c not in main]


def _free_gb() -> float:
    return shutil.disk_usage(Path.cwd()).free / 1024**3


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _movie_state(html: str) -> dict[str, Any]:
    match = re.search(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        raise ValueError("page has no embedded data")
    try:
        return json.loads(match.group(1))["props"]["pageProps"]["data"]["serverState"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("unexpected page layout") from exc


def parse_movie_page(html: str) -> list[CinemaSession]:
    """Extract every showtime from one District movie page. Raises ValueError if unreadable."""
    return _parse_sessions(_movie_state(html))


def _parse_artwork(state: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Title -> poster URLs, for the one film a movie page is about."""
    for data in (state.get("mdpV2MovieData") or {}).values():
        movie = data.get("movie") or {}
        urls = {"vertical": movie.get("poster"), "horizontal": movie.get("horizontal_poster")}
        urls = {k: u for k, u in urls.items() if isinstance(u, str) and u.startswith(CDN_PREFIX)}
        if movie.get("name") and "vertical" in urls:
            return {poster_key(str(movie["name"])): urls}
    return {}


def _parse_sessions(state: dict[str, Any]) -> list[CinemaSession]:
    try:
        movie_id, movie_data = next(iter(state["mdpV2MovieData"].items()))
        movie = movie_data["movie"]
        title = " ".join(str(movie["name"]).split())
    except (KeyError, TypeError, StopIteration) as exc:
        raise ValueError("unexpected page layout") from exc

    sessions: dict[str, CinemaSession] = {}
    for block in (state.get("movieSessions") or {}).values():
        for cinema in block.get("arrangedSessions") or []:
            for raw in cinema.get("sessions") or []:
                parsed = _parse_session(raw, cinema, str(movie_id), title, movie)
                if parsed is not None:
                    sessions[parsed.external_id] = parsed
    return list(sessions.values())


def _parse_session(
    raw: dict[str, Any], cinema: dict[str, Any], movie_id: str, title: str, movie: dict[str, Any]
) -> CinemaSession | None:
    try:
        prices = sorted({round(float(a["price"]) * 100) for a in raw["areas"] if float(a["price"]) > 0})
        starts_at = datetime.fromisoformat(raw["showTimeISO"]).astimezone(timezone.utc)
        venue = " ".join(str(cinema["entityName"]).split())
        external_id = f"{raw['cid']}:{raw['sid']}:{raw['showDate']}"
        capacity = int(raw.get("total") or 0)
    except (KeyError, TypeError, ValueError):
        return None
    if not prices or not venue:
        return None
    tag = [raw.get("lang"), raw.get("scrnFmt"), movie.get("duration_as_string")]
    return CinemaSession(
        external_id=external_id,
        movie_id=movie_id,
        title=title[:200],
        venue=venue[:200],
        format_tag=" · ".join(str(t) for t in tag if t)[:120],
        starts_at=starts_at,
        total_seats=max(MIN_SEATS, min(MAX_SEATS, capacity)),
        vip_paise=prices[-1],
        premium_paise=prices[len(prices) // 2],
        standard_paise=prices[0],
    )


async def fetch_city(city: str) -> dict[str, list[CinemaSession]]:
    """Read every movie page of a city. Returns sessions per movie that could be read."""
    slug = ALL_CITY_SLUGS[city]
    found: dict[str, list[CinemaSession]] = {}
    async with httpx.AsyncClient(
        timeout=30.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}
    ) as client:
        listing = await client.get(f"{BASE_URL}/movies/{slug}-movie-tickets")
        _raise_if_busy(listing)
        listing.raise_for_status()
        paths = sorted(
            set(re.findall(rf"/movies/[A-Za-z0-9\-]+-in-{re.escape(slug)}-MV\d+", listing.text))
        )
        artwork = parse_posters(listing.text)
        failures = 0
        for path in paths:
            await asyncio.sleep(PAUSE_SECONDS)
            try:
                response = await client.get(BASE_URL + path)
                _raise_if_busy(response)
                response.raise_for_status()
                state = _movie_state(response.text)
                found[path.rsplit("-MV", 1)[1]] = _parse_sessions(state)
                artwork.update(_parse_artwork(state))
                failures = 0
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Could not read %s: %s", path, exc)
                failures += 1
                if failures >= 5:
                    raise DistrictBusy("five pages in a row could not be read") from exc
    await remember_posters(artwork)
    return found


def _raise_if_busy(response: httpx.Response) -> None:
    if response.status_code in (403, 429, 503):
        raise DistrictBusy(f"HTTP {response.status_code}")


def _booked_show_ids():
    return select(Booking.show_id).where(Booking.status.in_(("PENDING", "CONFIRMED")))


async def apply_city_sessions(
    session: AsyncSession, city: str, found: dict[str, list[CinemaSession]]
) -> dict[str, int]:
    """Add, update and withdraw a city's imported showtimes. Booked showtimes never change."""
    now = datetime.now(timezone.utc)
    updated = withdrawn = 0
    async with write_transaction(session):
        rows = (
            await session.execute(
                select(Show, CinemaShowtime)
                .join(CinemaShowtime, CinemaShowtime.show_id == Show.id)
                .where(Show.external_source == SOURCE, Show.city == city)
                .execution_options(populate_existing=True)
            )
        ).all()
        known = {show.external_id: (show, info) for show, info in rows}
        booked = set((await session.execute(_booked_show_ids())).scalars().all())
        # A cinema listed under two neighbouring cities stays with the first one.
        elsewhere: set[str | None] = set()
        listed = {s.external_id for sessions in found.values() for s in sessions}
        unknown = sorted(listed - known.keys())
        for i in range(0, len(unknown), 500):
            elsewhere.update(
                (
                    await session.execute(
                        select(Show.external_id).where(
                            Show.external_source == SOURCE,
                            Show.city != city,
                            Show.external_id.in_(unknown[i : i + 500]),
                        )
                    )
                ).scalars()
            )
        seen: set[str] = set()
        new: list[tuple[Show, CinemaSession]] = []

        for item in (s for sessions in found.values() for s in sessions):
            if item.external_id in seen or item.external_id in elsewhere:
                continue
            seen.add(item.external_id)
            if item.external_id in known:
                show, info = known[item.external_id]
                show.external_synced_at = now
                if show.id in booked:
                    continue
                changed = (
                    show.external_status != ACTIVE
                    or _utc(show.starts_at) != item.starts_at
                    or info.standard_paise != item.standard_paise
                )
                show.external_status = ACTIVE
                show.starts_at = item.starts_at
                info.vip_paise = item.vip_paise
                info.premium_paise = item.premium_paise
                info.standard_paise = item.standard_paise
                updated += changed
            elif item.starts_at > now:
                show = Show(
                    slug=f"district-cinema-{item.external_id.replace(':', '-')}"[:120],
                    domain=ShowDomain.MOVIES.value,
                    title=item.title,
                    category="Feature Film",
                    city=city,
                    venue=item.venue,
                    format_tag=item.format_tag,
                    starts_at=item.starts_at,
                    description="Cinema and showtime as listed on District.",
                    external_source=SOURCE,
                    external_id=item.external_id,
                    external_status=ACTIVE,
                    external_synced_at=now,
                )
                new.append((show, item))
        session.add_all(show for show, _ in new)
        await session.flush()
        session.add_all(
            CinemaShowtime(
                show_id=show.id,
                movie_id=item.movie_id,
                total_seats=item.total_seats,
                vip_paise=item.vip_paise,
                premium_paise=item.premium_paise,
                standard_paise=item.standard_paise,
            )
            for show, item in new
        )
        added = len(new)

        # Gone from a page that was read successfully: withdrawn by the cinema.
        for external_id, (show, info) in known.items():
            if (
                external_id not in seen
                and info.movie_id in found
                and show.external_status == ACTIVE
                and show.id not in booked
                and _utc(show.starts_at) > now + timedelta(minutes=30)
                and _utc(show.starts_at).astimezone(IST).date() <= now.astimezone(IST).date()
            ):
                show.external_status = REMOVED
                withdrawn += 1

        # Clear out old showtimes nobody ever opened (no seats, so no bookings either).
        await session.execute(
            delete(Show)
            .where(
                Show.external_source == SOURCE,
                Show.starts_at < now - timedelta(days=2),
                Show.id.not_in(select(Seat.show_id).where(Seat.show_id == Show.id)),
                Show.id.not_in(select(Booking.show_id)),
            )
            .execution_options(synchronize_session=False)
        )
    if added or updated or withdrawn:
        publish("shows", city=city)
    return {"added": added, "updated": updated, "withdrawn": withdrawn}


async def refresh_placeholder_visibility(session: AsyncSession, city: str) -> int:
    """Hide a city's placeholder movie showtimes on days with real ones; restore the rest.

    Placeholders are AVENUE-native shows (external_source is NULL) that no organizer published.
    They are never deleted, and one with a live booking stays visible. Returns how many rows
    changed.
    """
    real = (
        await session.execute(
            select(Show.starts_at, Show.title).where(
                Show.external_source == SOURCE, Show.external_status == ACTIVE, Show.city == city
            )
        )
    ).all()
    titles_by_day: dict[date, set[str]] = {}
    for starts_at, title in real:
        day = _utc(starts_at).astimezone(IST).date()
        titles_by_day.setdefault(day, set()).add(title.lower())

    def has_real(day: date, title: str) -> bool:
        # A day with a full programme replaces everything. A day with only a few advance
        # screenings replaces just those films, so the others don't vanish from it.
        titles = titles_by_day.get(day, set())
        return len(titles) >= FULL_DAY_TITLES or title.lower() in titles

    placeholders = (
        await session.execute(
            select(Show.id, Show.title, Show.starts_at, Show.external_status).where(
                Show.external_source.is_(None),
                Show.domain == ShowDomain.MOVIES.value,
                Show.city == city,
            )
        )
    ).all()
    keep = set((await session.execute(_booked_show_ids())).scalars().all()) | set(
        (
            await session.execute(
                select(AuditLog.show_id).where(AuditLog.event_type == "ADMIN_SHOW_PUBLISHED")
            )
        ).scalars().all()
    )
    hide: list[int] = []
    restore: list[int] = []
    for show_id, title, starts_at, status in placeholders:
        day = _utc(starts_at).astimezone(IST).date()
        should_hide = has_real(day, title) and show_id not in keep
        if should_hide and status != REMOVED:
            hide.append(show_id)
        elif not should_hide and status == REMOVED:
            restore.append(show_id)
    if hide or restore:
        async with write_transaction(session):
            for ids, status in ((hide, REMOVED), (restore, None)):
                if ids:
                    await session.execute(
                        update(Show)
                        .where(Show.id.in_(ids))
                        .values(external_status=status)
                        .execution_options(synchronize_session=False)
                    )
        publish("shows", city=city)
    return len(hide) + len(restore)


async def ensure_seats(session: AsyncSession, show_id: int) -> None:
    """Create an imported showtime's seats the first time it is opened."""
    info = await session.get(CinemaShowtime, show_id)
    if info is None:
        return
    has_seat = select(Seat.id).where(Seat.show_id == show_id).limit(1)
    if (await session.execute(has_seat)).first() is not None:
        return
    total, vip, premium, standard = (
        info.total_seats,
        info.vip_paise,
        info.premium_paise,
        info.standard_paise,
    )
    async with write_transaction(session):
        # Two people opening it together: the second waits here, then finds the seats.
        await session.execute(select(Show.id).where(Show.id == show_id).with_for_update())
        if (await session.execute(has_seat)).first() is not None:
            return
        width = _seats_per_row_for_total(total)
        num_rows = (total + width - 1) // width
        seats = []
        for index in range(total):
            row, number = index // width, index % width + 1
            tier, price = _tier_for_row("MOVIES", row, num_rows, vip, premium, standard)
            label = _row_label_for_index(row)
            seats.append(
                {
                    "show_id": show_id,
                    "label": f"{label}{number}",
                    "row_label": label,
                    "seat_number": number,
                    "tier": tier,
                    "price_paise": price,
                    "status": SeatStatus.AVAILABLE.value,
                    "version": 1,
                }
            )
        await session.execute(insert(Seat), seats)


async def unopened_stats(session: AsyncSession, show_ids: Any) -> dict[int, tuple[int, int]]:
    """show_id -> (lowest price, capacity) for the imported showtimes among `show_ids`."""
    rows = await session.execute(
        select(
            CinemaShowtime.show_id, CinemaShowtime.standard_paise, CinemaShowtime.total_seats
        ).where(CinemaShowtime.show_id.in_(show_ids))
    )
    return {show_id: (price, total) for show_id, price, total in rows.all()}


# Loaded from the database once, then kept up to date here: only this process reads cities.
_reads: dict[str, datetime] | None = None


async def _last_reads(session: AsyncSession) -> dict[str, datetime]:
    """City -> when it was last read. Stored, so a restart does not read everything again."""
    global _reads
    if _reads is not None:
        return _reads
    synced = await session.execute(
        select(Show.city, func.max(Show.external_synced_at))
        .where(Show.external_source == SOURCE, Show.external_synced_at.is_not(None))
        .group_by(Show.city)
    )
    last = {city: _utc(at) for city, at in synced.all()}
    for city, at in (await session.execute(select(CityRead.city, CityRead.read_at))).all():
        last[city] = max(_utc(at), last.get(city, _utc(at)))
    _reads = last
    return last


async def _note_city_read(session: AsyncSession, city: str) -> None:
    now = datetime.now(timezone.utc)
    async with write_transaction(session):
        await session.merge(CityRead(city=city, read_at=now))
    if _reads is not None:
        _reads[city] = now


def _needs_fetch(last: datetime | None, city: str, now: datetime) -> bool:
    if last is None:
        return True
    local = now.astimezone(IST)
    new_day = last.astimezone(IST).date() < local.date() and (local.hour, local.minute) >= (0, 15)
    settings = get_settings()
    if city not in configured_cities():
        opened = _is_being_viewed(city, now)
        wait = timedelta(hours=settings.cinema_sync_other_open_hours if opened else 24)
        return new_day or now - last >= wait
    wait = timedelta(hours=settings.cinema_sync_interval_hours)
    if _is_being_viewed(city, now):
        wait = min(wait, timedelta(minutes=settings.cinema_sync_active_minutes))
    return new_day or now - last >= wait


async def _next_due_city(not_before: dict[str, datetime], *, others: bool = True) -> str | None:
    """The city to read next: one being browsed, then the main cities, then the others by size."""
    now = datetime.now(timezone.utc)
    names = configured_cities() + (other_cities() if others else [])
    async with get_session_factory()() as session:
        last = await _last_reads(session)
    for city in sorted(names, key=lambda c: not _is_being_viewed(c, now)):
        if now >= not_before.get(city, now) and _needs_fetch(last.get(city), city, now):
            return city
    return None


class _Reader:
    """Shared by the background loop and on-demand runs, so District sees one reader."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.not_before: dict[str, datetime] = {}
        self.paused_until = datetime.min.replace(tzinfo=timezone.utc)
        self.pause = timedelta(minutes=30)
        self.low_disk = False

    def _disk_ok(self) -> bool:
        # Only a local SQLite file grows on this disk; a hosted Postgres does not.
        if not is_sqlite_url(get_settings().database_url):
            return True
        free_gb = _free_gb()
        low = free_gb < get_settings().cinema_sync_min_free_gb
        if low and not self.low_disk:
            logger.warning("Cinema sync stopped: only %.1f GB free on the disk", free_gb)
        self.low_disk = low
        return not low

    async def read_next(self, *, others: bool = True) -> str | None:
        """Read the next due city, or return None when nothing is due or reading is paused."""
        async with self.lock:
            if not self._disk_ok() or datetime.now(timezone.utc) < self.paused_until:
                return None
            city = await _next_due_city(self.not_before, others=others)
            if city is None:
                return None
            self.not_before[city] = datetime.now(timezone.utc) + timedelta(minutes=30)
            try:
                found = await fetch_city(city)
                async with get_session_factory()() as session:
                    result = await apply_city_sessions(session, city, found)
                    await _note_city_read(session, city)
                    await refresh_placeholder_visibility(session, city)
                logger.warning("Cinema sync %s: %d movies, %s", city, len(found), result)
                self.pause = timedelta(minutes=30)
            except DistrictBusy as exc:
                self.paused_until = datetime.now(timezone.utc) + self.pause
                logger.warning("Cinema sync paused for %s: %s", self.pause, exc)
                self.pause = min(self.pause * 2, timedelta(hours=6))
            except Exception:
                logger.exception("Cinema sync failed for %s; will retry", city)
            return city


_reader = _Reader()


async def sync_due_cities(*, others: bool) -> int:
    """Read every city that is due, one after another. Returns how many were read."""
    count = 0
    while await _reader.read_next(others=others):
        count += 1
        await asyncio.sleep(5)
    return count


async def run_cinema_sync_loop(stop_event: asyncio.Event) -> None:
    """Read one city at a time, one page at a time, whenever a city is due."""
    placeholders_due = 0.0
    while not stop_event.is_set():
        city = None
        try:
            city = await _reader.read_next()
        except Exception:
            logger.exception("Cinema sync step failed; will retry")
        # Each city is also refreshed right after it is read. This catches the date changing
        # and newly added placeholders, so it doesn't need to run on every step.
        if time.monotonic() >= placeholders_due:
            placeholders_due = time.monotonic() + PLACEHOLDER_REFRESH_SECONDS
            for name in configured_cities():
                try:
                    async with get_session_factory()() as session:
                        await refresh_placeholder_visibility(session, name)
                except Exception:
                    logger.exception("Could not refresh placeholder showtimes for %s", name)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5 if city else 60)
        except asyncio.TimeoutError:
            pass
