"""Production-mode safety checks: secrets, OAuth fallback, reset codes, demo accounts."""

from __future__ import annotations

import os

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import select

from app.config import Settings, get_settings
from app.main import app
from app.models import User

STRONG = "x" * 40


def test_production_rejects_default_secrets():
    with pytest.raises(ValidationError):
        Settings(environment="production", _env_file=None)


def test_production_accepts_strong_secrets_and_normalizes_postgres_url():
    s = Settings(
        environment="production",
        jwt_secret_key=STRONG,
        webhook_secret=STRONG,
        listings_webhook_secret=STRONG,
        database_url="postgres://u:p@host:5432/db",
        _env_file=None,
    )
    assert s.database_url == "postgresql+asyncpg://u:p@host:5432/db"
    assert s.seed_demo_users is False


@pytest_asyncio.fixture()
async def prod_client(test_env):
    os.environ.update(
        ENVIRONMENT="production",
        JWT_SECRET_KEY=STRONG,
        WEBHOOK_SECRET=STRONG,
        LISTINGS_WEBHOOK_SECRET=STRONG,
    )
    get_settings.cache_clear()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        for key in ("ENVIRONMENT", "JWT_SECRET_KEY", "WEBHOOK_SECRET", "LISTINGS_WEBHOOK_SECRET"):
            os.environ.pop(key, None)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_local_oauth_consent_disabled_in_production(prod_client):
    start = await prod_client.get("/api/auth/oauth/google/start")
    assert start.status_code == 503


@pytest.mark.asyncio
async def test_sign_in_options_all_shown_in_development(client):
    res = await client.get("/api/auth/options")
    assert res.json() == {"google": True, "password_reset": True}


@pytest.mark.asyncio
async def test_sign_in_options_hide_unconfigured_features_in_production(prod_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    monkeypatch.setattr(get_settings(), "google_client_secret", None)
    res = await prod_client.get("/api/auth/options")
    assert res.json() == {"google": False, "password_reset": False}

    monkeypatch.setattr(get_settings(), "google_client_id", "id")
    assert (await prod_client.get("/api/auth/options")).json()["google"] is False
    monkeypatch.setattr(get_settings(), "google_client_secret", "secret")
    assert (await prod_client.get("/api/auth/options")).json()["google"] is True


@pytest.mark.asyncio
async def test_oauth_callback_cannot_impersonate_in_production(prod_client):
    from app.api.auth import _create_oauth_state

    state = _create_oauth_state("google")
    res = await prod_client.post(
        "/api/auth/oauth/google/callback",
        json={"state": state, "email": "anyone@example.com", "display_name": "Mallory"},
    )
    assert res.status_code == 503


@pytest.mark.asyncio
async def test_reset_code_not_returned_in_production(prod_client):
    res = await prod_client.post("/api/auth/forgot-password", json={"username": "rahul"})
    assert res.status_code == 200
    assert res.json().get("dev_reset_code") is None


@pytest.mark.asyncio
async def test_production_seeds_only_configured_admin(tmp_path):
    from app.database import Base, get_session_factory, reset_engine_for_tests
    from app.seed import seed_initial_data

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'prod.db'}"
    os.environ.update(
        DATABASE_URL=db_url,
        ENVIRONMENT="production",
        JWT_SECRET_KEY=STRONG,
        WEBHOOK_SECRET=STRONG,
        LISTINGS_WEBHOOK_SECRET=STRONG,
        ADMIN_PASSWORD="a-very-long-admin-password",
        LIVE_DISTRICT_WEB_SYNC="false",
    )
    get_settings.cache_clear()
    try:
        engine = await reset_engine_for_tests(db_url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with get_session_factory()() as session:
            await seed_initial_data(session)
            names = (await session.execute(select(User.username))).scalars().all()
        assert names == ["admin"]
        await engine.dispose()
    finally:
        for key in ("ENVIRONMENT", "JWT_SECRET_KEY", "WEBHOOK_SECRET", "LISTINGS_WEBHOOK_SECRET", "ADMIN_PASSWORD"):
            os.environ.pop(key, None)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_github_oauth_removed(prod_client):
    assert (await prod_client.get("/api/auth/oauth/github/start")).status_code == 404
    res = await prod_client.post("/api/auth/oauth/github/callback", json={"state": "x", "email": "a@b.c"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_load_test_header_does_not_bypass_rate_limit_in_production(prod_client, monkeypatch):
    os.environ.update(RATE_LIMIT_ENABLED="true", RATE_LIMIT_REQUESTS="2", RATE_LIMIT_WINDOW_SECONDS="60")
    get_settings.cache_clear()
    try:
        headers = {"X-Load-Test-Bypass": "true"}
        codes = [(await prod_client.get("/api/shows", headers=headers)).status_code for _ in range(4)]
        assert 429 in codes
    finally:
        for key in ("RATE_LIMIT_REQUESTS", "RATE_LIMIT_WINDOW_SECONDS"):
            os.environ.pop(key, None)
        os.environ["RATE_LIMIT_ENABLED"] = "false"
        get_settings.cache_clear()
