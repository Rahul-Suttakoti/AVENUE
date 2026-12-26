"""Tests for database seed normalization."""

from datetime import datetime, timedelta, timezone

from app.seed import _normalize_seed_start_times


def test_stale_feed_start_times_are_shifted_relative_to_now():
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)
    seed_shows = [
        {"slug": "first", "starts_at": "2026-12-17T09:30:00+05:30"},
        {"slug": "second", "starts_at": "2026-12-18T13:00:00+05:30"},
    ]

    normalized = _normalize_seed_start_times(seed_shows, now)
    first = datetime.fromisoformat(normalized[0]["starts_at"])
    second = datetime.fromisoformat(normalized[1]["starts_at"])

    assert first > now
    assert second - first == timedelta(hours=27, minutes=30)
