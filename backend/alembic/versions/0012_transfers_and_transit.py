"""P0004.2-C: transfer documents, in-transit protection and task exception states.

What changes and why:

**New vocabulary on `warehouse_task`.** Package C adds `transfer` as a task kind,
and the exception lifecycle the scenarios require: `paused`, `exception`,
`partially_posted`, `abandoned`. These are states of *work*, not of stock, so no
ledger table is touched.

**`transfer_order` / `transfer_line`.** The demand side: what should move, from
where to where. Kept separate from the task, exactly like receving demand is.

**`task_transit`.** The in-transit protection record (§6.4). One row per
(task line, identity), with a mandatory `quantity_source`:

    FREE        free stock — adds protected_free while the move is under way
    RESERVED    already reserved — reserved moves with the stock, no extra
    IN_TRANSIT  cross-warehouse — stock was posted into a real in_transit bucket,
                so the source balance is zero and no protection is applied

The unique constraint is what stops the same stock from being protected twice;
the CHECK on `quantity_source` stops the double-deduction defect at the schema
level rather than relying on service discipline.

No existing column or row is rewritten; the only alterations are added columns
(`task_line.transfer_line_id`) and replaced CHECK constraint definitions on the
five-state enums, which widen the accepted vocabulary without invalidating data.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TASK_KINDS = ("putaway", "transfer")
TASK_STATES = (
    "created",
    "assigned",
    "in_progress",
    "paused",
    "exception",
    "confirmed",
    "partially_posted",
    "posted",
    "closed",
    "abandoned",
    "cancelled",
)
TRANSFER_KINDS = ("internal", "replenish", "cross_warehouse")
TRANSFER_STATES = ("draft", "open", "in_progress", "completed", "cancelled")
TRANSFER_LINE_STATES = ("open", "in_progress", "completed", "cancelled")
TRANSIT_SOURCES = ("FREE", "RESERVED", "IN_TRANSIT")
TRANSIT_STATES = ("PENDING", "CONFIRMED_ARRIVAL", "RETURNED", "LOST", "CANCELLED")


def _in(values: tuple[str, ...]) -> str:
    return "','".join(values)


def upgrade() -> None:
    # --- widen the task vocabulary (work states only; no stock semantics) ---
    op.drop_constraint("ck_warehouse_task_state", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_state",
        "warehouse_task",
        f"state IN ('{_in(TASK_STATES)}')",
    )
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind",
        "warehouse_task",
        f"kind IN ('{_in(TASK_KINDS)}')",
    )

    op.create_table(
        "transfer_order",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("to_warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id")),
        sa.Column("kind", sa.String(24), nullable=False, server_default="internal"),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_no", name="uq_transfer_order_no"),
        sa.CheckConstraint(
            f"kind IN ('{_in(TRANSFER_KINDS)}')", name="ck_transfer_order_kind"
        ),
        sa.CheckConstraint(
            f"state IN ('{_in(TRANSFER_STATES)}')", name="ck_transfer_order_state"
        ),
        # A cross-warehouse transfer must name its destination warehouse; an
        # internal one must not (the stock does not change custody).
        sa.CheckConstraint(
            "(kind = 'cross_warehouse' AND to_warehouse_id IS NOT NULL) "
            "OR (kind <> 'cross_warehouse' AND to_warehouse_id IS NULL)",
            name="ck_transfer_order_to_warehouse",
        ),
    )
    op.create_index("ix_transfer_order_no", "transfer_order", ["order_no"])
    op.create_index("ix_transfer_order_warehouse", "transfer_order", ["warehouse_id"])
    op.create_index("ix_transfer_order_state", "transfer_order", ["state"])
    op.create_index("ix_transfer_order_kind", "transfer_order", ["kind"])

    op.create_table(
        "transfer_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "order_id",
            sa.Integer(),
            sa.ForeignKey("transfer_order.id", ondelete="CASCADE"),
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
        sa.Column(
            "to_location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_transfer_line_no"),
        sa.CheckConstraint("qty > 0", name="ck_transfer_line_qty"),
        sa.CheckConstraint(
            f"state IN ('{_in(TRANSFER_LINE_STATES)}')", name="ck_transfer_line_state"
        ),
    )
    op.create_index("ix_transfer_line_order", "transfer_line", ["order_id"])
    op.create_index("ix_transfer_line_identity", "transfer_line", ["identity_id"])
    op.create_index("ix_transfer_line_from", "transfer_line", ["from_location_id"])
    op.create_index("ix_transfer_line_to", "transfer_line", ["to_location_id"])

    # Link a task line to the transfer demand it satisfies (same relationship
    # `putaway_demand_id` already has for receiving).
    op.add_column(
        "task_line", sa.Column("transfer_line_id", sa.Integer(), nullable=True)
    )
    op.create_foreign_key(
        "fk_task_line_transfer_line",
        "task_line",
        "transfer_line",
        ["transfer_line_id"],
        ["id"],
    )
    op.create_index("ix_task_line_transfer", "task_line", ["transfer_line_id"])

    op.create_table(
        "task_transit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "task_line_id",
            sa.Integer(),
            sa.ForeignKey("task_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("quantity_source", sa.String(16), nullable=False),
        sa.Column(
            "from_location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column(
            "to_location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column("from_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("to_hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("state", sa.String(24), nullable=False, server_default="PENDING"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence_ref", sa.String(200), nullable=True),
        sa.Column("close_reason", sa.String(200), nullable=True),
        # A single line may carry reserved and free stock at once (S-15 moves all
        # 100 while 40 are reserved), so the protection is keyed by source too.
        # Without this split the free part would be protected *and* the reserved
        # part deducted, i.e. the double-count defect ADJ-4 forbids.
        sa.UniqueConstraint(
            "task_line_id",
            "identity_id",
            "quantity_source",
            name="uq_task_transit_line_identity_source",
        ),
        sa.CheckConstraint("qty > 0", name="ck_task_transit_qty"),
        sa.CheckConstraint(
            f"quantity_source IN ('{_in(TRANSIT_SOURCES)}')",
            name="ck_task_transit_source",
        ),
        sa.CheckConstraint(
            f"state IN ('{_in(TRANSIT_STATES)}')", name="ck_task_transit_state"
        ),
    )
    op.create_index("ix_task_transit_line", "task_transit", ["task_line_id"])
    op.create_index("ix_task_transit_identity", "task_transit", ["identity_id"])
    op.create_index(
        "ix_task_transit_source", "task_transit", ["from_location_id", "identity_id", "state"]
    )
    op.create_index("ix_task_transit_state", "task_transit", ["state"])


def downgrade() -> None:
    bind = op.get_bind()
    pending = bind.execute(
        sa.text("SELECT count(*) FROM task_transit WHERE state = 'PENDING'")
    ).scalar_one()
    if pending:
        raise RuntimeError(
            "downgrade blocked: in-transit movements are still unverified; dropping "
            "the protection records would let the same stock be promised twice"
        )
    # Order matters: task_line references transfer_line, so the column must go
    # before the table it points at.
    op.drop_table("task_transit")
    op.drop_index("ix_task_line_transfer", table_name="task_line")
    op.drop_constraint("fk_task_line_transfer_line", "task_line", type_="foreignkey")
    op.drop_column("task_line", "transfer_line_id")
    op.drop_table("transfer_line")
    op.drop_table("transfer_order")
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", "kind IN ('putaway')"
    )
    op.drop_constraint("ck_warehouse_task_state", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_state",
        "warehouse_task",
        "state IN ('created','assigned','in_progress','confirmed','posted','closed','cancelled')",
    )
