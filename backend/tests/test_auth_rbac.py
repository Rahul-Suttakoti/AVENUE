"""JWT authentication, RBAC policy enforcement, and separated Audit Center tests."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.models import SeatStatus


async def _login(client: AsyncClient, username: str, password: str) -> dict[str, str]:
    resp = await client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_jwt_login_register_and_unauthenticated_rejection(client: AsyncClient) -> None:
    """Protected endpoints reject missing/invalid JWTs; self-registration creates CUSTOMER."""
    # Unauthenticated hold & audit must return 401
    assert (
        await client.post("/api/bookings/hold", json={"show_id": 1, "seat_ids": [1]})
    ).status_code == 401
    assert (await client.get("/api/audit/logs")).status_code == 401

    # Invalid JWT returns 401
    assert (
        await client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
    ).status_code == 401

    # Register new customer
    reg = await client.post(
        "/api/auth/register",
        json={"username": "aarav", "display_name": "Aarav Mehta", "password": "secret123"},
    )
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "CUSTOMER"


@pytest.mark.asyncio
async def test_rbac_separation_of_duties_and_audit_access(client: AsyncClient) -> None:
    """Enforce RBAC matrix across CUSTOMER, AUDITOR, and ADMIN roles."""
    customer_hdrs = await _login(client, "rahul", "customer123")
    priya_hdrs = await _login(client, "priya", "customer123")
    auditor_hdrs = await _login(client, "ananya", "auditor123")
    admin_hdrs = await _login(client, "admin", "admin123")

    seats = (await client.get("/api/shows/1/seats")).json()["seats"]
    free_seat = next(s["id"] for s in seats if s["status"] == SeatStatus.AVAILABLE.value)

    # 1. CUSTOMER cannot access Audit Center or Admin Console -> 403 Forbidden
    assert (await client.get("/api/audit/logs", headers=customer_hdrs)).status_code == 403
    assert (await client.post("/api/admin/shows/1/reset", headers=customer_hdrs)).status_code == 403
    assert (
        await client.post(
            "/api/shows/1/waiting-room/config",
            headers=customer_hdrs,
            json={"enabled": True, "capacity": 5},
        )
    ).status_code == 403

    # 2. AUDITOR can read Audit Center & cross-user bookings, CANNOT hold seats or reset shows
    assert (await client.get("/api/audit/logs", headers=auditor_hdrs)).status_code == 200
    assert (await client.get("/api/admin/bookings", headers=auditor_hdrs)).status_code == 200
    assert (
        await client.post(
            "/api/bookings/hold",
            headers=auditor_hdrs,
            json={"show_id": 1, "seat_ids": [free_seat]},
        )
    ).status_code == 403
    assert (await client.post("/api/admin/shows/1/reset", headers=auditor_hdrs)).status_code == 403

    # 3. CUSTOMER holds seat; another CUSTOMER cannot release or pay for Rahul's booking -> 403
    hold_resp = await client.post(
        "/api/bookings/hold",
        headers=customer_hdrs,
        json={"show_id": 1, "seat_ids": [free_seat]},
    )
    assert hold_resp.status_code == 201
    booking_id = hold_resp.json()["id"]

    assert (
        await client.post(f"/api/bookings/{booking_id}/release", headers=priya_hdrs)
    ).status_code == 403

    # 4. ADMIN cannot buy/hold tickets (strict separation of duties -> 403)
    assert (
        await client.post(
            "/api/bookings/hold",
            headers=admin_hdrs,
            json={"show_id": 1, "seat_ids": [free_seat]},
        )
    ).status_code == 403
    assert (await client.get("/api/bookings", headers=admin_hdrs)).status_code == 403

    # 5. ADMIN can access Audit Center, trigger adversarial mock gateway, and reset show
    assert (await client.get("/api/audit/logs", headers=admin_hdrs)).status_code == 200
    assert (await client.get("/api/admin/users", headers=admin_hdrs)).status_code == 200
    assert (await client.post("/api/auth/logout", headers=customer_hdrs)).status_code == 200
    logout_logs = (
        await client.get("/api/audit/logs?event_type=AUTH_LOGOUT", headers=auditor_hdrs)
    ).json()
    assert any(entry["actor"] == "rahul" for entry in logout_logs)
    adv = await client.post(
        "/api/mock-gateway/adversarial",
        headers=admin_hdrs,
        json={"booking_id": booking_id, "mode": "duplicate_success", "delay_ms": 0},
    )
    assert adv.status_code == 200
    assert adv.json()["final_booking_status"] == "CONFIRMED"

    reset_resp = await client.post("/api/admin/shows/1/reset", headers=admin_hdrs)
    assert reset_resp.status_code == 200


@pytest.mark.asyncio
async def test_district_domains_and_admin_publish_up_to_date_shows(client: AsyncClient) -> None:
    """Verify separate District domains (MOVIES, CONCERTS, SPORTS, COMEDY) and Admin show publishing."""
    movies = (await client.get("/api/shows?domain=MOVIES")).json()
    concerts = (await client.get("/api/shows?domain=CONCERTS")).json()
    sports = (await client.get("/api/shows?domain=SPORTS")).json()
    comedy = (await client.get("/api/shows?domain=COMEDY")).json()

    assert len(movies) >= 1 and all(s["domain"] == "MOVIES" for s in movies)
    assert len(concerts) >= 1 and all(s["domain"] == "CONCERTS" for s in concerts)
    assert len(sports) >= 1 and all(s["domain"] == "SPORTS" for s in sports)
    assert len(comedy) >= 1 and all(s["domain"] == "COMEDY" for s in comedy)

    customer_hdrs = await _login(client, "rahul", "customer123")
    admin_hdrs = await _login(client, "admin", "admin123")

    payload = {
        "domain": "CONCERTS",
        "title": "Arijit Singh Live · Winter Tour",
        "category": "Live Tour",
        "city": "Bengaluru",
        "venue": "NICE Grounds · Bengaluru",
        "format_tag": "Hindi · 7:00 PM IST",
        "starts_in_hours": 36,
        "total_seats": 85,
        "vip_price_paise": 799900,
        "premium_price_paise": 450000,
        "standard_price_paise": 199900,
    }
    assert (
        await client.post("/api/admin/shows", headers=customer_hdrs, json=payload)
    ).status_code == 403

    created = await client.post("/api/admin/shows", headers=admin_hdrs, json=payload)
    assert created.status_code == 201
    assert created.json()["domain"] == "CONCERTS"
    assert created.json()["city"] == "Bengaluru"
    assert created.json()["min_price_paise"] == 199900
    assert created.json()["total_count"] == 85

    # Movies: front row (Row A) must be cheaper STANDARD while rear row is costlier VIP
    movie_map = (await client.get(f"/api/shows/{movies[0]['id']}/seats")).json()["seats"]
    assert movie_map[0]["row_label"] == "A"
    assert movie_map[0]["tier"] == "STANDARD"
    assert movie_map[-1]["tier"] == "VIP"
    assert movie_map[-1]["price_paise"] > movie_map[0]["price_paise"]

    # Concerts / Sports: front row (Row A) closest to stage/pitch must be costlier VIP while rear row is STANDARD
    concert_map = (await client.get(f"/api/shows/{concerts[0]['id']}/seats")).json()["seats"]
    assert concert_map[0]["row_label"] == "A"
    assert concert_map[0]["tier"] == "VIP"
    assert concert_map[-1]["tier"] == "STANDARD"
    assert concert_map[0]["price_paise"] > concert_map[-1]["price_paise"]


@pytest.mark.asyncio
async def test_automatic_district_catalog_sync_and_roll_forward(
    client: AsyncClient, test_env
) -> None:
    """Verify automatic catalog sync adds new feed shows and rolls past showtimes forward."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.models import Show
    from app.services.catalog_sync import sync_district_catalog

    # Force show 1 into the past so it would otherwise hide from upcoming listings
    past = datetime.now(timezone.utc) - timedelta(hours=10)
    async with test_env() as session:
        async with session.begin():
            await session.execute(update(Show).where(Show.id == 1).values(starts_at=past))

        res = await sync_district_catalog(
            session,
            feed_items=[
                {
                    "slug": "shreya-ghoshal-live-kochi",
                    "domain": "CONCERTS",
                    "title": "Shreya Ghoshal · Unstoppable",
                    "category": "Live Tour",
                    "city": "Kochi",
                    "venue": "Bolgatty Palace · Kochi",
                    "format_tag": "Malayalam / Hindi · 3h",
                    "hours_ahead": 40,
                    "vip_paise": 599900,
                    "premium_paise": 299900,
                    "standard_paise": 149900,
                }
            ],
        )
        assert res.added_shows == 1
        assert res.rolled_forward_shows >= 1

        # Running a second time is strictly idempotent
        res2 = await sync_district_catalog(
            session,
            feed_items=[
                {
                    "slug": "shreya-ghoshal-live-kochi",
                    "domain": "CONCERTS",
                    "title": "Shreya Ghoshal · Unstoppable",
                    "category": "Live Tour",
                    "city": "Kochi",
                    "venue": "Bolgatty Palace · Kochi",
                    "format_tag": "Malayalam / Hindi · 3h",
                    "hours_ahead": 40,
                }
            ],
        )
        assert res2.added_shows == 0

    kochi_shows = (await client.get("/api/shows?city=Kochi")).json()
    assert len(kochi_shows) == 1
    assert kochi_shows[0]["title"] == "Shreya Ghoshal · Unstoppable"


@pytest.mark.asyncio
async def test_oauth_flow_and_password_reset(client: AsyncClient) -> None:
    """Verify Google/GitHub OAuth state validation, user creation, and single-use password reset."""
    # 1. OAuth start -> invalid state rejected
    start = await client.get("/api/auth/oauth/google/start")
    assert start.status_code == 200
    state = start.json()["state"]

    bad_cb = await client.post(
        "/api/auth/oauth/google/callback",
        json={"state": "tampered.state", "email": "meera@example.com", "display_name": "Meera"},
    )
    assert bad_cb.status_code == 400

    # Valid OAuth callback issues JWT and creates CUSTOMER account
    ok_cb = await client.post(
        "/api/auth/oauth/google/callback",
        json={"state": state, "email": "meera@example.com", "display_name": "Meera Nair"},
    )
    assert ok_cb.status_code == 200
    assert ok_cb.json()["user"]["role"] == "CUSTOMER"
    assert ok_cb.json()["access_token"]

    # 2. Forgot password -> reset password -> old password fails, new password succeeds, reuse rejected
    forgot = await client.post("/api/auth/forgot-password", json={"username": "rahul"})
    assert forgot.status_code == 200
    code = forgot.json()["dev_reset_code"]
    assert code is not None

    wrong_reset = await client.post(
        "/api/auth/reset-password",
        json={"username": "rahul", "reset_code": "000000", "new_password": "newpass123"},
    )
    assert wrong_reset.status_code == 400

    ok_reset = await client.post(
        "/api/auth/reset-password",
        json={"username": "rahul", "reset_code": code, "new_password": "newpass123"},
    )
    assert ok_reset.status_code == 200

    # Reusing the same code must fail
    reuse_reset = await client.post(
        "/api/auth/reset-password",
        json={"username": "rahul", "reset_code": code, "new_password": "anotherpass"},
    )
    assert reuse_reset.status_code == 400

    # Old password fails; new password succeeds
    assert (
        await client.post("/api/auth/login", json={"username": "rahul", "password": "customer123"})
    ).status_code == 401
    assert (
        await client.post("/api/auth/login", json={"username": "rahul", "password": "newpass123"})
    ).status_code == 200


@pytest.mark.asyncio
async def test_live_district_html_parsers_and_sync_status(client: AsyncClient) -> None:
    """Verify public District HTML JSON-LD parsers and the /api/shows/sync-status endpoint."""
    from datetime import datetime, timedelta, timezone
    from app.services.catalog_sync import (
        parse_district_events_html,
        parse_district_movies_html,
    )

    now = datetime.now(timezone.utc)
    future_iso = (now + timedelta(days=3)).replace(hour=14, minute=0, second=0, microsecond=0).isoformat()
    sample_movies_html = """
    <script type="application/ld+json">
    {"@context":"https://schema.org","@type":"ItemList","itemListElement":[
      {"@type":"ListItem","position":1,"name":"Ramayana","url":"https://www.district.in/movies/ramayana"}
    ]}
    </script>
    """
    sample_events_html = f"""
    <script type="application/ld+json">
    {{"@context":"https://schema.org","@type":"ItemList","itemListElement":[
      {{"@type":"ListItem","position":1,"item":{{"@type":"Event","name":"ISL 2026-27 | Bengaluru FC vs East Bengal FC","url":"https://www.district.in/events/isl-bfc-ebfc","startDate":"{future_iso}","location":{{"@type":"Place","name":"Sri Kanteerava Stadium","address":{{"@type":"PostalAddress","addressLocality":"Bangalore"}}}},"offers":{{"@type":"Offer","price":"499","priceCurrency":"INR"}}}}}}
    ]}}
    </script>
    """

    parsed_movies = parse_district_movies_html(sample_movies_html, now)
    assert len(parsed_movies) > 0
    assert {m["title"] for m in parsed_movies} == {"Ramayana"}
    assert {m["domain"] for m in parsed_movies} == {"MOVIES"}

    parsed_events = parse_district_events_html(sample_events_html, now)
    assert len(parsed_events) == 1
    assert parsed_events[0]["domain"] == "SPORTS"
    assert parsed_events[0]["city"] == "Bengaluru"
    assert parsed_events[0]["standard_paise"] == 49900

    status_resp = await client.get("/api/shows/sync-status")
    assert status_resp.status_code == 200
    assert "sync_interval_seconds" in status_resp.json()
