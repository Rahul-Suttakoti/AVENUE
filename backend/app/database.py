"""Async SQLAlchemy engine, session management, and dialect helpers."""

from __future__ import annotations

import asyncio
import ssl
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import uuid4

import certifi
from sqlalchemy import URL, event, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
# Used ONLY when running on SQLite to avoid SQLITE_BUSY under 1,000-way async bursts.
# Keyed per running event loop so tests with fresh loops never share a lock.
# PostgreSQL relies purely on native MVCC row locks and conditional SQL updates.
_sqlite_write_locks: dict[int, asyncio.Lock] = {}


def _get_sqlite_lock() -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    lock = _sqlite_write_locks.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _sqlite_write_locks[loop_id] = lock
    return lock


def is_sqlite_url(url: str) -> bool:
    """Return True if the configured SQLAlchemy URL targets SQLite."""
    return url.startswith("sqlite")


# libpq settings that hosts add to connection strings and asyncpg does not accept.
_LIBPQ_ONLY = ("channel_binding", "options", "gssencmode", "application_name", "connect_timeout")


def engine_target(database_url: str) -> tuple[URL, dict[str, Any]]:
    """Split a connection string, as a host hands it out, into a URL and asyncpg arguments."""
    url = make_url(database_url)
    if url.drivername != "postgresql+asyncpg":
        return url, {}

    connect_args: dict[str, Any] = {}
    sslmode = url.query.get("sslmode")
    if sslmode in ("require", "verify-ca", "verify-full"):
        connect_args["ssl"] = ssl.create_default_context(cafile=certifi.where())
    elif sslmode:
        connect_args["ssl"] = sslmode
    if "-pooler." in (url.host or ""):
        # Neon's PgBouncer gives each transaction any server connection, so a prepared
        # statement can't be reused later and its name must not clash with another client's.
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0
        connect_args["prepared_statement_name_func"] = lambda: f"__asyncpg_{uuid4()}__"
    return url.difference_update_query(("sslmode", *_LIBPQ_ONLY)), connect_args


def get_engine(database_url: str | None = None) -> AsyncEngine:
    """Create or return the singleton AsyncEngine."""
    global _engine
    if _engine is not None and database_url is None:
        return _engine

    configured = database_url or get_settings().database_url
    sqlite = is_sqlite_url(configured)
    url, connect_args = engine_target(configured)

    engine_kwargs: dict = {
        "echo": get_settings().db_echo,
        "future": True,
        "connect_args": connect_args,
    }
    if sqlite:
        engine_kwargs["connect_args"] = {"timeout": 30, "check_same_thread": False}
    else:
        engine_kwargs["pool_size"] = 25
        engine_kwargs["max_overflow"] = 50
        engine_kwargs["pool_pre_ping"] = True

    engine = create_async_engine(url, **engine_kwargs)

    if sqlite:

        @event.listens_for(engine.sync_engine, "connect")
        def _configure_sqlite(dbapi_conn, _connection_record) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.close()

    if database_url is None:
        _engine = engine
    return engine


def get_session_factory(engine: AsyncEngine | None = None) -> async_sessionmaker[AsyncSession]:
    """Return an async_sessionmaker bound to the active engine."""
    global _session_factory
    if _session_factory is not None and engine is None:
        return _session_factory

    target_engine = engine or get_engine()
    factory = async_sessionmaker(
        bind=target_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    if engine is None:
        _session_factory = factory
    return factory


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


@asynccontextmanager
async def write_transaction(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """Wrap a write transaction cleanly across PostgreSQL and SQLite dialects.

    On PostgreSQL: opens a standard async SQL transaction; row-level locks
    (`SELECT ... FOR UPDATE`), atomic conditional `UPDATE`s, and unique constraints
    enforce mutual exclusion natively inside Postgres.
    On SQLite: acquires a dialect-local write lock because SQLite permits only one
    concurrent writer per database file.
    """
    # End any read-only autobegin transaction before acquiring the write lock / begin()
    if session.in_transaction() and not (session.new or session.dirty or session.deleted):
        await session.rollback()

    dialect_name = session.bind.dialect.name if session.bind is not None else "sqlite"
    if dialect_name == "sqlite":
        async with _get_sqlite_lock():
            async with session.begin():
                yield session
    else:
        async with session.begin():
            yield session


async def reset_engine_for_tests(database_url: str) -> AsyncEngine:
    """Dispose existing engine and initialize a fresh one for isolated test suites."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _engine = get_engine(database_url)
    _session_factory = get_session_factory(_engine)
    return _engine
