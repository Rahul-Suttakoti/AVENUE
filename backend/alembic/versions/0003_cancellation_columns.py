"""Add cancellation/refund columns on bookings that the models already use.

Revision ID: 0003_cancellation_columns
Revises: 0002_partner_listings
Create Date: 2026-12-12
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_cancellation_columns"
down_revision: Union[str, Sequence[str], None] = "0002_partner_listings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("deduction_percent", sa.Integer()),
    ("deduction_paise", sa.Integer()),
    ("refund_paise", sa.Integer()),
    ("cancelled_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("bookings")}
    for name, col_type in _COLUMNS:
        if name not in existing:
            op.add_column("bookings", sa.Column(name, col_type, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("bookings", name)
