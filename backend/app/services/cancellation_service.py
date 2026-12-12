"""Ticket cancellation policy, deduction slabs, and Terms & Conditions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.models import Booking, BookingStatus, Show
from app.schemas import CancellationPreviewOut


@dataclass(frozen=True)
class CancellationQuote:
    cancellable: bool
    reason: str
    hours_before_show: float
    deduction_percent: int
    deduction_paise: int
    refund_paise: int
    terms_and_conditions: list[str]


def _movie_comedy_terms() -> list[str]:
    return [
        "More than 24 hours before showtime: 10% cancellation fee (90% refund).",
        "Between 2 hours and 24 hours before showtime: 25% cancellation fee (75% refund).",
        "Between 20 minutes and 2 hours before showtime: 50% cancellation fee (50% refund).",
        "Within 20 minutes of showtime (or after start): Non-cancellable (0% refund).",
        "All seats in a confirmed booking are cancelled together and immediately freed for public booking.",
        "Refunds are credited back to the original payment method within 5-7 business days.",
    ]


def _concert_sports_terms() -> list[str]:
    return [
        "More than 7 days before the event: 15% cancellation fee (85% refund).",
        "Between 48 hours and 7 days before the event: 35% cancellation fee (65% refund).",
        "Within 48 hours of the event (or after gates open): Non-cancellable (0% refund).",
        "All seats in a confirmed booking are cancelled together and immediately freed for public booking.",
        "Refunds are credited back to the original payment method within 5-7 business days.",
    ]


def evaluate_cancellation(
    booking: Booking, show: Show, now: datetime
) -> CancellationQuote:
    """Compute deduction %, INR deduction/refund, eligibility, and terms."""
    starts_at = (
        show.starts_at.replace(tzinfo=timezone.utc)
        if show.starts_at.tzinfo is None
        else show.starts_at.astimezone(timezone.utc)
    )
    hours_before = (starts_at - now).total_seconds() / 3600.0
    domain = show.domain
    terms = (
        _concert_sports_terms()
        if domain in ("CONCERTS", "SPORTS")
        else _movie_comedy_terms()
    )

    if booking.status == BookingStatus.PENDING.value:
        return CancellationQuote(
            cancellable=True,
            reason="Unpaid seat reservation can be cancelled at zero fee.",
            hours_before_show=round(hours_before, 2),
            deduction_percent=0,
            deduction_paise=0,
            refund_paise=0,
            terms_and_conditions=[
                "Unpaid seat reservations expire automatically after 5 minutes or can be released manually with zero charge."
            ],
        )

    if booking.status != BookingStatus.CONFIRMED.value:
        return CancellationQuote(
            cancellable=False,
            reason=f"Booking is {booking.status.lower()} and cannot be cancelled.",
            hours_before_show=round(hours_before, 2),
            deduction_percent=100,
            deduction_paise=booking.total_paise,
            refund_paise=0,
            terms_and_conditions=terms,
        )

    if domain in ("CONCERTS", "SPORTS"):
        if hours_before < 48.0:
            return CancellationQuote(
                cancellable=False,
                reason="Sports & Concert tickets cannot be cancelled within 48 hours of the event.",
                hours_before_show=round(hours_before, 2),
                deduction_percent=100,
                deduction_paise=booking.total_paise,
                refund_paise=0,
                terms_and_conditions=terms,
            )
        deduction_pct = 15 if hours_before >= 168.0 else 35
    else:
        if hours_before < (20.0 / 60.0):
            return CancellationQuote(
                cancellable=False,
                reason="Tickets cannot be cancelled within 20 minutes of showtime.",
                hours_before_show=round(hours_before, 2),
                deduction_percent=100,
                deduction_paise=booking.total_paise,
                refund_paise=0,
                terms_and_conditions=terms,
            )
        if hours_before >= 24.0:
            deduction_pct = 10
        elif hours_before >= 2.0:
            deduction_pct = 25
        else:
            deduction_pct = 50

    deduction_paise = (booking.total_paise * deduction_pct + 50) // 100
    refund_paise = max(0, booking.total_paise - deduction_paise)
    return CancellationQuote(
        cancellable=True,
        reason=(
            f"Eligible for cancellation with {deduction_pct}% fee deduction "
            f"({100 - deduction_pct}% refund)."
        ),
        hours_before_show=round(hours_before, 2),
        deduction_percent=deduction_pct,
        deduction_paise=deduction_paise,
        refund_paise=refund_paise,
        terms_and_conditions=terms,
    )


def build_preview_out(
    booking: Booking, show: Show, quote: CancellationQuote
) -> CancellationPreviewOut:
    return CancellationPreviewOut(
        booking_id=booking.id,
        show_title=show.title,
        domain=show.domain,
        booking_status=booking.status,
        cancellable=quote.cancellable,
        reason=quote.reason,
        hours_before_show=quote.hours_before_show,
        paid_paise=booking.total_paise,
        deduction_percent=quote.deduction_percent,
        deduction_paise=quote.deduction_paise,
        refund_paise=quote.refund_paise,
        terms_and_conditions=quote.terms_and_conditions,
    )
