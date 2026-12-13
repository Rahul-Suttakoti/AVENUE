"""Connection strings are accepted the way hosts hand them out."""

from __future__ import annotations

import ssl

import pytest
from sqlalchemy.dialects.postgresql.asyncpg import dialect

from app.config import Settings
from app.database import engine_target, get_engine

NEON = "postgresql://avenue_owner:p%40ss@ep-cool-sky-a1b2.us-west-2.aws.neon.tech/neondb"
POOLED = NEON.replace(".us-west-2", "-pooler.us-west-2")
SUFFIX = "?sslmode=require&channel_binding=require"


def _connect_kwargs(raw: str) -> dict:
    """Everything asyncpg.connect() would be called with."""
    url, connect_args = engine_target(Settings(database_url=raw, _env_file=None).database_url)
    _, from_url = dialect().create_connect_args(url)
    return {**from_url, **connect_args}


@pytest.mark.parametrize(
    "raw",
    [
        NEON + SUFFIX,
        f"  {NEON}{SUFFIX}\n",
        f"psql '{NEON}{SUFFIX}'",
        NEON.replace("postgresql://", "postgres://") + SUFFIX + "&options=endpoint%3Dep-cool-sky",
    ],
)
def test_neon_string_works_as_pasted(raw: str) -> None:
    kwargs = _connect_kwargs(raw)
    context = kwargs.pop("ssl")
    assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
    assert kwargs == {
        "host": "ep-cool-sky-a1b2.us-west-2.aws.neon.tech",
        "user": "avenue_owner",
        "password": "p@ss",
        "database": "neondb",
    }


def test_pooled_neon_host_does_not_reuse_prepared_statements() -> None:
    kwargs = _connect_kwargs(POOLED + SUFFIX)
    assert kwargs["statement_cache_size"] == 0
    assert kwargs["prepared_statement_cache_size"] == 0
    name = kwargs["prepared_statement_name_func"]
    assert name() != name()


def test_asyncpg_style_ssl_setting_still_works() -> None:
    kwargs = _connect_kwargs(NEON + "?ssl=require&channel_binding=require")
    assert kwargs["ssl"] == "require" and "channel_binding" not in kwargs


def test_other_databases_are_unchanged() -> None:
    assert _connect_kwargs("postgres://u:p@dpg-abc-a:5432/seat_booking") == {
        "host": "dpg-abc-a", "port": 5432, "user": "u", "password": "p", "database": "seat_booking",
    }
    assert _connect_kwargs("postgresql://u:p@db/x?sslmode=disable")["ssl"] == "disable"
    url, connect_args = engine_target("sqlite+aiosqlite:///./seat_booking.db")
    assert str(url) == "sqlite+aiosqlite:///./seat_booking.db" and connect_args == {}


@pytest.mark.asyncio
async def test_engine_uses_the_cleaned_address() -> None:
    engine = get_engine(Settings(database_url=POOLED + SUFFIX, _env_file=None).database_url)
    assert dict(engine.url.query) == {}
    await engine.dispose()
