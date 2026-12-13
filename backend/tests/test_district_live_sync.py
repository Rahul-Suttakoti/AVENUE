"""Live District events: real dates, date/price changes, expiry, and poster parsing."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.models import AuditLog, Booking, BookingStatus, PaymentStatus, Seat, SeatStatus, Show
from app.services.catalog_sync import (
    _infer_event_domain,
    parse_district_events_html,
    sync_district_catalog,
)
from app.services.posters import parse_posters

SLUG = "live-ev-test-gig"


def _page(start: datetime, price: int, name: str = "Test Gig") -> str:
    event = {
        "@type": "Event",
        "name": name,
        "url": "https://www.district.in/events/test-gig",
        "startDate": start.isoformat(),
        "location": {"name": "Town Hall", "address": {"addressLocality": "Bengaluru"}},
        "offers": {"price": str(price)},
        "image": [
            "https://cdn.district.in/a/event_cover_image_vertical/1.jpg",
            "https://evil.example/x.jpg",
        ],
    }
    block = {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": event}]}
    return f'<script type="application/ld+json">{json.dumps(block)}</script>'


def _items(start: datetime, price: int) -> list[dict]:
    return parse_district_events_html(_page(start, price), datetime.now(timezone.utc))


async def _show(session) -> Show:
    stmt = select(Show).where(Show.slug == SLUG).execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one()


async def _audit_count(session, event_type: str) -> int:
    return await session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.event_type == event_type)
    )


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


@pytest.mark.asyncio
async def test_event_follows_date_and_price_but_not_booked_seats(test_env) -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=5)
    async with test_env() as session:
        await sync_district_catalog(session, feed_items=_items(start, 500))
        show_id = (await _show(session)).id
        booked_id = await session.scalar(
            select(Seat.id).where(Seat.show_id == show_id, Seat.tier == "STANDARD").limit(1)
        )
        await session.commit()
        async with session.begin():
            await session.execute(
                update(Seat).where(Seat.id == booked_id).values(status=SeatStatus.BOOKED.value)
            )

        moved = start + timedelta(days=2)
        res = await sync_district_catalog(session, feed_items=_items(moved, 800))
        assert res.updated_metadata == 1
        assert _utc((await _show(session)).starts_at) == moved
        prices = set(
            (
                await session.execute(
                    select(Seat.price_paise).where(
                        Seat.show_id == show_id,
                        Seat.tier == "STANDARD",
                        Seat.status == SeatStatus.AVAILABLE.value,
                    )
                )
            ).scalars()
        )
        assert prices == {80000}
        booked = await session.scalar(select(Seat.price_paise).where(Seat.id == booked_id))
        assert booked == 50000
        assert await _audit_count(session, "DISTRICT_DATE_UPDATED") == 1
        assert await _audit_count(session, "DISTRICT_PRICE_UPDATED") == 1
        await session.commit()

        again = await sync_district_catalog(session, feed_items=_items(moved, 800))
        assert again.updated_metadata == 0


@pytest.mark.asyncio
async def test_paid_or_held_events_are_not_moved(test_env) -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=5)
    moved = start + timedelta(days=1)
    async with test_env() as session:
        await sync_district_catalog(session, feed_items=_items(start, 500))
        show_id = (await _show(session)).id
        seat_id = await session.scalar(select(Seat.id).where(Seat.show_id == show_id).limit(1))
        await session.commit()

        async with session.begin():
            await session.execute(
                update(Seat).where(Seat.id == seat_id).values(status=SeatStatus.HELD.value)
            )
        await sync_district_catalog(session, feed_items=_items(moved, 500))
        assert _utc((await _show(session)).starts_at) == start
        await session.commit()

        async with session.begin():
            await session.execute(
                update(Seat).where(Seat.id == seat_id).values(status=SeatStatus.BOOKED.value)
            )
            session.add(
                Booking(
                    show_id=show_id,
                    user_id="rahul",
                    status=BookingStatus.CONFIRMED.value,
                    total_paise=50000,
                    held_until=start,
                    payment_status=PaymentStatus.PAID.value,
                )
            )
        for _ in range(2):
            await sync_district_catalog(session, feed_items=_items(moved, 500))
        assert _utc((await _show(session)).starts_at) == start
        assert await _audit_count(session, "DISTRICT_DATE_CHANGE_KEPT") == 1


@pytest.mark.asyncio
async def test_finished_events_leave_listings(client: AsyncClient, test_env) -> None:
    now = datetime.now(timezone.utc)
    past = now - timedelta(hours=5)
    async with test_env() as session:
        # An event that already started is never added with an invented date.
        assert (await sync_district_catalog(session, feed_items=_items(past, 500))).added_shows == 0

        await sync_district_catalog(session, feed_items=_items(now + timedelta(days=1), 500))
        async with session.begin():
            await session.execute(update(Show).where(Show.slug == SLUG).values(starts_at=past))
        for _ in range(2):
            await sync_district_catalog(session, feed_items=[])
        assert _utc((await _show(session)).starts_at) == past
        assert await _audit_count(session, "DISTRICT_EVENT_ENDED") == 1

    assert SLUG not in {s["slug"] for s in (await client.get("/api/shows")).json()}


def test_poster_parsing_only_accepts_district_cdn() -> None:
    page = _page(datetime.now(timezone.utc), 500) + (
        '<img src="https://cdn.district.in/movies-assets/images/cinema/a.jpg" alt="Tom &amp; Co">'
    )
    posters = parse_posters(page)
    assert posters["test gig"] == {
        "vertical": "https://cdn.district.in/a/event_cover_image_vertical/1.jpg"
    }
    assert posters["tom & co"]["vertical"].endswith("/a.jpg")


@pytest.mark.parametrize(
    ("title", "section"),
    [
        ("Elite Contender Series 3", "SPORTS"),
        ("HORSE RACING | BANGALORE TURF CLUB", "SPORTS"),
        ("ISL 2026-27 | Bengaluru FC vs East Bengal FC", "SPORTS"),
        ("Country Christmas Brunch | Byg Brewski", "CONCERTS"),
        ("Melodies of Ilaiyaraaja", "CONCERTS"),
        ("Bollywood Playlist Live", "CONCERTS"),
        ("Sunday Stand-up Special", "COMEDY"),
    ],
)
def test_events_land_in_the_right_section(title: str, section: str) -> None:
    assert _infer_event_domain(title)[0] == section


@pytest.mark.asyncio
async def test_saved_event_moves_to_its_section(test_env) -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=5)
    async with test_env() as session:
        await sync_district_catalog(session, feed_items=_items(start, 500))
        show = await _show(session)
        show.title = "City MMA Fight Night"
        await session.commit()
        await sync_district_catalog(session, feed_items=[])
        assert (await _show(session)).domain == "SPORTS"


@pytest.mark.asyncio
async def test_district_reads_back_off_after_failures(monkeypatch) -> None:
    from app.services import catalog_sync as cs

    calls = []
    status = 429

    class FakeClient:
        def __init__(self, **_kwargs) -> None: ...
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None: ...
        async def get(self, url: str) -> httpx.Response:
            calls.append(url)
            return httpx.Response(status, text="")

    clock = [1000.0]
    monkeypatch.setattr(cs.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(cs.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cs, "_next_district_read", 0.0)
    monkeypatch.setattr(cs, "_district_failures", 0)

    async def read() -> int:
        calls.clear()
        await cs._fetch_live_district_items(datetime.now(timezone.utc), set())
        return len(calls)

    assert await read() == 2
    clock[0] += 1700
    assert await read() == 0  # first pause: 30 minutes
    clock[0] += 200
    assert await read() == 2
    clock[0] += 1900
    assert await read() == 0  # second pause: an hour
    clock[0] += 1800
    status = 200
    assert await read() == 2
    clock[0] += 310
    assert await read() == 2  # recovered
