"""P0005.3 rework: legacy capacities get the unit they were always using.

Before this phase a location could carry `capacity` without `capacity_uom`, and the old check
summed raw quantities regardless of unit - in practice the product base unit (`EA`). Now that
cross-unit comparisons are refused, those rows have to say what their number means, or every
putaway into them would be unprovable.

The backfill states the unit that was implicitly in use. It does not invent a *number*: rows
without a capacity stay untouched.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        "UPDATE location SET capacity_uom = 'EA' "
        "WHERE capacity IS NOT NULL AND capacity_uom IS NULL"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE location SET capacity_uom = NULL "
        "WHERE capacity_uom = 'EA' AND capacity IS NOT NULL"
    ))
