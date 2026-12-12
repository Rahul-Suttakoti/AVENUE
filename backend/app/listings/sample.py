"""SAMPLE listings provider: a fake partner backed by a local JSON fixture.

It needs no credentials and exercises the whole connector end to end:
- pull: reads `app/data/partner_sample_listings.json` on every sync (edit it to see changes),
- push: appends outbound listings to a local outbox file instead of calling a partner,
- webhooks: accepts HMAC-SHA256 signed change notifications, like most real partners send.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from app.listings.base import (
    ExternalEvent,
    ExternalShowtime,
    ExternalVenue,
    ListingChange,
    ListingsProvider,
    ListingsSnapshot,
    OutboundListing,
    WebhookAuthError,
)

DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / "data" / "partner_sample_listings.json"
IST = timezone(timedelta(hours=5, minutes=30))
SIGNATURE_HEADER = "x-listings-signature"


def sign_payload(secret: str, body: bytes) -> str:
    """Signature value a partner would send in `X-Listings-Signature`."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _venue(raw: Mapping[str, Any]) -> ExternalVenue:
    return ExternalVenue(
        id=str(raw["id"]),
        name=str(raw["name"]),
        city=str(raw["city"]),
        address=str(raw.get("address", "")),
        capacity=int(raw.get("capacity", 96)),
        seats_per_row=int(raw["seats_per_row"]) if raw.get("seats_per_row") else None,
    )


def _event(raw: Mapping[str, Any]) -> ExternalEvent:
    return ExternalEvent(
        id=str(raw["id"]),
        title=str(raw["title"]),
        domain=raw["domain"],
        category=str(raw.get("category", "")),
        format_tag=str(raw.get("format_tag", "")),
        description=str(raw.get("description", "")),
    )


def _starts_at(raw: Mapping[str, Any], today: date) -> datetime:
    if raw.get("starts_at"):
        parsed = datetime.fromisoformat(str(raw["starts_at"]))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)
    hh, mm = (int(x) for x in str(raw.get("time", "19:00")).split(":"))
    local_day = today + timedelta(days=int(raw.get("day_offset", 1)))
    return datetime.combine(local_day, time(hh, mm), tzinfo=IST)


def _showtime(raw: Mapping[str, Any], today: date) -> ExternalShowtime:
    return ExternalShowtime(
        id=str(raw["id"]),
        event_id=str(raw["event_id"]),
        venue_id=str(raw["venue_id"]),
        starts_at=_starts_at(raw, today).astimezone(timezone.utc),
        vip_paise=int(raw["vip_paise"]),
        premium_paise=int(raw["premium_paise"]),
        standard_paise=int(raw["standard_paise"]),
        status=str(raw.get("status", "ON_SALE")).upper(),  # type: ignore[arg-type]
    )


class SampleListingsProvider(ListingsProvider):
    key = "sample"
    display_name = "Sample partner (fixture data)"

    def __init__(
        self,
        *,
        fixture_path: Path | None = None,
        outbox_path: Path | None = None,
        webhook_secret: str = "",
    ) -> None:
        self.fixture_path = fixture_path or DEFAULT_FIXTURE
        self.outbox_path = outbox_path or Path("sample_partner_outbox.json")
        self.webhook_secret = webhook_secret

    def _today(self) -> date:
        return datetime.now(IST).date()

    async def fetch_snapshot(self) -> ListingsSnapshot:
        raw = await asyncio.to_thread(lambda: json.loads(self.fixture_path.read_text("utf-8")))
        today = self._today()
        return ListingsSnapshot(
            venues={v.id: v for v in map(_venue, raw.get("venues", []))},
            events={e.id: e for e in map(_event, raw.get("events", []))},
            showtimes=[_showtime(s, today) for s in raw.get("showtimes", [])],
        )

    async def push_listings(self, listings: list[OutboundListing]) -> dict[int, str]:
        if not listings:
            return {}

        def _write() -> dict[int, str]:
            outbox: dict[str, Any] = {"listings": {}}
            if self.outbox_path.exists():
                try:
                    outbox = json.loads(self.outbox_path.read_text("utf-8"))
                except json.JSONDecodeError:
                    pass
            refs: dict[int, str] = {}
            for item in listings:
                ref = f"sample-avenue-{item.show_id}"
                outbox.setdefault("listings", {})[ref] = {
                    **{k: v for k, v in item.__dict__.items() if k != "starts_at"},
                    "starts_at": item.starts_at.isoformat(),
                    "received_at": datetime.now(timezone.utc).isoformat(),
                }
                refs[item.show_id] = ref
            self.outbox_path.write_text(json.dumps(outbox, indent=2), "utf-8")
            return refs

        return await asyncio.to_thread(_write)

    async def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[ListingChange]:
        lowered = {k.lower(): v for k, v in headers.items()}
        given = lowered.get(SIGNATURE_HEADER, "")
        expected = sign_payload(self.webhook_secret, body)
        if not self.webhook_secret or not hmac.compare_digest(given, expected):
            raise WebhookAuthError("Invalid or missing X-Listings-Signature.")

        try:
            payload = json.loads(body or b"{}")
        except json.JSONDecodeError as exc:
            raise ValueError("Webhook body is not valid JSON.") from exc
        items = payload.get("changes") if isinstance(payload.get("changes"), list) else [payload]

        today = self._today()
        changes: list[ListingChange] = []
        for item in items:
            kind = str(item.get("type", "")).lower()
            if kind in ("showtime.removed", "showtime.cancelled"):
                sid = str(item.get("showtime_id") or (item.get("showtime") or {}).get("id"))
                changes.append(ListingChange(kind="REMOVE", showtime_id=sid))
            elif kind in ("showtime.created", "showtime.updated", "showtime.upserted"):
                st = _showtime(item["showtime"], today)
                changes.append(
                    ListingChange(
                        kind="UPSERT",
                        showtime_id=st.id,
                        showtime=st,
                        event=_event(item["event"]) if item.get("event") else None,
                        venue=_venue(item["venue"]) if item.get("venue") else None,
                    )
                )
            else:
                raise ValueError(f"Unsupported webhook type: {item.get('type')!r}")
        return changes

    def describe(self) -> dict[str, Any]:
        return {
            "fixture_file": str(self.fixture_path),
            "outbox_file": str(self.outbox_path.resolve()),
            "webhook_signature_header": "X-Listings-Signature: sha256=<hmac of body>",
        }
