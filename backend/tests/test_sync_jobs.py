"""The outside timer's sync endpoint, and posters that survive a restart."""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient

from app.config import get_settings
from app.services import posters, sync_jobs

URL = "/api/internal/sync/run"
TOKEN = "test-sync-token-0123456789abcdef"


@pytest.mark.asyncio
async def test_sync_endpoint_needs_its_token_and_skips_running_jobs(
    client: AsyncClient, monkeypatch
) -> None:
    headers = {"X-Sync-Cron-Token": TOKEN}
    assert (await client.post(URL, headers=headers)).status_code == 404  # no token configured

    monkeypatch.setattr(get_settings(), "sync_cron_token", TOKEN)
    assert (await client.post(URL)).status_code == 401
    assert (await client.post(URL, headers={"X-Sync-Cron-Token": "wrong"})).status_code == 401
    assert (await client.post(URL + "?job=nope", headers=headers)).status_code == 422
    off = await client.post(URL, headers=headers)
    assert off.json() == {"started": [], "already_running": []}  # District reading is off

    monkeypatch.setattr(get_settings(), "live_district_web_sync", True)
    release = asyncio.Event()
    ran: list[str] = []

    def fake(name: str):
        async def job() -> None:
            ran.append(name)
            await release.wait()

        return job

    monkeypatch.setattr(sync_jobs, "_JOBS", {name: fake(name) for name in sync_jobs._JOBS})
    first = await client.post(URL + "?job=events", headers=headers)
    assert first.status_code == 202 and first.json()["started"] == ["events"]
    second = await client.post(URL + "?job=all", headers=headers)
    assert second.json() == {"started": ["posters", "all-cities"], "already_running": ["events"]}
    release.set()
    await asyncio.sleep(0.05)
    again = await client.post(URL + "?job=events", headers=headers)
    assert again.json()["started"] == ["events"]
    await sync_jobs.cancel_all()
    assert ran.count("events") == 2


@pytest.mark.asyncio
async def test_posters_survive_a_restart(test_env, monkeypatch) -> None:
    monkeypatch.setattr(posters, "_posters", None)
    art = {"vertical": "https://cdn.district.in/a.jpg"}
    await posters.remember_posters({"brand new film": art})
    monkeypatch.setattr(posters, "_posters", None)  # a fresh process knows nothing yet
    assert (await posters.get_posters())["brand new film"] == art
    monkeypatch.setattr(posters, "_posters", None)
