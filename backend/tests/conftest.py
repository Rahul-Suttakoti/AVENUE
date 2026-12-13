"""Pytest fixtures providing isolated temporary database, ASGI client, and JWT helpers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import create_access_token  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import Base, get_session_factory, reset_engine_for_tests  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User, UserRole  # noqa: E402
from app.redis_service import get_redis_service  # noqa: E402
from app.seed import seed_initial_data  # noqa: E402
from app.services import cinema_sync  # noqa: E402


def make_auth_headers(username: str, role: str = UserRole.CUSTOMER.value) -> dict[str, str]:
    """Mint a valid Bearer JWT header for test users."""
    dummy = User(id=1, username=username, display_name=username, password_hash="", role=role)
    token, _ = create_access_token(dummy)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture()
async def test_env(tmp_path: Path):
    """Initialize a fresh database per test without relying on external services."""
    db_file = tmp_path / "test_seat_booking.db"
    db_url = os.environ.get("TEST_DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    os.environ["DATABASE_URL"] = db_url
    os.environ["RATE_LIMIT_ENABLED"] = "false"
    os.environ["RUN_EMBEDDED_SWEEPER"] = "false"
    os.environ["LIVE_DISTRICT_WEB_SYNC"] = "false"
    get_settings.cache_clear()
    cinema_sync._reads = None  # remembered from the previous test's database

    engine = await reset_engine_for_tests(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    factory = get_session_factory()
    async with factory() as session:
        await seed_initial_data(session)

    redis = get_redis_service()
    for show_id in (1, 2, 3):
        await redis.invalidate_seat_map(show_id)

    yield factory

    await engine.dispose()
    get_settings.cache_clear()


@pytest_asyncio.fixture()
async def client(test_env) -> AsyncClient:
    """Async HTTP client bound directly to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
