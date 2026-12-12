"""Idempotent payment processing and mock payment gateway with adversarial webhooks."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import write_transaction
from app.locking import (
    HoldExpiredError,
    SeatBookingError,
    SeatNotFoundError,
    confirm_booking_in_transaction,
    expire_single_booking_in_transaction,
)
from app.metrics import BOOKINGS_CONFIRMED_TOTAL, WEBHOOK_EVENTS_TOTAL
from app.models import (
    AuditLog,
    Booking,
    BookingStatus,
    PaymentAttempt,
    PaymentStatus,
    WebhookEvent,
)
from app.redis_service import RedisService, get_redis_service
from app.schemas import (
    AdversarialWebhookResponse,
    PaymentAttemptOut,
    WebhookPayload,
    WebhookResultOut,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def initiate_payment(
    session: AsyncSession,
    *,
    booking_id: str,
    user_id: str,
    idempotency_key: str,
    outcome: str = "succeed",
    redis: RedisService | None = None,
) -> PaymentAttemptOut:
    """Process or replay a payment attempt using an explicit Idempotency-Key.

    If the user double-clicks "Pay" or retries after a network timeout with the same
    Idempotency-Key, the previously recorded PaymentAttempt is returned without
    double-charging or double-confirming.
    """
    now = datetime.now(timezone.utc)
    expired_during_check = False
    target_show_id: int | None = None

    # Fast check for an existing payment attempt with this idempotency key
    existing = (
        await session.execute(
            select(PaymentAttempt).where(PaymentAttempt.idempotency_key == idempotency_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        booking = (
            await session.execute(select(Booking).where(Booking.id == existing.booking_id))
        ).scalar_one()
        return PaymentAttemptOut(
            id=existing.id,
            booking_id=existing.booking_id,
            idempotency_key=existing.idempotency_key,
            amount_paise=existing.amount_paise,
            currency="INR",
            status=existing.status,
            gateway_reference=existing.gateway_reference,
            replayed=True,
            booking_status=booking.status,
            payment_status=booking.payment_status,
        )

    async with write_transaction(session):
        # Re-check inside write transaction in case two identical requests raced
        existing_in_tx = (
            await session.execute(
                select(PaymentAttempt).where(PaymentAttempt.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing_in_tx is not None:
            booking = (
                await session.execute(select(Booking).where(Booking.id == existing_in_tx.booking_id))
            ).scalar_one()
            return PaymentAttemptOut(
                id=existing_in_tx.id,
                booking_id=existing_in_tx.booking_id,
                idempotency_key=existing_in_tx.idempotency_key,
                amount_paise=existing_in_tx.amount_paise,
                currency="INR",
                status=existing_in_tx.status,
                gateway_reference=existing_in_tx.gateway_reference,
                replayed=True,
                booking_status=booking.status,
                payment_status=booking.payment_status,
            )

        dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
        stmt = select(Booking).where(Booking.id == booking_id)
        if dialect != "sqlite":
            stmt = stmt.with_for_update()

        booking = (await session.execute(stmt)).scalar_one_or_none()
        if booking is None:
            raise SeatNotFoundError(f"Booking {booking_id} not found.")
        if booking.user_id != user_id:
            raise SeatBookingError("You can only pay for your own booking.", status_code=403)
        if booking.status == BookingStatus.CONFIRMED.value:
            raise SeatBookingError("Booking is already confirmed.", status_code=409)
        if booking.status in (BookingStatus.EXPIRED.value, BookingStatus.CANCELLED.value):
            raise HoldExpiredError("Booking has already expired or been cancelled.")

        target_show_id = booking.show_id

        # Persist expiry cleanly if held_until has already passed
        if _ensure_utc(booking.held_until) <= now:
            await expire_single_booking_in_transaction(session, booking, now)
            expired_during_check = True
        else:
            attempt = PaymentAttempt(
                booking_id=booking.id,
                idempotency_key=idempotency_key,
                amount_paise=booking.total_paise,
                status="INITIATED",
                gateway_reference=f"gw_{uuid.uuid4().hex[:14]}",
            )
            session.add(attempt)
            booking.payment_status = PaymentStatus.PROCESSING.value
            booking.updated_at = now
            await session.flush()

            if outcome == "succeed":
                attempt.status = "SUCCEEDED"
                await confirm_booking_in_transaction(session, booking_id=booking.id, now=now)
                BOOKINGS_CONFIRMED_TOTAL.inc()
            elif outcome == "fail":
                attempt.status = "FAILED"
                await expire_single_booking_in_transaction(session, booking, now, cancelled=True)
                session.add(
                    AuditLog(
                        show_id=booking.show_id,
                        booking_id=booking.id,
                        event_type="PAYMENT_FAILED",
                        actor=user_id,
                        actor_role="CUSTOMER",
                        detail=f"Payment attempt {attempt.gateway_reference} failed; seats released.",
                    )
                )
            else:
                # pending_webhook: leaves booking PENDING / PROCESSING until webhook arrives
                session.add(
                    AuditLog(
                        show_id=booking.show_id,
                        booking_id=booking.id,
                        event_type="PAYMENT_INITIATED",
                        actor=user_id,
                        actor_role="CUSTOMER",
                        detail=f"Payment {attempt.gateway_reference} awaiting gateway webhook.",
                    )
                )

    cache = redis or get_redis_service()
    if target_show_id is not None:
        await cache.invalidate_seat_map(target_show_id)

    if expired_during_check:
        raise HoldExpiredError()

    return PaymentAttemptOut(
        id=attempt.id,
        booking_id=booking.id,
        idempotency_key=attempt.idempotency_key,
        amount_paise=attempt.amount_paise,
        currency="INR",
        status=attempt.status,
        gateway_reference=attempt.gateway_reference,
        replayed=False,
        booking_status=booking.status,
        payment_status=booking.payment_status,
    )


async def process_payment_webhook(
    session: AsyncSession,
    payload: WebhookPayload,
    *,
    redis: RedisService | None = None,
) -> WebhookResultOut:
    """Process a gateway webhook idempotently, handling duplicates and out-of-order events."""
    now = datetime.now(timezone.utc)
    target_show_id: int | None = None

    # Check duplicate event_id first
    already_seen = (
        await session.execute(
            select(WebhookEvent).where(WebhookEvent.event_id == payload.event_id)
        )
    ).scalar_one_or_none()
    if already_seen is not None:
        booking = (
            await session.execute(select(Booking).where(Booking.id == payload.booking_id))
        ).scalar_one_or_none()
        WEBHOOK_EVENTS_TOTAL.labels(result="duplicate_ignored").inc()
        return WebhookResultOut(
            event_id=payload.event_id,
            status="duplicate_ignored",
            booking_status=booking.status if booking else "UNKNOWN",
            detail=f"Duplicate webhook event {payload.event_id} safely ignored.",
        )

    async with write_transaction(session):
        dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
        stmt = select(Booking).where(Booking.id == payload.booking_id)
        if dialect != "sqlite":
            stmt = stmt.with_for_update()

        booking = (await session.execute(stmt)).scalar_one_or_none()
        if booking is None:
            raise SeatNotFoundError(f"Booking {payload.booking_id} not found.")
        target_show_id = booking.show_id

        # Record event_id inside the same transaction; unique constraint blocks concurrent duplicates
        event_row = WebhookEvent(
            event_id=payload.event_id,
            payment_attempt_id=payload.payment_attempt_id,
            booking_id=payload.booking_id,
            event_type=payload.event_type,
            sequence_no=payload.sequence_no,
            payload_json=payload.model_dump_json(),
        )
        session.add(event_row)
        try:
            await session.flush()
        except IntegrityError:
            WEBHOOK_EVENTS_TOTAL.labels(result="duplicate_ignored").inc()
            return WebhookResultOut(
                event_id=payload.event_id,
                status="duplicate_ignored",
                booking_status=booking.status,
                detail=f"Concurrent duplicate webhook {payload.event_id} rejected by unique constraint.",
            )

        # Out-of-order guard: if booking is already CONFIRMED, a stale/late failure webhook cannot unbook it
        if booking.status == BookingStatus.CONFIRMED.value:
            WEBHOOK_EVENTS_TOTAL.labels(result="out_of_order_ignored").inc()
            session.add(
                AuditLog(
                    show_id=booking.show_id,
                    booking_id=booking.id,
                    event_type="WEBHOOK_OUT_OF_ORDER",
                    actor="gateway",
                    actor_role="GATEWAY",
                    detail=f"Ignored {payload.event_type} ({payload.event_id}): booking already CONFIRMED.",
                )
            )
            return WebhookResultOut(
                event_id=payload.event_id,
                status="out_of_order_ignored",
                booking_status=booking.status,
                detail="Booking already CONFIRMED; late/out-of-order webhook ignored.",
            )

        # Check highest sequence_no already processed for this booking
        prior_max_seq = (
            await session.execute(
                select(WebhookEvent.sequence_no)
                .where(
                    WebhookEvent.booking_id == booking.id,
                    WebhookEvent.event_id != payload.event_id,
                )
                .order_by(WebhookEvent.sequence_no.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        if prior_max_seq is not None and payload.sequence_no < prior_max_seq:
            WEBHOOK_EVENTS_TOTAL.labels(result="out_of_order_ignored").inc()
            session.add(
                AuditLog(
                    show_id=booking.show_id,
                    booking_id=booking.id,
                    event_type="WEBHOOK_OUT_OF_ORDER",
                    actor="gateway",
                    actor_role="GATEWAY",
                    detail=(
                        f"Ignored out-of-order webhook seq={payload.sequence_no} "
                        f"(already processed seq={prior_max_seq})."
                    ),
                )
            )
            return WebhookResultOut(
                event_id=payload.event_id,
                status="out_of_order_ignored",
                booking_status=booking.status,
                detail=f"Sequence {payload.sequence_no} is older than processed sequence {prior_max_seq}.",
            )

        attempt = (
            await session.execute(
                select(PaymentAttempt).where(PaymentAttempt.id == payload.payment_attempt_id)
            )
        ).scalar_one_or_none()

        if booking.status in (BookingStatus.EXPIRED.value, BookingStatus.CANCELLED.value):
            WEBHOOK_EVENTS_TOTAL.labels(result="expired_ignored").inc()
            session.add(
                AuditLog(
                    show_id=booking.show_id,
                    booking_id=booking.id,
                    event_type="WEBHOOK_EXPIRED_IGNORED",
                    actor="gateway",
                    actor_role="GATEWAY",
                    detail=f"Webhook {payload.event_id} arrived after booking became {booking.status}.",
                )
            )
            return WebhookResultOut(
                event_id=payload.event_id,
                status="expired_ignored",
                booking_status=booking.status,
                detail=f"Booking is already {booking.status}; seats cannot be re-claimed by late webhook.",
            )

        if _ensure_utc(booking.held_until) <= now:
            await expire_single_booking_in_transaction(session, booking, now)
            if attempt is not None:
                attempt.status = "FAILED"
            WEBHOOK_EVENTS_TOTAL.labels(result="expired_ignored").inc()
            result = WebhookResultOut(
                event_id=payload.event_id,
                status="expired_ignored",
                booking_status=booking.status,
                detail="Hold expired before payment webhook arrived; seats released.",
            )
        elif payload.event_type == "payment.succeeded":
            if attempt is not None:
                attempt.status = "SUCCEEDED"
            await confirm_booking_in_transaction(session, booking_id=booking.id, now=now)
            BOOKINGS_CONFIRMED_TOTAL.inc()
            WEBHOOK_EVENTS_TOTAL.labels(result="processed").inc()
            result = WebhookResultOut(
                event_id=payload.event_id,
                status="processed",
                booking_status=booking.status,
                detail=f"Webhook {payload.event_id} confirmed booking and permanently booked seats.",
            )
        else:
            if attempt is not None:
                attempt.status = "FAILED"
            await expire_single_booking_in_transaction(session, booking, now, cancelled=True)
            WEBHOOK_EVENTS_TOTAL.labels(result="processed").inc()
            result = WebhookResultOut(
                event_id=payload.event_id,
                status="processed",
                booking_status=booking.status,
                detail=f"Webhook {payload.event_id} recorded payment failure and released seats.",
            )

    cache = redis or get_redis_service()
    if target_show_id is not None:
        await cache.invalidate_seat_map(target_show_id)

    return result


async def simulate_adversarial_webhooks(
    session: AsyncSession,
    *,
    booking_id: str,
    mode: str,
    delay_ms: int = 50,
    redis: RedisService | None = None,
) -> AdversarialWebhookResponse:
    """Mock payment gateway helper that sends duplicate, delayed, or out-of-order webhooks."""
    booking = (
        await session.execute(select(Booking).where(Booking.id == booking_id))
    ).scalar_one_or_none()
    if booking is None:
        raise SeatNotFoundError(f"Booking {booking_id} not found.")

    # Ensure there is a payment attempt to attach webhooks to
    attempt = (
        await session.execute(
            select(PaymentAttempt)
            .where(PaymentAttempt.booking_id == booking.id)
            .order_by(PaymentAttempt.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if attempt is None:
        pay_res = await initiate_payment(
            session,
            booking_id=booking.id,
            user_id=booking.user_id,
            idempotency_key=f"adv-{booking.id}-{uuid.uuid4().hex[:8]}",
            outcome="pending_webhook",
            redis=redis,
        )
        attempt_id = pay_res.id
    else:
        attempt_id = attempt.id

    deliveries: list[WebhookResultOut] = []

    if mode == "duplicate_success":
        shared_event_id = f"evt_dup_{uuid.uuid4().hex[:10]}"
        for _ in range(3):
            res = await process_payment_webhook(
                session,
                WebhookPayload(
                    event_id=shared_event_id,
                    payment_attempt_id=attempt_id,
                    booking_id=booking.id,
                    event_type="payment.succeeded",
                    sequence_no=1,
                ),
                redis=redis,
            )
            deliveries.append(res)
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)

    elif mode == "out_of_order_fail_then_succeed":
        # Newer success (seq=2) arrives BEFORE older retry-failure (seq=1)
        first = await process_payment_webhook(
            session,
            WebhookPayload(
                event_id=f"evt_ooo_ok_{uuid.uuid4().hex[:8]}",
                payment_attempt_id=attempt_id,
                booking_id=booking.id,
                event_type="payment.succeeded",
                sequence_no=2,
            ),
            redis=redis,
        )
        deliveries.append(first)
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        second = await process_payment_webhook(
            session,
            WebhookPayload(
                event_id=f"evt_ooo_stale_{uuid.uuid4().hex[:8]}",
                payment_attempt_id=attempt_id,
                booking_id=booking.id,
                event_type="payment.failed",
                sequence_no=1,
            ),
            redis=redis,
        )
        deliveries.append(second)

    else:  # delayed_after_expiry
        # Force booking held_until into the past to simulate delayed webhook arrival
        async with write_transaction(session):
            b_row = (
                await session.execute(select(Booking).where(Booking.id == booking.id))
            ).scalar_one()
            b_row.held_until = datetime(2020, 1, 1, tzinfo=timezone.utc)
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)
        delayed = await process_payment_webhook(
            session,
            WebhookPayload(
                event_id=f"evt_late_{uuid.uuid4().hex[:8]}",
                payment_attempt_id=attempt_id,
                booking_id=booking.id,
                event_type="payment.succeeded",
                sequence_no=1,
            ),
            redis=redis,
        )
        deliveries.append(delayed)

    refreshed = (
        await session.execute(select(Booking).where(Booking.id == booking.id))
    ).scalar_one()
    return AdversarialWebhookResponse(
        booking_id=booking.id,
        mode=mode,
        deliveries=deliveries,
        final_booking_status=refreshed.status,
    )
