"""P0004.2-B §2: warehouse task foundation + putaway (migration 0011).

Four tables, three deliberately separated facts:

  document   `putaway_demand` (already exists) — what receiving asks for
  task       `warehouse_task` / `task_line` — what a worker is doing about it
  stock      `stock_ledger` / `stock_balance` — what actually moved

`confirmed_at` and `posted_at` are separate columns on purpose (CAP-TASK-003):
an operator can confirm the pallet is on the rack while the posting is still
pending, and a confirmed-but-unposted task can be cancelled — that is only
possible if the two facts never collapse into one status.

`suggested_location_id` and `actual_to_location_id` are also separate columns
(CAP-PA-002): the recommendation is never overwritten by what was done, so the
advice can be judged afterwards.

No stock is written by this migration; it only creates the work layer.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TASK_STATES = (
    "created",
    "assigned",
    "in_progress",
    "confirmed",
    "posted",
    "closed",
    "cancelled",
)
LINE_STATES = ("pending", "in_progress", "confirmed", "posted", "cancelled")
EXECUTION_KINDS = ("assign", "start", "confirm", "retry", "cancel", "post", "close")
EVIDENCE_KINDS = ("scan", "weight", "photo", "manual")


def _in(values: tuple[str, ...]) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "warehouse_task",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_no", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="putaway"),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="created"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("source_type", sa.String(32), nullable=True),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.Column("assigned_to", sa.String(64), nullable=True),
        sa.Column("device", sa.String(64), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.String(200), nullable=True),
        sa.Column("cancelled_from_state", sa.String(16), nullable=True),
        sa.UniqueConstraint("task_no", name="uq_warehouse_task_no"),
        sa.CheckConstraint(
            f"state IN ('{_in(TASK_STATES)}')", name="ck_warehouse_task_state"
        ),
        sa.CheckConstraint("kind IN ('putaway')", name="ck_warehouse_task_kind"),
    )
    op.create_index("ix_warehouse_task_no", "warehouse_task", ["task_no"])
    op.create_index("ix_warehouse_task_warehouse", "warehouse_task", ["warehouse_id"])
    op.create_index("ix_warehouse_task_state", "warehouse_task", ["state"])
    op.create_index("ix_warehouse_task_kind", "warehouse_task", ["kind"])
    op.create_index(
        "ix_warehouse_task_open", "warehouse_task", ["warehouse_id", "state"]
    )

    op.create_table(
        "task_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "task_id",
            sa.Integer(),
            sa.ForeignKey("warehouse_task.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column(
            "from_location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column("suggested_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("actual_to_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "confirmed_qty", sa.Numeric(20, 4), nullable=False, server_default="0"
        ),
        sa.Column("posted_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column(
            "putaway_demand_id", sa.Integer(), sa.ForeignKey("putaway_demand.id")
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("task_id", "line_no", name="uq_task_line_no"),
        sa.CheckConstraint("qty > 0", name="ck_task_line_qty"),
        sa.CheckConstraint(
            f"state IN ('{_in(LINE_STATES)}')", name="ck_task_line_state"
        ),
        sa.CheckConstraint("confirmed_qty >= 0", name="ck_task_line_confirmed"),
        sa.CheckConstraint("posted_qty >= 0", name="ck_task_line_posted"),
        # A line can never claim to have posted more than was confirmed, and never
        # more than it asked for: that would be stock appearing from nowhere.
        sa.CheckConstraint("posted_qty <= confirmed_qty", name="ck_task_line_post_le_confirm"),
        sa.CheckConstraint("confirmed_qty <= qty", name="ck_task_line_confirm_le_qty"),
    )
    op.create_index("ix_task_line_task", "task_line", ["task_id"])
    op.create_index("ix_task_line_product", "task_line", ["product_id"])
    op.create_index("ix_task_line_identity", "task_line", ["identity_id"])
    op.create_index("ix_task_line_hu", "task_line", ["hu_id"])
    op.create_index("ix_task_line_from", "task_line", ["from_location_id"])
    op.create_index("ix_task_line_state", "task_line", ["state"])
    op.create_index("ix_task_line_demand", "task_line", ["putaway_demand_id"])

    op.create_table(
        "task_execution",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "task_line_id",
            sa.Integer(),
            sa.ForeignKey("task_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("device", sa.String(64), nullable=True),
        sa.Column("qty", sa.Numeric(20, 4), nullable=True),
        sa.Column("from_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("to_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"kind IN ('{_in(EXECUTION_KINDS)}')", name="ck_task_execution_kind"
        ),
    )
    op.create_index("ix_task_execution_line", "task_execution", ["task_line_id"])

    op.create_table(
        "task_evidence",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "execution_id",
            sa.Integer(),
            sa.ForeignKey("task_execution.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(200), nullable=False),
        sa.Column("actor", sa.String(64), nullable=True),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            f"kind IN ('{_in(EVIDENCE_KINDS)}')", name="ck_task_evidence_kind"
        ),
    )
    op.create_index("ix_task_evidence_execution", "task_evidence", ["execution_id"])


def downgrade() -> None:
    bind = op.get_bind()
    posted = bind.execute(
        sa.text("SELECT count(*) FROM warehouse_task WHERE posted_at IS NOT NULL")
    ).scalar_one()
    if posted:
        raise RuntimeError(
            "downgrade blocked: posted tasks are the work-side evidence for stock "
            "movements that already happened"
        )
    for table in ("task_evidence", "task_execution", "task_line", "warehouse_task"):
        op.drop_table(table)
