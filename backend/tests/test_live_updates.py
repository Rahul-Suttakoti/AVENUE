"""Live stream messages, city overview counts, and closing sales once a show starts."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.models import Show
from app.services.live import _subscribers, close_all, event_stream, publish
from tests.conftest import make_auth_headers


def _message(frame: str) -> dict:
    return json.loads(frame.split("data: ", 1)[1])


@pytest.mark.asyncio
async def test_hold_is_announced_without_personal_details(client: AsyncClient, test_env) -> None:
    stream = event_stream()
    assert _message(await anext(stream)) == {"type": "hello"}
    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    seat_id = next(s["id"] for s in seats if s["status"] == "AVAILABLE")
    held = await client.post(
        "/api/bookings/hold",
        headers=make_auth_headers("priya"),
        json={"show_id": 1, "seat_ids": [seat_id]},
    )
    assert held.status_code in (200, 201)
    message = _message(await asyncio.wait_for(anext(stream), timeout=1))
    assert message == {"type": "seats", "show_id": 1}

    # The very next read already shows it, with or without the cache.
    after = (await client.get("/api/shows/1/seats")).json()["seats"]
    assert next(s for s in after if s["id"] == seat_id)["status"] == "HELD"
    await stream.aclose()
    assert not _subscribers


@pytest.mark.asyncio
async def test_slow_reader_is_told_to_reload_and_shutdown_ends_streams() -> None:
    stream = event_stream()
    await anext(stream)
    for i in range(500):
        publish("seats", show_id=i)
    publish("shows")
    seen = []
    while not seen or seen[-1]["type"] != "shows":
        seen.append(_message(await anext(stream)))
    assert {"type": "resync"} in seen
    close_all()
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


@pytest.mark.asyncio
async def test_started_show_leaves_listings_and_refuses_holds(
    client: AsyncClient, test_env
) -> None:
    before = (await client.get("/api/shows/overview")).json()
    shows = (await client.get("/api/shows")).json()
    assert before["venues"] == len({s["venue"] for s in shows})
    assert before["experiences"] == len({(s["domain"], s["title"]) for s in shows})
    assert set(before["cities"]) == {s["city"] for s in shows}

    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    async with test_env() as session:
        started = datetime.now(timezone.utc) - timedelta(minutes=1)
        await session.execute(update(Show).where(Show.id == 1).values(starts_at=started))
        await session.commit()

    assert 1 not in {s["id"] for s in (await client.get("/api/shows")).json()}
    by_id = (await client.get("/api/shows?ids=1")).json()
    assert [s["id"] for s in by_id] == [1]
    refused = await client.post(
        "/api/bookings/hold",
        headers=make_auth_headers("priya"),
        json={"show_id": 1, "seat_ids": [seats[-1]["id"]]},
    )
    assert refused.status_code == 410
