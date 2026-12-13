"""Pydantic v2 request and response schemas (INR paise + JWT + RBAC)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal
from pydantic import AfterValidator, BaseModel, Field


def _force_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


UtcDatetime = Annotated[datetime, AfterValidator(_force_utc)]


# --- Authentication & RBAC ---

class LoginRequest(BaseModel):
    """Username and password credentials for JWT login."""

    username: str = Field(..., min_length=2, max_length=80)
    password: str = Field(..., min_length=4, max_length=128)


class RegisterRequest(BaseModel):
    """Self-service registration (always creates a CUSTOMER role)."""

    username: str = Field(..., min_length=3, max_length=80, pattern=r"^[a-zA-Z0-9_.-]+$")
    display_name: str = Field(..., min_length=2, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)


class UserOut(BaseModel):
    """Authenticated user profile and RBAC role."""

    id: int
    username: str
    display_name: str
    role: Literal["CUSTOMER", "AUDITOR", "ADMIN"]
    is_active: bool
    created_at: UtcDatetime


class TokenResponse(BaseModel):
    """JWT Bearer token response."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in_seconds: int
    user: UserOut


class AuthOptionsOut(BaseModel):
    """Optional sign-in features that work with the current settings."""

    google: bool
    password_reset: bool


class OAuthStartOut(BaseModel):
    """OAuth start payload with CSRF state and mode."""

    provider: Literal["google"]
    mode: Literal["external", "local_consent"]
    state: str
    authorize_url: str | None = None


class OAuthCallbackRequest(BaseModel):
    """Completes OAuth sign-in using signed CSRF state and provider code or local consent profile."""

    state: str
    code: str | None = None
    email: str | None = Field(default=None, max_length=160)
    display_name: str | None = Field(default=None, max_length=120)


class ForgotPasswordRequest(BaseModel):
    """Initiates a password reset for a username."""

    username: str = Field(..., min_length=2, max_length=80)


class ForgotPasswordOut(BaseModel):
    """Response confirming password reset initiation."""

    message: str
    dev_reset_code: str | None = None


class ResetPasswordRequest(BaseModel):
    """Completes password reset with verification code and new password."""

    username: str = Field(..., min_length=2, max_length=80)
    reset_code: str = Field(..., min_length=4, max_length=32)
    new_password: str = Field(..., min_length=6, max_length=128)


# --- Shows & Seats ---

class SeatOut(BaseModel):
    """Single seat state returned in a show seat map."""

    id: int
    show_id: int
    label: str
    row_label: str
    seat_number: int
    tier: str
    price_paise: int
    status: Literal["AVAILABLE", "HELD", "BOOKED"]
    held_by: str | None = None
    held_until: UtcDatetime | None = None
    booking_id: str | None = None


class ShowSummaryOut(BaseModel):
    """Event/show overview with live seat availability counts and District domain metadata."""

    id: int
    slug: str
    domain: Literal["MOVIES", "CONCERTS", "SPORTS", "COMEDY"]
    title: str
    category: str
    city: str
    venue: str
    format_tag: str
    starts_at: UtcDatetime
    description: str
    waiting_room_enabled: bool
    waiting_room_capacity: int
    external_source: str | None = None
    min_price_paise: int
    available_count: int
    held_count: int
    booked_count: int
    total_count: int


class CreateShowRequest(BaseModel):
    """Admin payload to publish a new up-to-date movie, concert, sports, or comedy show."""

    domain: Literal["MOVIES", "CONCERTS", "SPORTS", "COMEDY"]
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(..., min_length=2, max_length=60)
    city: str = Field(..., min_length=2, max_length=80)
    venue: str = Field(..., min_length=2, max_length=200)
    format_tag: str = Field(..., min_length=2, max_length=120)
    starts_at: datetime | None = None
    starts_in_hours: int = Field(default=24, ge=1, le=8760)
    description: str = Field(default="", max_length=500)
    vip_price_paise: int = Field(default=450000, ge=10000)
    premium_price_paise: int = Field(default=250000, ge=10000)
    standard_price_paise: int = Field(default=120000, ge=5000)
    total_seats: int = Field(default=96, ge=10, le=500)
    waiting_room_enabled: bool = False
    waiting_room_capacity: int = Field(default=25, ge=1, le=5000)


class SeatMapResponse(BaseModel):
    """Seat map payload served from Redis cache (on hit) or Postgres (on miss)."""

    show: ShowSummaryOut
    seats: list[SeatOut]
    cache_status: Literal["HIT", "MISS", "BYPASSED"]
    generated_at: UtcDatetime


# --- Bookings & Payments (authenticated via JWT) ---

class HoldSeatsRequest(BaseModel):
    """Request to hold one or more seats for the authenticated user."""

    show_id: int
    seat_ids: list[int] = Field(..., min_length=1, max_length=10)
    lock_mode: Literal["auto", "optimistic", "pessimistic"] = "auto"
    hold_ttl_seconds: int | None = Field(default=None, ge=5, le=900)


class BookingSeatOut(BaseModel):
    """Seat summary attached to a booking."""

    seat_id: int
    label: str
    tier: str
    price_paise: int


class BookingOut(BaseModel):
    """Booking response including state, seats, INR total, and hold deadline."""

    id: str
    show_id: int
    user_id: str
    status: str
    lock_strategy: str
    total_paise: int
    currency: str = "INR"
    held_until: UtcDatetime
    payment_status: str
    confirmed_at: UtcDatetime | None = None
    deduction_percent: int | None = None
    deduction_paise: int | None = None
    refund_paise: int | None = None
    cancelled_at: UtcDatetime | None = None
    created_at: UtcDatetime
    seats: list[BookingSeatOut]


class CancellationPreviewOut(BaseModel):
    """Cancellation fee breakdown, refund estimate, and Terms & Conditions."""

    booking_id: str
    show_title: str
    domain: str
    booking_status: str
    cancellable: bool
    reason: str
    hours_before_show: float
    paid_paise: int
    deduction_percent: int
    deduction_paise: int
    refund_paise: int
    terms_and_conditions: list[str]


class CancelTicketRequest(BaseModel):
    """Explicit confirmation payload acknowledging Terms & Conditions."""

    accepted_terms: bool = Field(..., description="Customer must accept cancellation T&Cs.")


class PayBookingRequest(BaseModel):
    """Initiates payment for a PENDING booking owned by the authenticated user."""

    outcome: Literal["succeed", "fail", "pending_webhook"] = "succeed"


class PaymentAttemptOut(BaseModel):
    """Result of an idempotent payment initiation."""

    id: str
    booking_id: str
    idempotency_key: str
    amount_paise: int
    currency: str = "INR"
    status: str
    gateway_reference: str
    replayed: bool = False
    booking_status: str
    payment_status: str


class WebhookPayload(BaseModel):
    """Gateway webhook delivery payload."""

    event_id: str = Field(..., min_length=1, max_length=128)
    payment_attempt_id: str
    booking_id: str
    event_type: Literal["payment.succeeded", "payment.failed"]
    sequence_no: int = 1


class WebhookResultOut(BaseModel):
    """Response summarizing how a webhook delivery was handled."""

    event_id: str
    status: Literal["processed", "duplicate_ignored", "out_of_order_ignored", "expired_ignored"]
    booking_status: str
    detail: str


class AdversarialWebhookRequest(BaseModel):
    """Triggers duplicate, delayed, or out-of-order webhooks via the mock gateway (ADMIN only)."""

    booking_id: str
    mode: Literal["duplicate_success", "out_of_order_fail_then_succeed", "delayed_after_expiry"]
    delay_ms: int = Field(default=50, ge=0, le=5000)


class AdversarialWebhookResponse(BaseModel):
    """Outcome of all simulated webhook deliveries."""

    booking_id: str
    mode: str
    deliveries: list[WebhookResultOut]
    final_booking_status: str


class WaitingRoomStatusOut(BaseModel):
    """Virtual waiting room status for flash-sale queuing."""

    show_id: int
    user_id: str
    waiting_room_enabled: bool
    admitted: bool
    position: int
    queue_length: int
    active_shoppers: int
    capacity: int


# --- Dedicated Audit Trail ---

class AuditLogOut(BaseModel):
    """Separate immutable audit record for AUDITOR and ADMIN roles."""

    id: int
    show_id: int | None
    booking_id: str | None
    event_type: str
    actor: str
    actor_role: str
    detail: str
    created_at: UtcDatetime
