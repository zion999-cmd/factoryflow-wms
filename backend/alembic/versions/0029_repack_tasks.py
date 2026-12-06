"""P0005.2 rework: repacking is a warehouse task, not an implicit side effect.

A repack has a real execution step on the floor (move the goods, seal the new box). Reusing
`warehouse_task` keeps assignment, evidence and cancellation in one place; only the kind
check constraint changes. Creating the task books no stock - confirming it calls the
existing conserving HU merge.

Additive and reversible.
"""
from __future__ import annotations

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

BEFORE = ("putaway", "transfer", "pick", "count")
AFTER = BEFORE + ("repack",)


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
