"""Self-contained async load benchmark measuring throughput, p50/p95/p99 latency,
and zero-double-booking invariants with JWT-authenticated buyers.
"""

from __future__ import annotations

import asyncio
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.auth import create_access_token  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database import Base, get_session_factory, reset_engine_for_tests  # noqa: E402
from app.main import app  # noqa: E402
from app.models import BookingSeat, Seat, User, UserRole  # noqa: E402
from app.seed import seed_initial_data  # noqa: E402


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, int(round((pct / 100.0) * (len(sorted_values) - 1))))
    return sorted_values[idx]


async def run_benchmark(total_requests: int = 2000, concurrency: int = 100) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_url = os.environ.get(
            "BENCHMARK_DATABASE_URL",
            f"sqlite+aiosqlite:///{Path(tmp) / 'bench.db'}",
        )
        os.environ["DATABASE_URL"] = db_url
        os.environ["RATE_LIMIT_ENABLED"] = "false"
        os.environ["RUN_EMBEDDED_SWEEPER"] = "false"
        get_settings.cache_clear()

        engine = await reset_engine_for_tests(db_url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        factory = get_session_factory()
        async with factory() as session:
            await seed_initial_data(session)

        token, _ = create_access_token(
            User(id=1, username="rahul", display_name="Rahul", password_hash="", role=UserRole.CUSTOMER.value)
        )
        auth_headers = {"Authorization": f"Bearer {token}"}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://bench") as client:
            seats_resp = await client.get("/api/shows/1/seats")
            available_ids = [
                s["id"] for s in seats_resp.json()["seats"] if s["status"] == "AVAILABLE"
            ]

            sem = asyncio.Semaphore(concurrency)
            latencies_ms: list[float] = []
            status_counts = {"201": 0, "409": 0, "other": 0}

            async def worker(i: int) -> None:
                seat_id = available_ids[i % len(available_ids)]
                async with sem:
                    t0 = time.perf_counter()
                    resp = await client.post(
                        "/api/bookings/hold",
                        headers=auth_headers,
                        json={
                            "show_id": 1,
                            "seat_ids": [seat_id],
                            "lock_mode": "optimistic",
                        },
                    )
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                    if resp.status_code == 201:
                        status_counts["201"] += 1
                    elif resp.status_code == 409:
                        status_counts["409"] += 1
                    else:
                        status_counts["other"] += 1

            wall_start = time.perf_counter()
            await asyncio.gather(*(worker(i) for i in range(total_requests)))
            wall_elapsed = time.perf_counter() - wall_start

        async with factory() as session:
            dup_count = (
                await session.execute(
                    select(BookingSeat.seat_id)
                    .where(BookingSeat.state.in_(["HELD", "CONFIRMED"]))
                    .group_by(BookingSeat.show_id, BookingSeat.seat_id)
                    .having(func.count(BookingSeat.id) > 1)
                )
            ).all()
            total_held_or_booked = (
                await session.execute(
                    select(func.count(Seat.id)).where(
                        Seat.show_id == 1, Seat.status.in_(["HELD", "BOOKED"])
                    )
                )
            ).scalar_one()

        latencies_ms.sort()
        rps = total_requests / wall_elapsed
        print(f"Benchmark completed: {total_requests} booking attempts (concurrency={concurrency})")
        print(f"Wall time: {wall_elapsed:.2f}s | Throughput: {rps:.1f} req/s")
        print(
            f"Outcomes: 201 Created={status_counts['201']}, "
            f"409 Conflict={status_counts['409']}, Other={status_counts['other']}"
        )
        print(
            f"Latency (ms): p50={statistics.median(latencies_ms):.2f}, "
            f"p95={percentile(latencies_ms, 95):.2f}, "
            f"p99={percentile(latencies_ms, 99):.2f}"
        )
        print(
            f"Double-booking violations: {len(dup_count)} | "
            f"Active held/booked seats in Show 1: {total_held_or_booked}"
        )

        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_benchmark())
