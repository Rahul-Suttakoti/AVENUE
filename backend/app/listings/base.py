"""Provider interface for the partner listings connector.

A provider adapts one partner platform's official API to AVENUE. To plug in a real partner
once you have API access, subclass `ListingsProvider`, implement the methods below against
their API, and register it in `app/listings/registry.py`. Nothing else in the app changes.

Mapping: a partner usually models Event -> Showtime(s) at a Venue. AVENUE's `Show` row is one
bookable performance with its own seat map, so each partner *showtime* becomes one `Show`,
keyed by (`external_source`, `external_id` = showtime id).
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Mapping

Domain = Literal["MOVIES", "CONCERTS", "SPORTS", "COMEDY"]


@dataclass(frozen=True)
class ExternalVenue:
    id: str
    name: str
    city: str
    address: str = ""
    capacity: int = 96
    seats_per_row: int | None = None


@dataclass(frozen=True)
class ExternalEvent:
    id: str
    title: str
    domain: Domain
    category: str = ""
    format_tag: str = ""
    description: str = ""


@dataclass(frozen=True)
class ExternalShowtime:
    """One bookable performance: an event at a venue at a time, with tiered prices in paise."""

    id: str
    event_id: str
    venue_id: str
    starts_at: datetime  # timezone-aware
    vip_paise: int
    premium_paise: int
    standard_paise: int
    status: Literal["ON_SALE", "CANCELLED"] = "ON_SALE"


@dataclass
class ListingsSnapshot:
    """Full current catalog from a partner. Anything missing from it counts as removed."""

    venues: dict[str, ExternalVenue] = field(default_factory=dict)
    events: dict[str, ExternalEvent] = field(default_factory=dict)
    showtimes: list[ExternalShowtime] = field(default_factory=list)


@dataclass
class ListingChange:
    """One change announced by a partner webhook."""

    kind: Literal["UPSERT", "REMOVE"]
    showtime_id: str
    # For UPSERT the provider supplies the full record (from the payload or a follow-up fetch).
    showtime: ExternalShowtime | None = None
    event: ExternalEvent | None = None
    venue: ExternalVenue | None = None


@dataclass(frozen=True)
class OutboundListing:
    """An AVENUE-native show offered to the partner (the push direction)."""

    show_id: int
    slug: str
    title: str
    domain: str
    category: str
    city: str
    venue: str
    format_tag: str
    starts_at: datetime
    description: str
    min_price_paise: int
    total_seats: int
    available_seats: int


class WebhookAuthError(Exception):
    """Raised when a webhook's signature or secret does not check out."""


class ListingsProvider(abc.ABC):
    """Contract every partner adapter implements."""

    #: Stable short key stored in `shows.external_source`, e.g. "sample".
    key: str
    #: Human label for the admin screen.
    display_name: str

    @abc.abstractmethod
    async def fetch_snapshot(self) -> ListingsSnapshot:
        """Return the partner's full current catalog (venues, events, showtimes)."""

    @abc.abstractmethod
    async def push_listings(self, listings: list[OutboundListing]) -> dict[int, str]:
        """Send AVENUE-native shows to the partner. Returns {show_id: partner reference}."""

    @abc.abstractmethod
    async def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[ListingChange]:
        """Verify and decode a change webhook. Raise `WebhookAuthError` if it is not genuine."""

    def describe(self) -> dict[str, Any]:
        """Extra non-secret details for the admin status screen."""
        return {}
