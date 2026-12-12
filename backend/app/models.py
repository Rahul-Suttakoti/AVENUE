"""SQLAlchemy ORM models implementing users/RBAC, seats (INR paise), bookings, payments, and defense-in-depth constraints."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class UserRole(str, enum.Enum):
    """RBAC roles enforcing least privilege and separation of duties."""

    CUSTOMER = "CUSTOMER"
    AUDITOR = "AUDITOR"
    ADMIN = "ADMIN"


class SeatStatus(str, enum.Enum):
    """Seat state machine: AVAILABLE -> HELD -> BOOKED (or HELD -> AVAILABLE)."""

    AVAILABLE = "AVAILABLE"
    HELD = "HELD"
    BOOKED = "BOOKED"


class BookingStatus(str, enum.Enum):
    """Booking state machine: PENDING -> CONFIRMED | EXPIRED | CANCELLED."""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class BookingSeatState(str, enum.Enum):
    """Join-table state enforced by partial unique indexes at the DB layer."""

    HELD = "HELD"
    CONFIRMED = "CONFIRMED"
    RELEASED = "RELEASED"


class PaymentStatus(str, enum.Enum):
    """Payment lifecycle state for a booking."""

    UNPAID = "UNPAID"
    PROCESSING = "PROCESSING"
    PAID = "PAID"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"


class ShowDomain(str, enum.Enum):
    """District-style separate entertainment domains."""

    MOVIES = "MOVIES"
    CONCERTS = "CONCERTS"
    SPORTS = "SPORTS"
    COMEDY = "COMEDY"


class User(Base):
    """Authenticated user account with RBAC role and optional OAuth link."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(160), unique=True, nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False, default=UserRole.CUSTOMER.value)
    oauth_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    oauth_subject: Mapped[str | None] = mapped_column(String(160), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PasswordResetToken(Base):
    """Single-use, time-limited verification code for password resets."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Show(Base):
    """An event/show inside a specific District domain (Movies, Concerts, Sports, Comedy)."""

    __tablename__ = "shows"
    __table_args__ = (
        Index("ix_shows_domain_starts", "domain", "starts_at"),
        # One local show per partner listing; NULLs (AVENUE-native shows) are never equal.
        Index("uq_shows_external_ref", "external_source", "external_id", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, default=ShowDomain.MOVIES.value)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False, default="IMAX 3D")
    city: Mapped[str] = mapped_column(String(80), nullable=False, default="Mumbai")
    venue: Mapped[str] = mapped_column(String(200), nullable=False)
    format_tag: Mapped[str] = mapped_column(String(120), nullable=False, default="Hindi · 2h 30m")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    waiting_room_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    waiting_room_capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    # Partner listings connector: where a show came from and its id there.
    # All NULL for shows created in AVENUE itself.
    external_source: Mapped[str | None] = mapped_column(String(48), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    external_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    external_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    seats: Mapped[list[Seat]] = relationship(
        "Seat",
        back_populates="show",
        cascade="all, delete-orphan",
        order_by="Seat.id",
    )


class Seat(Base):
    """Individual seat inside a show. Postgres `held_until` is the source of truth."""

    __tablename__ = "seats"
    __table_args__ = (
        UniqueConstraint("show_id", "label", name="uq_show_seat_label"),
        Index("ix_seats_show_status", "show_id", "status"),
        Index("ix_seats_held_until", "status", "held_until"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), nullable=False)
    label: Mapped[str] = mapped_column(String(16), nullable=False)
    row_label: Mapped[str] = mapped_column(String(8), nullable=False)
    seat_number: Mapped[int] = mapped_column(Integer, nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="STANDARD")
    price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=SeatStatus.AVAILABLE.value)
    held_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    held_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    booking_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    show: Mapped[Show] = relationship("Show", back_populates="seats")


class Booking(Base):
    """A user's seat hold and checkout record (totals in INR paise)."""

    __tablename__ = "bookings"
    __table_args__ = (
        Index("ix_bookings_show_status", "show_id", "status"),
        Index("ix_bookings_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=BookingStatus.PENDING.value)
    lock_strategy: Mapped[str] = mapped_column(String(24), nullable=False, default="optimistic")
    total_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    held_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payment_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=PaymentStatus.UNPAID.value
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deduction_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deduction_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    refund_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    booking_seats: Mapped[list[BookingSeat]] = relationship(
        "BookingSeat", back_populates="booking", cascade="all, delete-orphan"
    )
    payment_attempts: Mapped[list[PaymentAttempt]] = relationship(
        "PaymentAttempt", back_populates="booking", cascade="all, delete-orphan"
    )


class BookingSeat(Base):
    """Layer-3 database defense: partial unique indexes guarantee at most ONE active
    or confirmed booking per seat per show even if application code has a bug.
    """

    __tablename__ = "booking_seats"
    __table_args__ = (
        Index(
            "uq_one_active_seat_per_show",
            "show_id",
            "seat_id",
            unique=True,
            sqlite_where=text("state IN ('HELD', 'CONFIRMED')"),
            postgresql_where=text("state IN ('HELD', 'CONFIRMED')"),
        ),
        Index(
            "uq_one_confirmed_booking_per_seat",
            "show_id",
            "seat_id",
            unique=True,
            sqlite_where=text("state = 'CONFIRMED'"),
            postgresql_where=text("state = 'CONFIRMED'"),
        ),
        Index("ix_booking_seats_booking_id", "booking_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), nullable=False)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id", ondelete="CASCADE"), nullable=False)
    booking_id: Mapped[str] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(String(20), nullable=False, default=BookingSeatState.HELD.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    booking: Mapped[Booking] = relationship("Booking", back_populates="booking_seats")


class PaymentAttempt(Base):
    """Idempotent payment attempt record keyed by caller's Idempotency-Key (amount in INR paise)."""

    __tablename__ = "payment_attempts"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_payment_idempotency_key"),
        Index("ix_payment_attempts_booking_id", "booking_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    booking_id: Mapped[str] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="INITIATED")
    gateway_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    booking: Mapped[Booking] = relationship("Booking", back_populates="payment_attempts")


class WebhookEvent(Base):
    """Stores processed gateway webhook IDs to make webhook handling strictly idempotent."""

    __tablename__ = "webhook_events"
    __table_args__ = (UniqueConstraint("event_id", name="uq_webhook_event_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payment_attempt_id: Mapped[str] = mapped_column(String(36), nullable=False)
    booking_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(Base):
    """Separate immutable audit trail for compliance, security, and state-transition tracking."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_created", "created_at"),
        Index("ix_audit_logs_event_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    show_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    booking_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    actor_role: Mapped[str] = mapped_column(String(24), nullable=False, default="SYSTEM")
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ListingSyncRun(Base):
    """One run of the partner listings connector (pull, push, or webhook)."""

    __tablename__ = "listing_sync_runs"
    __table_args__ = (Index("ix_listing_sync_runs_provider_started", "provider", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # PULL | PUSH | WEBHOOK
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    trigger: Mapped[str] = mapped_column(String(48), nullable=False, default="schedule")
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    removed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pushed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ListingPushRef(Base):
    """Tracks AVENUE-native shows pushed out to a partner, so only changes are re-sent."""

    __tablename__ = "listing_push_refs"
    __table_args__ = (UniqueConstraint("provider", "show_id", name="uq_listing_push_provider_show"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    show_id: Mapped[int] = mapped_column(ForeignKey("shows.id", ondelete="CASCADE"), nullable=False)
    partner_ref: Mapped[str] = mapped_column(String(160), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pushed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
