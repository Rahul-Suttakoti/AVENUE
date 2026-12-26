"""Database seed script creating RBAC demo users and up-to-date Dec 2026 District-style shows across domains."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import hash_password
from app.config import get_settings
from app.database import write_transaction
from app.models import (
    AuditLog,
    Booking,
    BookingSeat,
    BookingSeatState,
    BookingStatus,
    PaymentStatus,
    Seat,
    SeatStatus,
    Show,
    User,
    UserRole,
)

FEED_FILE = Path(__file__).resolve().parent / "data" / "district_feed.json"

DEMO_USERS = [
    ("rahul", "Rahul Sharma", "customer123", UserRole.CUSTOMER.value),
    ("priya", "Priya Nair", "customer123", UserRole.CUSTOMER.value),
    ("ananya", "Ananya Verma", "auditor123", UserRole.AUDITOR.value),
    ("admin", "Vikram Rao", "admin123", UserRole.ADMIN.value),
]


def _load_seed_shows() -> list[dict]:
    if FEED_FILE.exists():
        data = json.loads(FEED_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            return data
    return []


def _normalize_seed_start_times(seed_shows: list[dict], now: datetime) -> list[dict]:
    """Keep explicit feed schedules relative while ensuring they are still in the future."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    parsed_starts: list[datetime] = []
    for spec in seed_shows:
        raw_start = spec.get("starts_at")
        if not raw_start:
            continue
        parsed = datetime.fromisoformat(str(raw_start))
        parsed_starts.append(
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )

    shift = timedelta(0)
    if parsed_starts:
        earliest = min(parsed_starts)
        if earliest <= now:
            shift = (now - earliest) + timedelta(hours=24)

    normalized: list[dict] = []
    for spec in seed_shows:
        copy = spec.copy()
        raw_start = copy.get("starts_at")
        if raw_start:
            parsed = datetime.fromisoformat(str(raw_start))
            parsed = (
                parsed.replace(tzinfo=timezone.utc)
                if parsed.tzinfo is None
                else parsed.astimezone(timezone.utc)
            )
            copy["starts_at"] = (parsed + shift).isoformat()
        normalized.append(copy)
    return normalized


def _slugify(title: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"{clean[:60]}-{uuid.uuid4().hex[:6]}"


def _row_label_for_index(idx: int) -> str:
    """Convert 0-based row index to A..Z, AA..AZ labels."""
    if idx < 26:
        return chr(ord("A") + idx)
    return chr(ord("A") + (idx // 26) - 1) + chr(ord("A") + (idx % 26))


def _seats_per_row_for_total(total_seats: int) -> int:
    """Choose a realistic auditorium/stadium row width for a venue's capacity."""
    if total_seats <= 56:
        return 8
    if total_seats <= 100:
        return 10
    if total_seats <= 144:
        return 12
    if total_seats <= 196:
        return 14
    return 16


def _tier_for_row(
    domain: str,
    row_idx: int,
    num_rows: int,
    vip_paise: int,
    premium_paise: int,
    standard_paise: int,
) -> tuple[str, int]:
    """Assign tier & INR price for a 0-based row (row 0 = closest to screen/stage/pitch).

    - Movies: front rows closest to the screen are cheapest (STANDARD) and rear rows are costliest (VIP).
    - Concerts, Sports, Comedy: front rows closest to stage/pitch are costliest (VIP) and rear rows cheapest (STANDARD).
    """
    first_cutoff = max(1, round(num_rows * 0.33))
    second_cutoff = max(first_cutoff + 1, round(num_rows * 0.67)) if num_rows > 2 else first_cutoff

    if domain == "MOVIES":
        if row_idx < first_cutoff:
            return ("STANDARD", standard_paise)
        if row_idx < second_cutoff:
            return ("PREMIUM", premium_paise)
        return ("VIP", vip_paise)

    if row_idx < first_cutoff:
        return ("VIP", vip_paise)
    if row_idx < second_cutoff:
        return ("PREMIUM", premium_paise)
    return ("STANDARD", standard_paise)


async def create_show_with_seats(
    session: AsyncSession,
    *,
    slug: str | None,
    domain: str,
    title: str,
    category: str,
    city: str,
    venue: str,
    format_tag: str,
    starts_at: datetime,
    description: str,
    vip_paise: int,
    premium_paise: int,
    standard_paise: int,
    total_seats: int = 60,
    seats_per_row: int | None = None,
    waiting_room_enabled: bool = False,
    waiting_room_capacity: int = 25,
    prebooked_labels: list[str] | None = None,
) -> Show:
    """Create a show and populate a tiered INR seat map of `total_seats` seats."""
    normalized_start = (
        starts_at.replace(tzinfo=timezone.utc)
        if starts_at.tzinfo is None
        else starts_at.astimezone(timezone.utc)
    )
    show = Show(
        slug=slug or _slugify(title),
        domain=domain,
        title=title,
        category=category,
        city=city,
        venue=venue,
        format_tag=format_tag,
        starts_at=normalized_start,
        description=description,
        waiting_room_enabled=waiting_room_enabled,
        waiting_room_capacity=waiting_room_capacity,
    )
    session.add(show)
    await session.flush()

    row_width = seats_per_row or _seats_per_row_for_total(total_seats)
    num_rows = (total_seats + row_width - 1) // row_width

    prebook_set = set(prebooked_labels or [])
    seat_dicts: list[dict] = []
    created_count = 0

    for row_idx in range(num_rows):
        row_label = _row_label_for_index(row_idx)
        tier, price_paise = _tier_for_row(
            domain, row_idx, num_rows, vip_paise, premium_paise, standard_paise
        )

        remaining = total_seats - created_count
        cols_in_row = min(row_width, remaining)
        for num in range(1, cols_in_row + 1):
            label = f"{row_label}{num}"
            seat_dicts.append(
                {
                    "show_id": show.id,
                    "label": label,
                    "row_label": row_label,
                    "seat_number": num,
                    "tier": tier,
                    "price_paise": price_paise,
                    "status": SeatStatus.AVAILABLE.value,
                    "version": 1,
                }
            )
            created_count += 1

    if seat_dicts:
        await session.execute(insert(Seat), seat_dicts)

    if prebook_set:
        prebooked_seats = (
            await session.execute(
                select(Seat).where(Seat.show_id == show.id, Seat.label.in_(prebook_set))
            )
        ).scalars().all()
        if prebooked_seats:
            now = datetime.now(timezone.utc)
            demo_booking = Booking(
                show_id=show.id,
                user_id="priya",
                status=BookingStatus.CONFIRMED.value,
                lock_strategy="pessimistic",
                total_paise=sum(s.price_paise for s in prebooked_seats),
                held_until=now + timedelta(minutes=5),
                payment_status=PaymentStatus.PAID.value,
                confirmed_at=now,
            )
            session.add(demo_booking)
            await session.flush()

            await session.execute(
                update(Seat)
                .where(Seat.id.in_([s.id for s in prebooked_seats]))
                .values(
                    status=SeatStatus.BOOKED.value,
                    held_by="priya",
                    booking_id=demo_booking.id,
                )
            )
            await session.execute(
                insert(BookingSeat),
                [
                    {
                        "show_id": show.id,
                        "seat_id": s.id,
                        "booking_id": demo_booking.id,
                        "state": BookingSeatState.CONFIRMED.value,
                        "created_at": now,
                    }
                    for s in prebooked_seats
                ],
            )

    return show


async def bulk_insert_shows(
    session: AsyncSession, seed_shows: list[dict], now: datetime
) -> int:
    """Fast batch insert of multiple shows and their varied-capacity seat maps."""
    if not seed_shows:
        return 0

    seed_shows = _normalize_seed_start_times(seed_shows, now)
    show_rows: list[dict] = []
    for spec in seed_shows:
        if spec.get("starts_at"):
            parsed = datetime.fromisoformat(spec["starts_at"])
            starts_at = (
                parsed.replace(tzinfo=timezone.utc)
                if parsed.tzinfo is None
                else parsed.astimezone(timezone.utc)
            )
        else:
            starts_at = now + timedelta(hours=int(spec.get("hours_ahead", 24)))
        show_rows.append(
            {
                "slug": spec["slug"],
                "domain": spec["domain"],
                "title": spec["title"],
                "category": spec["category"],
                "city": spec["city"],
                "venue": spec["venue"],
                "format_tag": spec["format_tag"],
                "starts_at": starts_at,
                "description": spec.get("description", ""),
                "waiting_room_enabled": spec.get("waiting_room_enabled", False),
                "waiting_room_capacity": spec.get("waiting_room_capacity", 30),
            }
        )

    inserted_shows: list[tuple[int, dict]] = []
    for start_idx in range(0, len(show_rows), 250):
        chunk_rows = show_rows[start_idx : start_idx + 250]
        chunk_specs = seed_shows[start_idx : start_idx + 250]
        ids = (
            await session.execute(insert(Show).returning(Show.id), chunk_rows)
        ).scalars().all()
        inserted_shows.extend(zip(ids, chunk_specs))

    all_seat_dicts: list[dict] = []
    prebook_requests: list[tuple[int, set[str]]] = []

    for show_id, spec in inserted_shows:
        domain = str(spec["domain"])
        total_seats = int(spec.get("total_seats", 96))
        row_width = int(spec.get("seats_per_row") or _seats_per_row_for_total(total_seats))
        num_rows = (total_seats + row_width - 1) // row_width
        vip_paise = spec["vip_paise"]
        premium_paise = spec["premium_paise"]
        standard_paise = spec["standard_paise"]

        prebook_set = set(spec.get("prebooked_labels") or [])
        if prebook_set:
            prebook_requests.append((show_id, prebook_set))

        created_count = 0
        for row_idx in range(num_rows):
            row_label = _row_label_for_index(row_idx)
            tier, price_paise = _tier_for_row(
                domain, row_idx, num_rows, vip_paise, premium_paise, standard_paise
            )

            remaining = total_seats - created_count
            cols_in_row = min(row_width, remaining)
            for num in range(1, cols_in_row + 1):
                all_seat_dicts.append(
                    {
                        "show_id": show_id,
                        "label": f"{row_label}{num}",
                        "row_label": row_label,
                        "seat_number": num,
                        "tier": tier,
                        "price_paise": price_paise,
                        "status": SeatStatus.AVAILABLE.value,
                        "version": 1,
                    }
                )
                created_count += 1

    for i in range(0, len(all_seat_dicts), 1000):
        await session.execute(insert(Seat), all_seat_dicts[i : i + 1000])

    for show_id, prebook_set in prebook_requests:
        prebooked_seats = (
            await session.execute(
                select(Seat).where(Seat.show_id == show_id, Seat.label.in_(prebook_set))
            )
        ).scalars().all()
        if prebooked_seats:
            demo_booking = Booking(
                show_id=show_id,
                user_id="priya",
                status=BookingStatus.CONFIRMED.value,
                lock_strategy="pessimistic",
                total_paise=sum(s.price_paise for s in prebooked_seats),
                held_until=now + timedelta(minutes=5),
                payment_status=PaymentStatus.PAID.value,
                confirmed_at=now,
            )
            session.add(demo_booking)
            await session.flush()

            await session.execute(
                update(Seat)
                .where(Seat.id.in_([s.id for s in prebooked_seats]))
                .values(
                    status=SeatStatus.BOOKED.value,
                    held_by="priya",
                    booking_id=demo_booking.id,
                )
            )
            await session.execute(
                insert(BookingSeat),
                [
                    {
                        "show_id": show_id,
                        "seat_id": s.id,
                        "booking_id": demo_booking.id,
                        "state": BookingSeatState.CONFIRMED.value,
                        "created_at": now,
                    }
                    for s in prebooked_seats
                ],
            )

    return len(inserted_shows)


async def seed_initial_data(session: AsyncSession) -> None:
    """Idempotently seed RBAC users and up-to-date multi-domain District shows."""
    now = datetime.now(timezone.utc)

    settings = get_settings()
    existing_users = (await session.execute(select(func.count(User.id)))).scalar_one()
    if existing_users == 0 and not settings.seed_demo_users:
        if settings.admin_password:
            async with write_transaction(session):
                session.add(
                    User(
                        username=settings.admin_username.strip().lower(),
                        display_name="Administrator",
                        password_hash=hash_password(settings.admin_password),
                        role=UserRole.ADMIN.value,
                    )
                )
    elif existing_users == 0:
        async with write_transaction(session):
            for username, display_name, raw_pwd, role in DEMO_USERS:
                session.add(
                    User(
                        username=username,
                        display_name=display_name,
                        password_hash=hash_password(raw_pwd),
                        role=role,
                    )
                )

    existing_shows = (await session.execute(select(func.count(Show.id)))).scalar_one()
    if existing_shows > 0:
        return

    seed_shows = _load_seed_shows()
    async with write_transaction(session):
        await bulk_insert_shows(session, seed_shows, now)

        session.add(
            AuditLog(
                show_id=None,
                booking_id=None,
                event_type="SYSTEM_SEEDED",
                actor="system",
                actor_role="SYSTEM",
                detail=f"Seeded 4 RBAC users and {len(seed_shows)} up-to-date shows across MOVIES, CONCERTS, SPORTS, and COMEDY.",
            )
        )
