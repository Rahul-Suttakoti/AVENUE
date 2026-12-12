"""Partner listings connector: pull upsert/remove, webhooks, push, admin status, legacy DB upgrade."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.listings.registry import set_provider_override
from app.listings.sample import DEFAULT_FIXTURE, SampleListingsProvider, sign_payload
from app.listings.schema import ensure_listing_columns
from app.models import Seat, SeatStatus, Show, UserRole
from tests.conftest import make_auth_headers

SECRET = "test-listings-secret"


async def _login(client: AsyncClient, username: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture()
def provider(tmp_path: Path):
    fixture = tmp_path / "listings.json"
    shutil.copy(DEFAULT_FIXTURE, fixture)
    p = SampleListingsProvider(
        fixture_path=fixture, outbox_path=tmp_path / "outbox.json", webhook_secret=SECRET
    )
    set_provider_override(p)
    yield p
    set_provider_override(None)


def _edit_fixture(p: SampleListingsProvider, fn) -> None:
    data = json.loads(p.fixture_path.read_text("utf-8"))
    fn(data)
    p.fixture_path.write_text(json.dumps(data), "utf-8")


async def _partner_shows(factory) -> dict[str, Show]:
    async with factory() as session:
        rows = (await session.execute(select(Show).where(Show.external_source == "sample"))).scalars().all()
        return {s.external_id: s for s in rows}


@pytest.mark.asyncio
async def test_pull_creates_updates_and_removes(client: AsyncClient, test_env, provider) -> None:
    admin = await _login(client, "admin", "admin123")

    # Status requires ADMIN
    customer = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    assert (await client.get("/api/admin/listings/status", headers=customer)).status_code == 403

    first = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert first["pull"]["status"] == "SUCCESS"
    assert first["pull"]["created"] == 7
    shows = await _partner_shows(test_env)
    assert len(shows) == 7
    derby = shows["st-4001"]
    assert derby.domain == "SPORTS" and derby.city == "Hyderabad"
    assert derby.external_status == "ACTIVE"

    # Seats were generated at venue capacity with partner prices
    async with test_env() as session:
        seats = (await session.execute(select(Seat).where(Seat.show_id == derby.id))).scalars().all()
    assert len(seats) == 200
    assert {s.price_paise for s in seats} == {199900, 99900, 49900}

    # Idempotent: a second pull with no changes changes nothing
    second = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert (second["pull"]["created"], second["pull"]["updated"], second["pull"]["removed"]) == (0, 0, 0)

    # Partner edits: rename an event, reprice one showtime, drop another
    def mutate(data):
        data["events"][1]["title"] = "The Last Signal (Director's Cut)"
        for st in data["showtimes"]:
            if st["id"] == "st-4001":
                st["standard_paise"] = 59900
        data["showtimes"] = [st for st in data["showtimes"] if st["id"] != "st-3001"]

    _edit_fixture(provider, mutate)
    third = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert third["pull"]["removed"] == 1
    assert third["pull"]["updated"] == 4  # 3 renamed showtimes + 1 repriced

    shows = await _partner_shows(test_env)
    assert shows["st-2001"].title == "The Last Signal (Director's Cut)"
    assert shows["st-3001"].external_status == "REMOVED"

    # Removed shows disappear from listings and refuse holds
    listed = {s["id"] for s in (await client.get("/api/shows")).json()}
    assert shows["st-3001"].id not in listed
    assert shows["st-4001"].id in listed
    seat_id = (await client.get(f"/api/shows/{shows['st-3001'].id}/seats")).json()["seats"][0]["id"]
    hold = await client.post(
        "/api/bookings/hold", headers=customer, json={"show_id": shows["st-3001"].id, "seat_ids": [seat_id]}
    )
    assert hold.status_code == 410

    # Partner shows are labelled in the public listing
    derby_out = next(s for s in (await client.get("/api/shows")).json() if s["id"] == shows["st-4001"].id)
    assert derby_out["external_source"] == "sample"
    assert derby_out["min_price_paise"] == 59900

    status = (await client.get("/api/admin/listings/status", headers=admin)).json()
    assert status["active_shows"] == 6 and status["removed_shows"] == 1
    assert status["last_pull"]["status"] == "SUCCESS"
    assert len(status["recent_runs"]) >= 3


@pytest.mark.asyncio
async def test_repricing_spares_held_seats(client: AsyncClient, test_env, provider) -> None:
    admin = await _login(client, "admin", "admin123")
    await client.post("/api/admin/listings/sync", headers=admin)
    show = (await _partner_shows(test_env))["st-1001"]
    customer = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    seats = (await client.get(f"/api/shows/{show.id}/seats")).json()["seats"]
    vip = next(s for s in seats if s["tier"] == "VIP")
    assert (await client.post(
        "/api/bookings/hold", headers=customer, json={"show_id": show.id, "seat_ids": [vip["id"]]}
    )).status_code == 201

    def mutate(data):
        for st in data["showtimes"]:
            if st["id"] == "st-1001":
                st["vip_paise"] = 299900

    _edit_fixture(provider, mutate)
    await client.post("/api/admin/listings/sync", headers=admin)
    async with test_env() as session:
        rows = (await session.execute(
            select(Seat).where(Seat.show_id == show.id, Seat.tier == "VIP")
        )).scalars().all()
    held = next(s for s in rows if s.id == vip["id"])
    assert held.price_paise == 249900
    assert all(s.price_paise == 299900 for s in rows if s.status == SeatStatus.AVAILABLE.value)


@pytest.mark.asyncio
async def test_webhook_signed_upsert_and_remove(client: AsyncClient, test_env, provider) -> None:
    admin = await _login(client, "admin", "admin123")
    await client.post("/api/admin/listings/sync", headers=admin)

    body = json.dumps({
        "changes": [
            {
                "type": "showtime.created",
                "showtime": {
                    "id": "st-2004", "event_id": "e-last-signal", "venue_id": "v-harbour",
                    "day_offset": 3, "time": "20:00",
                    "vip_paise": 52000, "premium_paise": 38000, "standard_paise": 24000,
                },
            },
            {"type": "showtime.removed", "showtime_id": "st-2002"},
        ]
    }).encode()

    bad = await client.post(
        "/api/webhooks/listings/sample", content=body, headers={"X-Listings-Signature": "sha256=nope"}
    )
    assert bad.status_code == 401

    ok = await client.post(
        "/api/webhooks/listings/sample",
        content=body,
        headers={"X-Listings-Signature": sign_payload(SECRET, body), "Content-Type": "application/json"},
    )
    assert ok.status_code == 200, ok.text
    run = ok.json()["run"]
    assert (run["created"], run["removed"]) == (1, 1)

    shows = await _partner_shows(test_env)
    assert shows["st-2004"].venue.startswith("Harbourline Screens")
    assert shows["st-2002"].external_status == "REMOVED"

    unknown = await client.post("/api/webhooks/listings/other", content=body)
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_push_sends_only_admin_published_and_changed(client: AsyncClient, test_env, provider) -> None:
    admin = await _login(client, "admin", "admin123")
    created = await client.post(
        "/api/admin/shows",
        headers=admin,
        json={
            "domain": "COMEDY", "title": "AVENUE Originals: Late Laughs", "category": "Stand-up",
            "city": "Pune", "venue": "AVENUE Studio · Koregaon Park, Pune",
            "format_tag": "English · 1h", "description": "House show.",
            "starts_in_hours": 48, "vip_price_paise": 99900, "premium_price_paise": 69900,
            "standard_price_paise": 39900, "total_seats": 40,
        },
    )
    assert created.status_code == 201, created.text
    show_id = created.json()["id"]

    first = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert first["push"]["pushed"] == 1
    outbox = json.loads(provider.outbox_path.read_text("utf-8"))["listings"]
    assert list(outbox) == [f"sample-avenue-{show_id}"]
    assert outbox[f"sample-avenue-{show_id}"]["available_seats"] == 40

    # Nothing changed: nothing re-sent
    second = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert second["push"]["pushed"] == 0

    # Availability changes: re-sent
    customer = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    seat_id = (await client.get(f"/api/shows/{show_id}/seats")).json()["seats"][0]["id"]
    await client.post("/api/bookings/hold", headers=customer, json={"show_id": show_id, "seat_ids": [seat_id]})
    third = (await client.post("/api/admin/listings/sync", headers=admin)).json()
    assert third["push"]["pushed"] == 1
    outbox = json.loads(provider.outbox_path.read_text("utf-8"))["listings"]
    assert outbox[f"sample-avenue-{show_id}"]["available_seats"] == 39


@pytest.mark.asyncio
async def test_legacy_database_gets_partner_columns(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE shows (id INTEGER PRIMARY KEY, slug VARCHAR(120))"))
    added = await ensure_listing_columns(engine)
    assert set(added) == {"external_source", "external_id", "external_status", "external_synced_at"}
    assert await ensure_listing_columns(engine) == []
    await engine.dispose()
