"""Prometheus metrics for bookings, conflicts, expirations, cache hits, and webhooks."""

from prometheus_client import Counter, Histogram

HOLD_ATTEMPTS_TOTAL = Counter(
    "seat_hold_attempts_total",
    "Total seat hold attempts partitioned by lock strategy and outcome.",
    ["strategy", "outcome"],
)

BOOKINGS_CONFIRMED_TOTAL = Counter(
    "bookings_confirmed_total",
    "Total bookings successfully confirmed.",
)

HOLDS_EXPIRED_TOTAL = Counter(
    "seat_holds_expired_total",
    "Total seat holds expired by the sweeper or inline checks.",
)

WEBHOOK_EVENTS_TOTAL = Counter(
    "payment_webhook_events_total",
    "Webhook deliveries partitioned by processing result.",
    ["result"],
)

SEAT_MAP_CACHE_TOTAL = Counter(
    "seat_map_cache_total",
    "Seat map read requests partitioned by cache status (HIT, MISS, BYPASSED).",
    ["status"],
)

HOLD_LATENCY_SECONDS = Histogram(
    "seat_hold_latency_seconds",
    "Latency of seat hold operations in seconds.",
    ["strategy"],
    buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
)
