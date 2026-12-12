"""Which listings providers exist and which one is active.

To add a real partner: write `app/listings/<partner>.py` subclassing `ListingsProvider`,
add a builder below, and set LISTINGS_PROVIDER=<key> (plus its credentials) in `.env`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from app.config import Settings, get_settings
from app.listings.base import ListingsProvider
from app.listings.sample import SampleListingsProvider


def _build_sample(settings: Settings) -> ListingsProvider:
    return SampleListingsProvider(
        fixture_path=Path(settings.listings_sample_fixture_path)
        if settings.listings_sample_fixture_path
        else None,
        outbox_path=Path(settings.listings_sample_outbox_path),
        webhook_secret=settings.listings_webhook_secret,
    )


PROVIDER_BUILDERS: dict[str, Callable[[Settings], ListingsProvider]] = {
    "sample": _build_sample,
}

_override: ListingsProvider | None = None


def get_listings_provider() -> ListingsProvider | None:
    """Active provider, or None when LISTINGS_PROVIDER is empty/"none"."""
    if _override is not None:
        return _override
    key = (get_settings().listings_provider or "").strip().lower()
    if not key or key == "none":
        return None
    builder = PROVIDER_BUILDERS.get(key)
    if builder is None:
        raise ValueError(f"Unknown LISTINGS_PROVIDER {key!r}. Known: {sorted(PROVIDER_BUILDERS)}")
    return builder(get_settings())


def set_provider_override(provider: ListingsProvider | None) -> None:
    """Test hook: force a specific provider instance."""
    global _override
    _override = provider
