"""FastAPI application entrypoint with JWT auth, RBAC, separate audit router, rate limiter, and metrics."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api import admin, audit, auth, bookings, internal, listings, shows, stream, webhooks
from app.config import get_settings
from app.database import Base, get_engine, get_session_factory
from app.redis_service import get_redis_service
from app.seed import seed_initial_data
from app.services.catalog_sync import run_catalog_sync_loop, sync_district_catalog
from app.services.cinema_sync import run_cinema_sync_loop
from app.services import sync_jobs
from app.services.live import close_streams_on_shutdown_signal
from app.services.sweeper import run_sweeper_loop
from app.listings.schema import ensure_listing_columns
from app.listings.sync import run_listings_sync_loop


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize DB tables, seed RBAC users & INR shows, and start background workers."""
    settings = get_settings()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # Older local databases: add the partner-listings columns create_all can't add.
    await ensure_listing_columns(engine)

    factory = get_session_factory()
    async with factory() as session:
        await seed_initial_data(session)
        if settings.run_embedded_sweeper:
            await sync_district_catalog(session)

    close_streams_on_shutdown_signal()
    stop_event = asyncio.Event()
    sweeper_task: asyncio.Task[None] | None = None
    sync_task: asyncio.Task[None] | None = None
    listings_task: asyncio.Task[None] | None = None
    cinema_task: asyncio.Task[None] | None = None
    if settings.run_embedded_sweeper:
        sweeper_task = asyncio.create_task(
            run_sweeper_loop(settings.sweeper_interval_seconds, stop_event)
        )
        sync_task = asyncio.create_task(
            run_catalog_sync_loop(settings.catalog_sync_interval_seconds, stop_event)
        )
        listings_task = asyncio.create_task(
            run_listings_sync_loop(settings.listings_sync_interval_seconds, stop_event)
        )
        if settings.live_district_web_sync:
            cinema_task = asyncio.create_task(run_cinema_sync_loop(stop_event))

    try:
        yield
    finally:
        stop_event.set()
        await sync_jobs.cancel_all()
        for task in (sweeper_task, sync_task, listings_task, cinema_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await get_redis_service().close()
        await engine.dispose()


app = FastAPI(
    title="AVENUE · Discover More. Experience More.",
    description=(
        "High-concurrency INR seat booking backend with JWT authentication, RBAC, "
        "atomic conditional SQL updates, deterministic row locking, partial unique constraints, "
        "idempotent payments, Redis caching, and a separated Audit Center."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials="*" not in get_settings().cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Sliding-window rate limiter backed by Redis (with graceful fallback)."""
    settings = get_settings()
    path = request.url.path
    if (
        not settings.rate_limit_enabled
        or path in ("/health", "/metrics")
        # Load-test bypass is local-only; on a public server anyone could send this header.
        or (settings.is_development and request.headers.get("X-Load-Test-Bypass") == "true")
    ):
        return await call_next(request)

    client_ip = request.client.host if request.client else "unknown"
    subject = f"{client_ip}:{request.headers.get('X-User-Id', 'anon')}"
    res = await get_redis_service().check_rate_limit(
        subject=subject,
        max_requests=settings.rate_limit_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    if not res.allowed:
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded. Please slow down and retry shortly."},
            headers={"Retry-After": str(res.retry_after_seconds)},
        )

    response = await call_next(request)
    response.headers["X-RateLimit-Remaining"] = str(res.remaining)
    return response


@app.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """Liveness check reporting active database dialect, currency, and Redis mode."""
    settings = get_settings()
    dialect = "sqlite" if settings.database_url.startswith("sqlite") else "postgresql"
    return {
        "status": "ok",
        "currency": settings.currency,
        "database_dialect": dialect,
        "redis_mode": "redis" if settings.redis_url else "in-memory-fallback",
    }


@app.get("/metrics", tags=["system"])
async def prometheus_metrics() -> Response:
    """Expose Prometheus scrape endpoint."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


app.include_router(auth.router)
app.include_router(shows.router)
app.include_router(stream.router)
app.include_router(bookings.router)
app.include_router(webhooks.router)
app.include_router(audit.router)
app.include_router(admin.router)
app.include_router(listings.router)
app.include_router(internal.router)


def _mount_frontend(dist_dir: str | None) -> None:
    """Serve the built React app from this process when FRONTEND_DIST_DIR is set."""
    if not dist_dir:
        return
    dist = Path(dist_dir).resolve()
    index = dist / "index.html"
    if not index.is_file():
        return
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> Response:
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and dist in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index)


_mount_frontend(get_settings().frontend_dist_dir)
