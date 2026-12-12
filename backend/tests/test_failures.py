"""Failure and resilience tests: mid-tx crashes, duplicate/out-of-order webhooks, DB constraints."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.database import write_transaction
from app.locking import claim_seats_in_transaction
from app.models import Booking, BookingSeat, BookingSeatState, Seat, SeatStatus, UserRole
from tests.conftest import make_auth_headers


@pytest.mark.asyncio
async def test_mid_transaction_crash_leaves_no_half_booked_state(test_env) -> None:
    """Simulate an unexpected process failure mid-transaction after claiming a seat."""
    async with test_env() as session:
        seat = (
            await session.execute(
                select(Seat).where(Seat.show_id == 1, Seat.status == SeatStatus.AVAILABLE.value).limit(1)
            )
        ).scalar_one()
        target_id = seat.id

    with pytest.raises(RuntimeError, match="Simulated mid-transaction crash"):
        async with test_env() as session:
            async with write_transaction(session):
                await claim_seats_in_transaction(
                    session,
                    show_id=1,
                    seat_ids=[target_id],
                    user_id="crash-victim",
                    lock_mode="pessimistic",
                    hold_ttl_seconds=300,
                )
                raise RuntimeError("Simulated mid-transaction crash")

    async with test_env() as session:
        seat_after = (await session.execute(select(Seat).where(Seat.id == target_id))).scalar_one()
        assert seat_after.status == SeatStatus.AVAILABLE.value
        assert seat_after.held_by is None
        assert seat_after.booking_id is None

        bookings_for_user = (
            await session.execute(
                select(func.count(Booking.id)).where(Booking.user_id == "crash-victim")
            )
        ).scalar_one()
        assert bookings_for_user == 0


@pytest.mark.asyncio
async def test_duplicate_and_out_of_order_payment_webhooks(client: AsyncClient) -> None:
    """Replay duplicate webhooks and out-of-order failure webhooks; verify 1 confirmation."""
    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    webhook_headers = {"X-Webhook-Secret": get_settings().webhook_secret}

    seats_resp = await client.get("/api/shows/1/seats")
    seat_id = next(
        s["id"] for s in seats_resp.json()["seats"] if s["status"] == SeatStatus.AVAILABLE.value
    )

    hold_resp = await client.post(
        "/api/bookings/hold",
        headers=rahul_headers,
        json={"show_id": 1, "seat_ids": [seat_id]},
    )
    assert hold_resp.status_code == 201
    booking_id = hold_resp.json()["id"]

    pay_resp = await client.post(
        f"/api/bookings/{booking_id}/pay",
        headers={**rahul_headers, "Idempotency-Key": f"wh-pay-{uuid.uuid4().hex}"},
        json={"outcome": "pending_webhook"},
    )
    assert pay_resp.status_code == 200
    attempt_id = pay_resp.json()["id"]

    event_id = f"evt_{uuid.uuid4().hex}"
    statuses = []
    for _ in range(3):
        wh_resp = await client.post(
            "/api/webhooks/payment",
            headers=webhook_headers,
            json={
                "event_id": event_id,
                "payment_attempt_id": attempt_id,
                "booking_id": booking_id,
                "event_type": "payment.succeeded",
                "sequence_no": 2,
            },
        )
        assert wh_resp.status_code == 200
        statuses.append(wh_resp.json()["status"])

    assert statuses == ["processed", "duplicate_ignored", "duplicate_ignored"]

    stale_resp = await client.post(
        "/api/webhooks/payment",
        headers=webhook_headers,
        json={
            "event_id": f"evt_stale_{uuid.uuid4().hex}",
            "payment_attempt_id": attempt_id,
            "booking_id": booking_id,
            "event_type": "payment.failed",
            "sequence_no": 1,
        },
    )
    assert stale_resp.status_code == 200
    assert stale_resp.json()["status"] == "out_of_order_ignored"
    assert stale_resp.json()["booking_status"] == "CONFIRMED"

    seat_after = next(
        s
        for s in (await client.get("/api/shows/1/seats?bypass_cache=true")).json()["seats"]
        if s["id"] == seat_id
    )
    assert seat_after["status"] == "BOOKED"


@pytest.mark.asyncio
async def test_database_unique_constraint_blocks_buggy_double_booking(test_env) -> None:
    """Layer-3 check: even if app logic is bypassed, DB constraint rejects 2nd booking."""
    async with test_env() as session:
        seat = (
            await session.execute(
                select(Seat).where(Seat.show_id == 1, Seat.status == SeatStatus.AVAILABLE.value).limit(1)
            )
        ).scalar_one()
        now = datetime.now(timezone.utc)

        b1 = Booking(
            show_id=1,
            user_id="buggy-1",
            status="CONFIRMED",
            lock_strategy="optimistic",
            total_paise=seat.price_paise,
            held_until=now + timedelta(minutes=5),
            payment_status="PAID",
        )
        b2 = Booking(
            show_id=1,
            user_id="buggy-2",
            status="CONFIRMED",
            lock_strategy="optimistic",
            total_paise=seat.price_paise,
            held_until=now + timedelta(minutes=5),
            payment_status="PAID",
        )
        session.add_all([b1, b2])
        await session.flush()

        session.add(
            BookingSeat(
                show_id=1,
                seat_id=seat.id,
                booking_id=b1.id,
                state=BookingSeatState.CONFIRMED.value,
            )
        )
        await session.flush()

        session.add(
            BookingSeat(
                show_id=1,
                seat_id=seat.id,
                booking_id=b2.id,
                state=BookingSeatState.CONFIRMED.value,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()
