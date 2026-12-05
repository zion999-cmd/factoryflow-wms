"""P0005.2: retire warehouses and location types without deleting them.

Every other master data row gained `active` in 0024; warehouses and location types were
omitted, which left "deactivate" impossible for two of the five structure entities. A
warehouse that is closed (or a rack type that is no longer used) must stay resolvable for
the history that points at it, so both gain the same flag.

Additive only.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("warehouse", "location_type"):
        op.add_column(table, sa.Column("active", sa.Boolean, nullable=False,
                                       server_default=sa.true()))


def downgrade() -> None:
    for table in ("warehouse", "location_type"):
        op.drop_column(table, "active")
