"""P0005.3: moving a blocking load out of the way is a warehouse task.

A blocked HU cannot be picked; something standing above or in front of it has to move first.
That move is real warehouse work, so it uses `warehouse_task` like every other movement -
only the kind list changes. The task books no stock; confirming it runs the existing
conserving move.

Additive and reversible.
"""
from __future__ import annotations

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

BEFORE = ("putaway", "transfer", "pick", "count", "repack")
AFTER = BEFORE + ("removal",)


def _in(values) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", f"kind IN ('{_in(AFTER)}')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", f"kind IN ('{_in(BEFORE)}')"
    )
