"""P0005.4 rework: keep wave membership history and link plans to their tasks.

Two business facts were being lost:

* removing an order from a wave **deleted** the membership row, so the history of "which order
  was once in which wave" disappeared. Membership now has `removed_at`, and an inactive row
  stays readable.
* a relocation plan produced tasks with no link back to the plan, so "apply twice" could book
  the same move twice and a task could not be traced to its plan. `strategy_run` gains an id
  carried by each task's structured params (no new column needed on tasks), and the wave gains
  an explicit `picking` state transition.

Additive and reversible.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("wave_order", sa.Column("removed_at", sa.DateTime(timezone=True)))
    # Historical membership stays queryable even after an order leaves the wave.
    op.drop_constraint("uq_wave_order_order", "wave_order", type_="unique")
    op.create_index(
        "uq_wave_order_live", "wave_order", ["order_id"], unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_wave_order_live", table_name="wave_order")
    op.create_unique_constraint("uq_wave_order_order", "wave_order", ["order_id"])
    op.drop_column("wave_order", "removed_at")
