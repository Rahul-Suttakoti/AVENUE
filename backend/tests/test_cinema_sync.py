"""Imported cinemas: parsing, seats on first open, placeholder visibility, booking safety."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models import Booking, BookingStatus, PaymentStatus, Seat, Show
from app.services import cinema_sync
from app.services.cinema_sync import (
    IST,
    SOURCE,
    _movie_state,
    _parse_artwork,
    apply_city_sessions,
    ensure_seats,
    parse_movie_page,
    refresh_placeholder_visibility,
)
from app.services.catalog_sync import sync_district_catalog

CITY = "Bengaluru"


def _today_at(minutes_from_now: int) -> datetime:
    """A start later today in India, or just before midnight when the test runs late."""
    now = datetime.now(IST).replace(microsecond=0)
    end = now.replace(hour=23, minute=59, second=59)
    return min(now + timedelta(minutes=minutes_from_now), end)


def _page(starts: list[datetime], price: int = 250, capacity: int = 100, movie: str = "77") -> str:
    sessions = [
        {
            "sid": str(i),
            "cid": 500 + i % 3,
            "showDate": s.astimezone(IST).date().isoformat(),
            "showTimeISO": s.isoformat(),
            "lang": "Kannada",
            "scrnFmt": "2D",
            "total": capacity,
            "areas": [{"price": price}, {"price": price + 100}, {"price": price + 300}],
        }
        for i, s in enumerate(starts)
    ]
    cinemas = [
        {
            "entityName": f"Cinema {c}, Bengaluru",
            "sessions": [s for s in sessions if s["cid"] == 500 + c],
        }
        for c in range(3)
    ]
    state = {
        "mdpV2MovieData": {movie: {"movie": {"name": "Test  Film", "duration_as_string": "2h"}}},
        "movieSessions": {"a": {"arrangedSessions": cinemas}},
    }
    data = {"props": {"pageProps": {"data": {"serverState": state}}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


async def _apply(factory, starts: list[datetime], **kwargs) -> dict[str, int]:
    async with factory() as session:
        return await apply_city_sessions(
            session, CITY, {"77": parse_movie_page(_page(starts, **kwargs))}
        )


async def _imported(session) -> list[Show]:
    stmt = select(Show).where(Show.external_source == SOURCE).order_by(Show.external_id)
    return list((await session.execute(stmt)).scalars().all())


def test_parse_reads_cinema_time_price_and_rejects_unknown_pages() -> None:
    start = _today_at(120)
    (item,) = parse_movie_page(_page([start]))
    assert (item.title, item.venue) == ("Test Film", "Cinema 0, Bengaluru")
    assert item.format_tag == "Kannada · 2D · 2h"
    assert item.starts_at == start
    assert (item.standard_paise, item.premium_paise, item.vip_paise) == (25000, 35000, 55000)
    state = _movie_state(_page([start]))
    movie = state["mdpV2MovieData"]["77"]["movie"]
    movie |= {"poster": "https://cdn.district.in/p.jpg", "horizontal_poster": "https://evil.example/x"}
    assert _parse_artwork(state) == {"test film": {"vertical": "https://cdn.district.in/p.jpg"}}
    with pytest.raises(ValueError):
        parse_movie_page("<html>blocked</html>")


@pytest.mark.asyncio
async def test_seats_are_created_once_on_first_open(client: AsyncClient, test_env) -> None:
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    assert (await _apply(test_env, [start]))["added"] == 1
    assert (await _apply(test_env, [start]))["added"] == 0
    async with test_env() as session:
        show_id = (await _imported(session))[0].id
        assert await session.scalar(select(func.count(Seat.id)).where(Seat.show_id == show_id)) == 0

    listed = next(s for s in (await client.get("/api/shows")).json() if s["id"] == show_id)
    assert (listed["min_price_paise"], listed["available_count"], listed["total_count"]) == (25000, 100, 100)

    async def open_it() -> None:
        async with test_env() as session:
            await ensure_seats(session, show_id)

    await asyncio.gather(open_it(), open_it(), open_it())
    seat_map = (await client.get(f"/api/shows/{show_id}/seats?bypass_cache=true")).json()
    assert len(seat_map["seats"]) == 100
    assert seat_map["show"]["min_price_paise"] == 25000


@pytest.mark.asyncio
async def test_withdrawn_showtime_leaves_but_booked_one_stays(test_env) -> None:
    now = datetime.now(IST)
    if now.hour >= 22:
        pytest.skip("needs a later showtime on the same day")
    starts = [_today_at(60), _today_at(70), _today_at(80)]
    await _apply(test_env, starts)
    async with test_env() as session:
        shows = await _imported(session)
        booked_id, gone_id = shows[1].id, shows[2].id
        session.add(
            Booking(
                show_id=booked_id,
                user_id="rahul",
                status=BookingStatus.CONFIRMED.value,
                total_paise=25000,
                held_until=datetime.now(timezone.utc),
                payment_status=PaymentStatus.PAID.value,
            )
        )
        await session.commit()
    assert (await _apply(test_env, starts[:1]))["withdrawn"] == 1
    async with test_env() as session:
        status = {s.id: s.external_status for s in await _imported(session)}
    assert (status[booked_id], status[gone_id]) == ("ACTIVE", "REMOVED")


@pytest.mark.asyncio
async def test_placeholders_hide_only_on_covered_days_and_come_back(test_env) -> None:
    today, later = _today_at(30), datetime.now(IST) + timedelta(days=3)
    base = {
        "domain": "MOVIES", "title": "Made Up", "category": "Feature Film", "city": CITY,
        "venue": "PVR IMAX", "format_tag": "Hindi", "total_seats": 40, "vip_paise": 3,
        "premium_paise": 2, "standard_paise": 1,
    }
    items = [
        {**base, "slug": "made-up-today", "starts_at": today.isoformat()},
        {**base, "slug": "made-up-later", "starts_at": later.isoformat()},
        {**base, "slug": "same-film-today", "title": "Test Film", "starts_at": today.isoformat()},
    ]

    async def status(slug: str) -> str | None:
        async with test_env() as session:
            return await session.scalar(select(Show.external_status).where(Show.slug == slug))

    async with test_env() as session:
        await sync_district_catalog(session, feed_items=items)
    # One real film today: only that film's placeholder goes.
    await _apply(test_env, [today])
    async with test_env() as session:
        await refresh_placeholder_visibility(session, CITY)
    assert await status("made-up-today") is None
    assert await status("same-film-today") == "REMOVED"

    # A full programme today: every placeholder today goes, later days stay.
    (real,) = parse_movie_page(_page([today]))
    programme = {
        str(i): [replace(real, external_id=f"9:{i}:x", movie_id=str(i), title=f"Film {i}")]
        for i in range(20)
    }
    async with test_env() as session:
        await apply_city_sessions(session, CITY, programme)
        await refresh_placeholder_visibility(session, CITY)
    assert await status("made-up-today") == "REMOVED"
    assert await status("made-up-later") is None

    async with test_env() as session:
        for show in await _imported(session):
            show.external_status = "REMOVED"
        await session.commit()
        await refresh_placeholder_visibility(session, CITY)
    assert await status("made-up-today") is None


@pytest.mark.asyncio
async def test_other_cities_are_read_once_a_day_after_the_main_ones(test_env, monkeypatch) -> None:
    settings = cinema_sync.get_settings()
    monkeypatch.setattr(settings, "cinema_sync_cities", "Pune")
    monkeypatch.setattr(settings, "cinema_sync_all_cities", False)
    assert cinema_sync.other_cities() == []
    monkeypatch.setattr(settings, "cinema_sync_all_cities", True)
    others = cinema_sync.other_cities()
    assert "Surat" in others and "Pune" not in others

    noon = datetime(2030, 1, 5, 6, 30, tzinfo=timezone.utc)

    def due(city: str, hours: float) -> bool:
        return cinema_sync._needs_fetch(noon - timedelta(hours=hours), city, noon)

    monkeypatch.setattr(cinema_sync, "_viewed", {})
    assert due("Pune", 5) and not due("Surat", 7)
    assert due("Surat", 14)  # last read yesterday
    monkeypatch.setattr(cinema_sync, "_viewed", {"Surat": noon})
    assert due("Surat", 7) and not due("Surat", 5)

    # A city with nothing on sale is remembered too, so a restart does not read it again.
    monkeypatch.setattr(cinema_sync, "_viewed", {})
    monkeypatch.setattr(cinema_sync, "other_cities", lambda: ["Surat"])
    assert await cinema_sync._next_due_city({}) == "Pune"
    async with test_env() as session:
        await cinema_sync._note_city_read(session, "Pune")
    assert await cinema_sync._next_due_city({}, others=False) is None
    assert await cinema_sync._next_due_city({}) == "Surat"
