"""Additive, idempotent schema upgrade for databases created before the listings connector.

The app builds tables with `Base.metadata.create_all`, which creates new tables but never adds
columns to an existing one. Databases created that way (such as a local `seat_booking.db`) get
the partner columns here. Alembic users get the same change from `0002_partner_listings`.
"""

from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

_SHOW_COLUMNS: dict[str, str] = {
    "external_source": "VARCHAR(48)",
    "external_id": "VARCHAR(160)",
    "external_status": "VARCHAR(16)",
    "external_synced_at": "TIMESTAMP WITH TIME ZONE",
}


async def ensure_listing_columns(engine: AsyncEngine) -> list[str]:
    """Add any missing partner columns/index to `shows`. Returns the columns it added."""
    async with engine.begin() as conn:
        existing = await conn.run_sync(
            lambda sync_conn: {c["name"] for c in inspect(sync_conn).get_columns("shows")}
        )
        added: list[str] = []
        for name, ddl_type in _SHOW_COLUMNS.items():
            if name not in existing:
                if conn.dialect.name == "sqlite" and ddl_type.startswith("TIMESTAMP"):
                    ddl_type = "DATETIME"
                await conn.execute(text(f"ALTER TABLE shows ADD COLUMN {name} {ddl_type}"))
                added.append(name)
        await conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_shows_external_ref "
                "ON shows (external_source, external_id)"
            )
        )
    return added
