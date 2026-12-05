"""P0005.2: lifecycle flags for master data that business facts already reference.

UoMs, conversions, packaging specs, lots and serials had no way to be retired, so the only
options were "usable forever" or deletion - and deletion would break the history that
references them. Each table gains `active`, which stops *new* business use while leaving
every existing row and every historical document resolvable.

Additive only; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

TABLES = ("uom", "uom_conversion", "packaging_spec", "lot", "serial")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("active", sa.Boolean, nullable=False,
                                       server_default=sa.true()))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "active")
