"""State machine, INR pricing, hold expiry, idempotent payment, cache, and waiting room tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.models import Booking, Seat, SeatStatus, UserRole
from app.services.sweeper import sweep_expired_holds_once
from tests.conftest import make_auth_headers


@pytest.mark.asyncio
async def test_idempotency_key_and_inr_pricing(client: AsyncClient) -> None:
    """Verify INR paise pricing and idempotent payment replay on double-clicks."""
    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    vip_seat = next(
        s for s in seats if s["status"] == SeatStatus.AVAILABLE.value and s["tier"] == "VIP"
    )
    assert vip_seat["price_paise"] == 140000  # ₹1,400 (IMAX VIP Recliner)

    hold_resp = await client.post(
        "/api/bookings/hold",
        headers=rahul_headers,
        json={"show_id": 1, "seat_ids": [vip_seat["id"]]},
    )
    assert hold_resp.status_code == 201
    hold = hold_resp.json()
    assert hold["currency"] == "INR"
    assert hold["total_paise"] == 140000

    idem_key = f"click-{uuid.uuid4().hex}"
    first_pay = await client.post(
        f"/api/bookings/{hold['id']}/pay",
        headers={**rahul_headers, "Idempotency-Key": idem_key},
        json={"outcome": "succeed"},
    )
    second_pay = await client.post(
        f"/api/bookings/{hold['id']}/pay",
        headers={**rahul_headers, "Idempotency-Key": idem_key},
        json={"outcome": "succeed"},
    )

    assert first_pay.status_code == 200
    assert second_pay.status_code == 200
    assert first_pay.json()["amount_paise"] == 140000
    assert first_pay.json()["currency"] == "INR"
    assert first_pay.json()["replayed"] is False
    assert second_pay.json()["replayed"] is True
    assert first_pay.json()["id"] == second_pay.json()["id"]


@pytest.mark.asyncio
async def test_hold_expiry_correct_inline_and_via_sweeper(
    client: AsyncClient, test_env
) -> None:
    """Expired holds are unusable immediately even before the sweeper runs."""
    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    priya_headers = make_auth_headers("priya", UserRole.CUSTOMER.value)

    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    free_seats = [s["id"] for s in seats if s["status"] == SeatStatus.AVAILABLE.value][:2]

    hold_a = (
        await client.post(
            "/api/bookings/hold",
            headers=rahul_headers,
            json={"show_id": 1, "seat_ids": [free_seats[0]]},
        )
    ).json()
    hold_b = (
        await client.post(
            "/api/bookings/hold",
            headers=priya_headers,
            json={"show_id": 1, "seat_ids": [free_seats[1]]},
        )
    ).json()

    past = datetime.now(timezone.utc) - timedelta(seconds=10)
    async with test_env() as session:
        async with session.begin():
            await session.execute(
                update(Booking)
                .where(Booking.id.in_([hold_a["id"], hold_b["id"]]))
                .values(held_until=past)
            )
            await session.execute(
                update(Seat).where(Seat.id.in_(free_seats)).values(held_until=past)
            )

    pay_expired = await client.post(
        f"/api/bookings/{hold_a['id']}/pay",
        headers={**rahul_headers, "Idempotency-Key": f"late-{uuid.uuid4().hex}"},
        json={"outcome": "succeed"},
    )
    assert pay_expired.status_code == 410

    released = await sweep_expired_holds_once()
    assert released >= 1

    rehold = await client.post(
        "/api/bookings/hold",
        headers=priya_headers,
        json={"show_id": 1, "seat_ids": free_seats, "lock_mode": "pessimistic"},
    )
    assert rehold.status_code == 201


@pytest.mark.asyncio
async def test_seat_map_cache_hit_and_invalidation(client: AsyncClient) -> None:
    """First read is MISS, second read is HIT, mutation invalidates back to MISS."""
    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    r1 = await client.get("/api/shows/1/seats")
    assert r1.json()["cache_status"] == "MISS"

    r2 = await client.get("/api/shows/1/seats")
    assert r2.json()["cache_status"] == "HIT"

    free_id = next(
        s["id"] for s in r2.json()["seats"] if s["status"] == SeatStatus.AVAILABLE.value
    )
    hold = await client.post(
        "/api/bookings/hold",
        headers=rahul_headers,
        json={"show_id": 1, "seat_ids": [free_id]},
    )
    assert hold.status_code == 201

    r3 = await client.get("/api/shows/1/seats")
    assert r3.json()["cache_status"] == "MISS"


@pytest.mark.asyncio
async def test_virtual_waiting_room_queues_excess_shoppers(client: AsyncClient) -> None:
    """Admin configures capacity=1 on show 3; second authenticated user gets queued."""
    admin_headers = make_auth_headers("admin", UserRole.ADMIN.value)
    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    priya_headers = make_auth_headers("priya", UserRole.CUSTOMER.value)

    cfg = await client.post(
        "/api/shows/3/waiting-room/config",
        headers=admin_headers,
        json={"enabled": True, "capacity": 1},
    )
    assert cfg.status_code == 200

    u1 = (await client.post("/api/shows/3/waiting-room/join", headers=rahul_headers)).json()
    u2 = (await client.post("/api/shows/3/waiting-room/join", headers=priya_headers)).json()

    assert u1["admitted"] is True
    assert u2["admitted"] is False
    assert u2["position"] == 1


@pytest.mark.asyncio
async def test_confirmed_ticket_cancellation_terms_deduction_and_seat_release(
    client: AsyncClient, test_env
) -> None:
    """Confirmed ticket cancellation enforces T&Cs, computes INR deduction, and frees the seat."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.models import Show

    # Ensure show 1 is > 24h in the future so Movies 10% deduction applies deterministically
    future_show = datetime.now(timezone.utc) + timedelta(hours=72)
    async with test_env() as session:
        async with session.begin():
            await session.execute(update(Show).where(Show.id == 1).values(starts_at=future_show))

    rahul_headers = make_auth_headers("rahul", UserRole.CUSTOMER.value)
    priya_headers = make_auth_headers("priya", UserRole.CUSTOMER.value)

    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    target_seat = next(s for s in seats if s["status"] == SeatStatus.AVAILABLE.value)

    hold_res = await client.post(
        "/api/bookings/hold",
        headers=rahul_headers,
        json={"show_id": 1, "seat_ids": [target_seat["id"]]},
    )
    assert hold_res.status_code == 201
    booking_id = hold_res.json()["id"]
    paid_paise = hold_res.json()["total_paise"]

    pay_res = await client.post(
        f"/api/bookings/{booking_id}/pay",
        headers={**rahul_headers, "Idempotency-Key": f"cancel_test_{booking_id[:8]}"},
        json={"outcome": "succeed"},
    )
    assert pay_res.status_code == 200

    # 1. Preview cancellation terms & deduction
    preview_res = await client.get(
        f"/api/bookings/{booking_id}/cancellation-preview",
        headers=rahul_headers,
    )
    assert preview_res.status_code == 200
    preview = preview_res.json()
    assert preview["cancellable"] is True
    assert preview["deduction_percent"] == 10
    assert preview["deduction_paise"] + preview["refund_paise"] == paid_paise
    assert len(preview["terms_and_conditions"]) >= 4

    # 2. Cannot cancel without explicitly accepting Terms & Conditions
    rejected = await client.post(
        f"/api/bookings/{booking_id}/cancel",
        headers=rahul_headers,
        json={"accepted_terms": False},
    )
    assert rejected.status_code == 400

    # 3. Confirm cancellation -> status CANCELLED, REFUNDED, and seat immediately freed
    cancelled = await client.post(
        f"/api/bookings/{booking_id}/cancel",
        headers=rahul_headers,
        json={"accepted_terms": True},
    )
    assert cancelled.status_code == 200
    c_body = cancelled.json()
    assert c_body["status"] == "CANCELLED"
    assert c_body["payment_status"] == "REFUNDED"
    assert c_body["deduction_percent"] == 10
    assert c_body["refund_paise"] == preview["refund_paise"]

    # 4. Another customer (priya) can immediately hold & book that exact freed seat
    refreshed_seats = (await client.get("/api/shows/1/seats?bypass_cache=true")).json()["seats"]
    freed = next(s for s in refreshed_seats if s["id"] == target_seat["id"])
    assert freed["status"] == SeatStatus.AVAILABLE.value

    priya_hold = await client.post(
        "/api/bookings/hold",
        headers=priya_headers,
        json={"show_id": 1, "seat_ids": [target_seat["id"]]},
    )
    assert priya_hold.status_code == 201
