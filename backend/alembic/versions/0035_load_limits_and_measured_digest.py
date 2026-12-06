"""P0005.3 rework: what a carrier can hold, and when a measurement stops being valid.

Two things were missing to make "does this load fit" a real question:

* a carrier (pallet, IBC frame) had a tare but no *capacity*, so its own limits could not be
  checked;
* `handling_unit.net_weight_kg` was a measurement with no tie to the content it measured, so
  after a load/repack it silently stayed "true" and was reused for different goods.

`handling_unit.net_weight_digest` records the content the measurement belongs to. A
measurement whose digest no longer matches the current content is ignored (and reported),
never used as if it were still true.

Additive and reversible.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("handling_unit", sa.Column("net_weight_digest", sa.String(64)))
    op.add_column("carrier", sa.Column("max_weight_kg", sa.Numeric(12, 4)))
    op.add_column("carrier", sa.Column("max_capacity_l", sa.Numeric(12, 4)))
    op.add_column("carrier", sa.Column("max_bearing_weight_kg", sa.Numeric(12, 4)))


def downgrade() -> None:
    op.drop_column("carrier", "max_bearing_weight_kg")
    op.drop_column("carrier", "max_capacity_l")
    op.drop_column("carrier", "max_weight_kg")
    op.drop_column("handling_unit", "net_weight_digest")
