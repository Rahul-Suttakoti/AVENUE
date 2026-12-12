"""Concurrency tests proving 0 double-bookings under heavy parallel contention with JWT."""

from __future__ import annotations

import asyncio
import random
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.auth import create_access_token, hash_password
from app.database import write_transaction
from app.models import BookingSeat, Seat, SeatStatus, User, UserRole
from tests.conftest import make_auth_headers


@pytest.mark.asyncio
async def test_1000_simultaneous_requests_same_seat_exactly_one_wins(
    client: AsyncClient, test_env
) -> None:
    """Fire 1,000 concurrent authenticated HTTP hold requests at the exact same seat."""
    seats_resp = await client.get("/api/shows/1/seats")
    assert seats_resp.status_code == 200
    available_seat = next(
        s for s in seats_resp.json()["seats"] if s["status"] == SeatStatus.AVAILABLE.value
    )
    target_seat_id = available_seat["id"]

    # Seed 1000 lightweight customer users or reuse 50 authenticated buyers racing simultaneously
    tokens: list[str] = []
    async with test_env() as session:
        async with write_transaction(session):
            pwd_hash = hash_password("pass123")
            for i in range(50):
                u = User(
                    username=f"racer_{i:02d}",
                    display_name=f"Racer {i}",
                    password_hash=pwd_hash,
                    role=UserRole.CUSTOMER.value,
                )
                session.add(u)
                await session.flush()
                tok, _ = create_access_token(u)
                tokens.append(tok)

    async def try_hold(idx: int) -> int:
        tok = tokens[idx % len(tokens)]
        resp = await client.post(
            "/api/bookings/hold",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "show_id": 1,
                "seat_ids": [target_seat_id],
                "lock_mode": "optimistic",
            },
        )
        return resp.status_code

    statuses = await asyncio.gather(*(try_hold(i) for i in range(1000)))

    winners = [s for s in statuses if s == 201]
    conflicts = [s for s in statuses if s == 409]
    unexpected = [s for s in statuses if s not in (201, 409)]

    assert len(winners) == 1, f"Expected exactly 1 winner, got {len(winners)}"
    assert len(conflicts) == 999
    assert unexpected == []

    async with test_env() as session:
        active_count = (
            await session.execute(
                select(func.count(BookingSeat.id)).where(
                    BookingSeat.seat_id == target_seat_id,
                    BookingSeat.state.in_(["HELD", "CONFIRMED"]),
                )
            )
        ).scalar_one()
        assert active_count == 1


@pytest.mark.asyncio
async def test_randomized_multi_seat_contention_zero_double_bookings(
    client: AsyncClient, test_env
) -> None:
    """Run randomized overlapping single & group bookings + INR payments across many seats."""
    seats_resp = await client.get("/api/shows/2/seats")
    assert seats_resp.status_code == 200
    available_ids = [
        s["id"] for s in seats_resp.json()["seats"] if s["status"] == SeatStatus.AVAILABLE.value
    ]

    # Seed 30 buyer users
    buyer_headers: list[dict[str, str]] = []
    async with test_env() as session:
        async with write_transaction(session):
            pwd_hash = hash_password("pass123")
            for i in range(30):
                u = User(
                    username=f"buyer_{i:02d}",
                    display_name=f"Buyer {i}",
                    password_hash=pwd_hash,
                    role=UserRole.CUSTOMER.value,
                )
                session.add(u)
                await session.flush()
                buyer_headers.append(make_auth_headers(u.username, u.role))

    rng = random.Random(42)

    async def random_buyer(idx: int) -> None:
        hdrs = buyer_headers[idx % len(buyer_headers)]
        group_size = rng.choice([1, 2, 3])
        chosen = rng.sample(available_ids, k=group_size)
        if idx % 2 == 0:
            chosen.reverse()

        hold_resp = await client.post(
            "/api/bookings/hold",
            headers=hdrs,
            json={
                "show_id": 2,
                "seat_ids": chosen,
                "lock_mode": "auto",
            },
        )
        if hold_resp.status_code != 201:
            return

        booking_id = hold_resp.json()["id"]
        if idx % 5 == 0:
            await client.post(f"/api/bookings/{booking_id}/release", headers=hdrs)
        else:
            pay_resp = await client.post(
                f"/api/bookings/{booking_id}/pay",
                headers={**hdrs, "Idempotency-Key": f"rand-pay-{uuid.uuid4().hex}"},
                json={"outcome": "succeed"},
            )
            assert pay_resp.status_code == 200

    await asyncio.gather(*(random_buyer(i) for i in range(180)))

    async with test_env() as session:
        dup_confirmed = (
            await session.execute(
                select(BookingSeat.seat_id, func.count(BookingSeat.id))
                .where(BookingSeat.show_id == 2, BookingSeat.state == "CONFIRMED")
                .group_by(BookingSeat.seat_id)
                .having(func.count(BookingSeat.id) > 1)
            )
        ).all()
        assert dup_confirmed == []

        dup_active = (
            await session.execute(
                select(BookingSeat.seat_id, func.count(BookingSeat.id))
                .where(
                    BookingSeat.show_id == 2,
                    BookingSeat.state.in_(["HELD", "CONFIRMED"]),
                )
                .group_by(BookingSeat.seat_id)
                .having(func.count(BookingSeat.id) > 1)
            )
        ).all()
        assert dup_active == []

        booked_seats = (
            await session.execute(
                select(Seat.id).where(Seat.show_id == 2, Seat.status == SeatStatus.BOOKED.value)
            )
        ).scalars().all()
        confirmed_seats = (
            await session.execute(
                select(BookingSeat.seat_id).where(
                    BookingSeat.show_id == 2, BookingSeat.state == "CONFIRMED"
                )
            )
        ).scalars().all()
        assert set(booked_seats) == set(confirmed_seats)
