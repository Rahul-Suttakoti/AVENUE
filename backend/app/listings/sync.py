"""Sync engine for the partner listings connector.

- pull:    fetch the partner's full catalog, upsert one `Show` per partner showtime, and mark
           partner shows that disappeared (or were cancelled) as REMOVED. Removed shows drop out
           of listings and stop taking new holds; existing tickets are left untouched.
- push:    send AVENUE-native shows that admins published to the partner, re-sending only the
           ones whose details or availability changed since the last push.
- webhook: apply individual changes the partner announces, between scheduled pulls.
Every run is recorded in `listing_sync_runs` for the admin status screen.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_session_factory, write_transaction
from app.services.live import publish
from app.listings.base import (
    ExternalEvent,
    ExternalShowtime,
    ExternalVenue,
    ListingChange,
    ListingsProvider,
    OutboundListing,
)
from app.listings.registry import get_listings_provider
from app.models import AuditLog, ListingPushRef, ListingSyncRun, Seat, SeatStatus, Show
from app.redis_service import get_redis_service
from app.seed import bulk_insert_shows

logger = logging.getLogger(__name__)

ACTIVE = "ACTIVE"
REMOVED = "REMOVED"

_sync_lock: asyncio.Lock | None = None


def _lock() -> asyncio.Lock:
    global _sync_lock
    if _sync_lock is None:
        _sync_lock = asyncio.Lock()
    return _sync_lock


def _utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _slug(provider_key: str, showtime_id: str) -> str:
    raw = f"partner-{provider_key}-{showtime_id}".lower()
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:120]


def _venue_label(venue: ExternalVenue) -> str:
    return f"{venue.name} · {venue.address}" if venue.address else f"{venue.name} · {venue.city}"


def _show_fields(st: ExternalShowtime, ev: ExternalEvent, venue: ExternalVenue) -> dict[str, Any]:
    return {
        "domain": ev.domain,
        "title": ev.title,
        "category": ev.category or ev.domain.title(),
        "city": venue.city,
        "venue": _venue_label(venue),
        "format_tag": ev.format_tag or ev.category or ev.domain.title(),
        "starts_at": _utc(st.starts_at),
        "description": ev.description,
    }


async def _start_run(session: AsyncSession, provider: str, direction: str, trigger: str) -> int:
    async with write_transaction(session):
        run = ListingSyncRun(provider=provider, direction=direction, trigger=trigger)
        session.add(run)
        await session.flush()
        return run.id


async def _finish_run(
    session: AsyncSession,
    run_id: int,
    *,
    status: str,
    created: int = 0,
    updated: int = 0,
    removed: int = 0,
    pushed: int = 0,
    error: str | None = None,
) -> ListingSyncRun:
    if session.in_transaction():
        await session.rollback()
    async with write_transaction(session):
        run = await session.get(ListingSyncRun, run_id)
        assert run is not None
        run.status = status
        run.created_count = created
        run.updated_count = updated
        run.removed_count = removed
        run.pushed_count = pushed
        run.error = error[:2000] if error else None
        run.finished_at = datetime.now(timezone.utc)
    return run


async def _apply_upserts(
    session: AsyncSession,
    provider_key: str,
    records: list[tuple[ExternalShowtime, ExternalEvent, ExternalVenue]],
    now: datetime,
) -> tuple[int, int, set[int]]:
    """Insert/update partner shows inside the caller's transaction.

    Returns (created, updated, show_ids_whose_seat_map_changed).
    """
    ids = [st.id for st, _, _ in records]
    existing: dict[str, Show] = {}
    if ids:
        rows = (
            await session.execute(
                select(Show).where(Show.external_source == provider_key, Show.external_id.in_(ids))
            )
        ).scalars().all()
        existing = {s.external_id: s for s in rows if s.external_id}

    created = updated = 0
    touched: set[int] = set()
    to_insert: list[dict[str, Any]] = []
    new_refs: dict[str, str] = {}

    for st, ev, venue in records:
        fields = _show_fields(st, ev, venue)
        show = existing.get(st.id)
        if show is None:
            slug = _slug(provider_key, st.id)
            if slug in new_refs.values():
                continue
            to_insert.append(
                {
                    **fields,
                    "slug": slug,
                    "starts_at": fields["starts_at"].isoformat(),
                    "vip_paise": st.vip_paise,
                    "premium_paise": st.premium_paise,
                    "standard_paise": st.standard_paise,
                    "total_seats": venue.capacity,
                    "seats_per_row": venue.seats_per_row,
                }
            )
            new_refs[st.id] = slug
            continue

        changed = False
        for name, value in fields.items():
            current = getattr(show, name)
            if name == "starts_at":
                current = _utc(current)
            if current != value:
                setattr(show, name, value)
                changed = True
        if show.external_status != ACTIVE:
            show.external_status = ACTIVE
            changed = True
        show.external_synced_at = now

        # Reprice seats that are still unsold; held/booked seats keep the price paid.
        for tier, price in (
            ("VIP", st.vip_paise),
            ("PREMIUM", st.premium_paise),
            ("STANDARD", st.standard_paise),
        ):
            res = await session.execute(
                update(Seat)
                .where(
                    Seat.show_id == show.id,
                    Seat.tier == tier,
                    Seat.status == SeatStatus.AVAILABLE.value,
                    Seat.price_paise != price,
                )
                .values(price_paise=price)
            )
            if res.rowcount:
                changed = True
                touched.add(show.id)
        if changed:
            updated += 1
            touched.add(show.id)

    if to_insert:
        created = await bulk_insert_shows(session, to_insert, now)
        for ext_id, slug in new_refs.items():
            await session.execute(
                update(Show)
                .where(Show.slug == slug)
                .values(
                    external_source=provider_key,
                    external_id=ext_id,
                    external_status=ACTIVE,
                    external_synced_at=now,
                )
            )
    return created, updated, touched


async def _mark_removed(
    session: AsyncSession, provider_key: str, showtime_ids: set[str] | None, keep: set[str], now: datetime
) -> tuple[int, set[int]]:
    """Mark partner shows REMOVED: those in `showtime_ids`, or (if None) all not in `keep`."""
    stmt = select(Show).where(
        Show.external_source == provider_key, Show.external_status != REMOVED
    )
    if showtime_ids is not None:
        stmt = stmt.where(Show.external_id.in_(showtime_ids))
    shows = (await session.execute(stmt)).scalars().all()
    count = 0
    touched: set[int] = set()
    for show in shows:
        if show.external_id in keep:
            continue
        show.external_status = REMOVED
        show.external_synced_at = now
        count += 1
        touched.add(show.id)
    return count, touched


async def _audit(session: AsyncSession, actor: str, detail: str) -> None:
    session.add(
        AuditLog(
            show_id=None,
            booking_id=None,
            event_type="PARTNER_LISTINGS_SYNCED",
            actor=actor,
            actor_role="SYSTEM" if actor == "system" else "ADMIN",
            detail=detail,
        )
    )


async def _invalidate(show_ids: set[int]) -> None:
    redis = get_redis_service()
    for show_id in show_ids:
        try:
            await redis.invalidate_seat_map(show_id)
        except Exception:  # cache only; never fail a sync over it
            logger.debug("Seat map cache invalidation failed for show %s", show_id)
    if show_ids:
        publish("shows")


async def pull_listings(
    session: AsyncSession,
    provider: ListingsProvider | None = None,
    *,
    trigger: str = "schedule",
    actor: str = "system",
) -> ListingSyncRun:
    """Pull the partner's full catalog and reconcile partner shows with it."""
    provider = provider or get_listings_provider()
    if provider is None:
        raise RuntimeError("No listings provider is configured (LISTINGS_PROVIDER=none).")

    async with _lock():
        run_id = await _start_run(session, provider.key, "PULL", trigger)
        try:
            snapshot = await provider.fetch_snapshot()
            now = datetime.now(timezone.utc)
            records: list[tuple[ExternalShowtime, ExternalEvent, ExternalVenue]] = []
            skipped = 0
            for st in snapshot.showtimes:
                if st.status != "ON_SALE":
                    continue
                ev = snapshot.events.get(st.event_id)
                venue = snapshot.venues.get(st.venue_id)
                if ev is None or venue is None:
                    skipped += 1
                    continue
                records.append((st, ev, venue))
            live_ids = {st.id for st, _, _ in records}

            async with write_transaction(session):
                created, updated, touched = await _apply_upserts(session, provider.key, records, now)
                removed, touched_removed = await _mark_removed(
                    session, provider.key, None, live_ids, now
                )
                if created or updated or removed:
                    await _audit(
                        session,
                        actor,
                        f"Partner listings pull ({provider.display_name}): {created} created, "
                        f"{updated} updated, {removed} removed"
                        + (f", {skipped} skipped (unknown event/venue)." if skipped else "."),
                    )
            await _invalidate(touched | touched_removed)
            return await _finish_run(
                session, run_id, status="SUCCESS", created=created, updated=updated, removed=removed
            )
        except Exception as exc:
            logger.exception("Partner listings pull failed")
            return await _finish_run(session, run_id, status="FAILED", error=f"{type(exc).__name__}: {exc}")


async def _outbound_candidates(session: AsyncSession) -> list[OutboundListing]:
    """AVENUE-native shows that an admin published, upcoming only.

    Shows from the bundled catalog feed are not pushed: only listings AVENUE itself owns go out.
    """
    now = datetime.now(timezone.utc)
    published_ids = select(AuditLog.show_id).where(
        AuditLog.event_type == "ADMIN_SHOW_PUBLISHED", AuditLog.show_id.is_not(None)
    )
    stmt = (
        select(
            Show,
            func.min(Seat.price_paise),
            func.count(Seat.id),
            func.sum(case((Seat.status == SeatStatus.AVAILABLE.value, 1), else_=0)),
        )
        .join(Seat, Seat.show_id == Show.id)
        .where(
            Show.external_source.is_(None),
            Show.id.in_(published_ids),
            Show.starts_at >= now - timedelta(hours=2),
        )
        .group_by(Show.id)
    )
    out: list[OutboundListing] = []
    for show, min_price, total, available in (await session.execute(stmt)).all():
        out.append(
            OutboundListing(
                show_id=show.id,
                slug=show.slug,
                title=show.title,
                domain=show.domain,
                category=show.category,
                city=show.city,
                venue=show.venue,
                format_tag=show.format_tag,
                starts_at=_utc(show.starts_at),
                description=show.description,
                min_price_paise=int(min_price or 0),
                total_seats=int(total or 0),
                available_seats=int(available or 0),
            )
        )
    return out


def _listing_hash(item: OutboundListing) -> str:
    data = {**item.__dict__, "starts_at": item.starts_at.isoformat()}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


async def push_listings(
    session: AsyncSession,
    provider: ListingsProvider | None = None,
    *,
    trigger: str = "schedule",
) -> ListingSyncRun:
    """Push new or changed admin-published AVENUE shows to the partner."""
    provider = provider or get_listings_provider()
    if provider is None:
        raise RuntimeError("No listings provider is configured (LISTINGS_PROVIDER=none).")

    async with _lock():
        run_id = await _start_run(session, provider.key, "PUSH", trigger)
        try:
            candidates = await _outbound_candidates(session)
            refs = {
                r.show_id: r
                for r in (
                    await session.execute(
                        select(ListingPushRef).where(ListingPushRef.provider == provider.key)
                    )
                ).scalars().all()
            }
            hashes = {c.show_id: _listing_hash(c) for c in candidates}
            due = [
                c for c in candidates
                if c.show_id not in refs or refs[c.show_id].payload_hash != hashes[c.show_id]
            ]
            if session.in_transaction():
                await session.rollback()

            pushed_refs = await provider.push_listings(due) if due else {}

            now = datetime.now(timezone.utc)
            async with write_transaction(session):
                for show_id, partner_ref in pushed_refs.items():
                    ref = await session.scalar(
                        select(ListingPushRef).where(
                            ListingPushRef.provider == provider.key,
                            ListingPushRef.show_id == show_id,
                        )
                    )
                    if ref is None:
                        session.add(
                            ListingPushRef(
                                provider=provider.key,
                                show_id=show_id,
                                partner_ref=partner_ref,
                                payload_hash=hashes[show_id],
                                pushed_at=now,
                            )
                        )
                    else:
                        ref.partner_ref = partner_ref
                        ref.payload_hash = hashes[show_id]
                        ref.pushed_at = now
            return await _finish_run(session, run_id, status="SUCCESS", pushed=len(pushed_refs))
        except Exception as exc:
            logger.exception("Partner listings push failed")
            return await _finish_run(session, run_id, status="FAILED", error=f"{type(exc).__name__}: {exc}")


async def apply_webhook_changes(
    session: AsyncSession, provider: ListingsProvider, changes: list[ListingChange]
) -> ListingSyncRun:
    """Apply changes announced by a verified partner webhook."""
    async with _lock():
        run_id = await _start_run(session, provider.key, "WEBHOOK", "webhook")
        try:
            # Fill in event/venue details the payload left out with one catalog fetch.
            needs_lookup = any(
                c.kind == "UPSERT" and (c.event is None or c.venue is None) for c in changes
            )
            snapshot = await provider.fetch_snapshot() if needs_lookup else None

            now = datetime.now(timezone.utc)
            records: list[tuple[ExternalShowtime, ExternalEvent, ExternalVenue]] = []
            remove_ids: set[str] = set()
            for change in changes:
                if change.kind == "REMOVE" or (
                    change.showtime is not None and change.showtime.status != "ON_SALE"
                ):
                    remove_ids.add(change.showtime_id)
                    continue
                st = change.showtime
                if st is None:
                    raise ValueError(f"Upsert for {change.showtime_id} carried no showtime.")
                ev = change.event or (snapshot.events.get(st.event_id) if snapshot else None)
                venue = change.venue or (snapshot.venues.get(st.venue_id) if snapshot else None)
                if ev is None or venue is None:
                    raise ValueError(f"Unknown event/venue for showtime {st.id}.")
                records.append((st, ev, venue))

            async with write_transaction(session):
                created, updated, touched = await _apply_upserts(session, provider.key, records, now)
                removed, touched_removed = (0, set())
                if remove_ids:
                    removed, touched_removed = await _mark_removed(
                        session, provider.key, remove_ids, set(), now
                    )
                if created or updated or removed:
                    await _audit(
                        session,
                        "system",
                        f"Partner webhook ({provider.display_name}): {created} created, "
                        f"{updated} updated, {removed} removed.",
                    )
            await _invalidate(touched | touched_removed)
            return await _finish_run(
                session, run_id, status="SUCCESS", created=created, updated=updated, removed=removed
            )
        except Exception as exc:
            logger.exception("Partner webhook apply failed")
            await _finish_run(session, run_id, status="FAILED", error=f"{type(exc).__name__}: {exc}")
            raise


def run_to_dict(run: ListingSyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "provider": run.provider,
        "direction": run.direction,
        "status": run.status,
        "trigger": run.trigger,
        "created": run.created_count,
        "updated": run.updated_count,
        "removed": run.removed_count,
        "pushed": run.pushed_count,
        "error": run.error,
        "started_at": _utc(run.started_at).isoformat() if run.started_at else None,
        "finished_at": _utc(run.finished_at).isoformat() if run.finished_at else None,
    }


async def get_listings_status(session: AsyncSession, limit: int = 15) -> dict[str, Any]:
    settings = get_settings()
    provider = get_listings_provider()
    if provider is None:
        return {"enabled": False, "provider": None, "recent_runs": []}

    counts = dict(
        (
            await session.execute(
                select(Show.external_status, func.count(Show.id))
                .where(Show.external_source == provider.key)
                .group_by(Show.external_status)
            )
        ).all()
    )
    pushed_total = await session.scalar(
        select(func.count(ListingPushRef.id)).where(ListingPushRef.provider == provider.key)
    )
    runs = (
        await session.execute(
            select(ListingSyncRun)
            .where(ListingSyncRun.provider == provider.key)
            .order_by(ListingSyncRun.id.desc())
            .limit(limit)
        )
    ).scalars().all()

    def _last(direction: str) -> dict[str, Any] | None:
        for r in runs:
            if r.direction == direction and r.status != "RUNNING":
                return run_to_dict(r)
        return None

    return {
        "enabled": True,
        "provider": {"key": provider.key, "name": provider.display_name, **provider.describe()},
        "sync_interval_seconds": settings.listings_sync_interval_seconds,
        "push_enabled": settings.listings_push_enabled,
        "webhook_url": f"/api/webhooks/listings/{provider.key}",
        "active_shows": int(counts.get(ACTIVE, 0)),
        "removed_shows": int(counts.get(REMOVED, 0)),
        "pushed_shows": int(pushed_total or 0),
        "last_pull": _last("PULL"),
        "last_push": _last("PUSH"),
        "last_webhook": _last("WEBHOOK"),
        "recent_runs": [run_to_dict(r) for r in runs],
    }


async def run_listings_sync_loop(interval_seconds: float, stop_event: asyncio.Event) -> None:
    """Scheduled job: pull (and push, if enabled) every `interval_seconds`."""
    factory = get_session_factory()
    while not stop_event.is_set():
        try:
            if get_listings_provider() is not None:
                async with factory() as session:
                    run = await pull_listings(session)
                    if run.created_count or run.updated_count or run.removed_count:
                        logger.info(
                            "Partner listings pull: created=%d updated=%d removed=%d",
                            run.created_count, run.updated_count, run.removed_count,
                        )
                    if get_settings().listings_push_enabled:
                        await push_listings(session)
        except Exception:
            logger.exception("Partner listings scheduled sync failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue
