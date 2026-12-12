"""Partner listings connector: external refs on shows, sync run log, push refs.

Revision ID: 0002_partner_listings
Revises: 0001_initial_schema
Create Date: 2026-12-12 21:45:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_partner_listings"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("shows") as batch:
        batch.add_column(sa.Column("external_source", sa.String(length=48), nullable=True))
        batch.add_column(sa.Column("external_id", sa.String(length=160), nullable=True))
        batch.add_column(sa.Column("external_status", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("external_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_shows_external_ref", "shows", ["external_source", "external_id"], unique=True
    )

    op.create_table(
        "listing_sync_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("trigger", sa.String(length=48), nullable=False),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("updated_count", sa.Integer(), nullable=False),
        sa.Column("removed_count", sa.Integer(), nullable=False),
        sa.Column("pushed_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_listing_sync_runs_provider_started",
        "listing_sync_runs",
        ["provider", "started_at"],
    )

    op.create_table(
        "listing_push_refs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False),
        sa.Column("show_id", sa.Integer(), nullable=False),
        sa.Column("partner_ref", sa.String(length=160), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["show_id"], ["shows.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "show_id", name="uq_listing_push_provider_show"),
    )


def downgrade() -> None:
    op.drop_table("listing_push_refs")
    op.drop_index("ix_listing_sync_runs_provider_started", table_name="listing_sync_runs")
    op.drop_table("listing_sync_runs")
    op.drop_index("uq_shows_external_ref", table_name="shows")
    with op.batch_alter_table("shows") as batch:
        batch.drop_column("external_synced_at")
        batch.drop_column("external_status")
        batch.drop_column("external_id")
        batch.drop_column("external_source")
