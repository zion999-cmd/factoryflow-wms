"""P0004.2-A: inbound receiving (demand → arrival → acceptance → variance).

Schema semantics decided before the tables (P0004.2-A §4/§5):

  * A receipt line carries **three** quantities, never merged:
      ``expected_qty``  what the demand asked for (copied, immutable),
      ``arrived_qty``   what physically turned up (cumulative),
      ``accepted_qty``  what was actually stocked (cumulative).
    Q7 tracks only ``actual_qty``; we split it because the difference is a
    business fact (a variance), not a rounding error.
  * ``receipt_hu_allocation`` materialises *how* the accepted quantity is spread
    over handling units (NULL ``hu_id`` = loose/散货 stock), so one receipt line
    may legitimately cover several HUs (intake D-2).
  * ``receipt_variance`` is an independent difference record (R00 §五.2). It is
    never expressed as an adjusted quantity, and an accepted over-receipt keeps
    the verified approval grant that authorised it.
  * ``putaway_demand`` is a persisted, queryable pending-putaway fact. It is
    deliberately **not** a warehouse task: that engine is package B's scope.

Invariants (CHECK in the database where expressible, service layer otherwise):
    I-A1  accepted_qty <= arrived_qty, both non-negative
    I-A2  arrived_qty - accepted_qty == Σ over_receipt variance in (open, rejected)
    I-A4  Σ receipt_hu_allocation.qty == receipt_line.accepted_qty
    I-A5  Σ receipt_line.accepted_qty == inbound_line.received_qty

Downgrade drops only the eight tables created here; no existing column or row is
touched (M5 remains out of scope, per P0004.2 §2.3).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


ORDER_STATES = ("draft", "open", "partially_received", "received", "closed", "cancelled")
RECEIPT_STATES = (
    "expected",
    "arrived",
    "receiving",
    "received",
    "variance_pending",
    "closed",
    "cancelled",
)


def _in_list(values: tuple[str, ...]) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "inbound_order",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("supplier_ref", sa.String(120), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default="supplier"),
        sa.Column("state", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_no", name="uq_inbound_order_no"),
        sa.CheckConstraint(
            f"state IN ('{_in_list(ORDER_STATES)}')", name="ck_inbound_order_state"
        ),
    )
    op.create_index("ix_inbound_order_no", "inbound_order", ["order_no"])
    op.create_index("ix_inbound_order_owner", "inbound_order", ["owner_id"])
    op.create_index("ix_inbound_order_warehouse", "inbound_order", ["warehouse_id"])
    op.create_index("ix_inbound_order_state", "inbound_order", ["state"])

    op.create_table(
        "inbound_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "order_id",
            sa.Integer(),
            sa.ForeignKey("inbound_order.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("lot_code", sa.String(64), nullable=True),
        sa.Column("expected_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column(
            "received_qty", sa.Numeric(20, 4), nullable=False, server_default="0"
        ),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_inbound_line_no"),
        sa.CheckConstraint("expected_qty > 0", name="ck_inbound_line_qty"),
        sa.CheckConstraint("received_qty >= 0", name="ck_inbound_line_received"),
    )
    op.create_index("ix_inbound_line_order", "inbound_line", ["order_id"])
    op.create_index("ix_inbound_line_product", "inbound_line", ["product_id"])

    op.create_table(
        "receipt",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("receipt_no", sa.String(64), nullable=False),
        sa.Column(
            "inbound_order_id",
            sa.Integer(),
            sa.ForeignKey("inbound_order.id"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("supplier_ref", sa.String(120), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default="supplier"),
        sa.Column("state", sa.String(24), nullable=False, server_default="expected"),
        sa.Column("dock_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("receipt_no", name="uq_receipt_no"),
        sa.CheckConstraint(
            f"state IN ('{_in_list(RECEIPT_STATES)}')", name="ck_receipt_state"
        ),
    )
    op.create_index("ix_receipt_no", "receipt", ["receipt_no"])
    op.create_index("ix_receipt_order", "receipt", ["inbound_order_id"])
    op.create_index("ix_receipt_warehouse", "receipt", ["warehouse_id"])
    op.create_index("ix_receipt_owner", "receipt", ["owner_id"])
    op.create_index("ix_receipt_state", "receipt", ["state"])

    op.create_table(
        "receipt_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "receipt_id",
            sa.Integer(),
            sa.ForeignKey("receipt.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column(
            "inbound_line_id", sa.Integer(), sa.ForeignKey("inbound_line.id")
        ),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("lot_code", sa.String(64), nullable=True),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("expected_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column(
            "arrived_qty", sa.Numeric(20, 4), nullable=False, server_default="0"
        ),
        sa.Column(
            "accepted_qty", sa.Numeric(20, 4), nullable=False, server_default="0"
        ),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.UniqueConstraint("receipt_id", "line_no", name="uq_receipt_line_no"),
        sa.CheckConstraint("arrived_qty >= 0", name="ck_receipt_line_arrived"),
        sa.CheckConstraint("accepted_qty >= 0", name="ck_receipt_line_accepted"),
        sa.CheckConstraint(
            "accepted_qty <= arrived_qty", name="ck_receipt_line_conserving"
        ),
    )
    op.create_index("ix_receipt_line_receipt", "receipt_line", ["receipt_id"])
    op.create_index("ix_receipt_line_inbound", "receipt_line", ["inbound_line_id"])
    op.create_index("ix_receipt_line_product", "receipt_line", ["product_id"])

    op.create_table(
        "receipt_hu_allocation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "receipt_line_id",
            sa.Integer(),
            sa.ForeignKey("receipt_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("qty > 0", name="ck_receipt_hu_allocation_qty"),
        # NULL hu_id (loose stock) must also be unique per line.
        sa.UniqueConstraint(
            "receipt_line_id",
            "hu_id",
            name="uq_receipt_hu_allocation",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_receipt_hu_allocation_line", "receipt_hu_allocation", ["receipt_line_id"]
    )
    op.create_index("ix_receipt_hu_allocation_hu", "receipt_hu_allocation", ["hu_id"])
    op.create_index(
        "ix_receipt_hu_allocation_identity", "receipt_hu_allocation", ["identity_id"]
    )

    op.create_table(
        "receipt_confirmation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column(
            "receipt_line_id",
            sa.Integer(),
            sa.ForeignKey("receipt_line.id"),
            nullable=False,
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("accepted_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("command_ref", name="uq_receipt_confirmation_ref"),
        sa.CheckConstraint("qty > 0", name="ck_receipt_confirmation_qty"),
    )
    op.create_index(
        "ix_receipt_confirmation_line", "receipt_confirmation", ["receipt_line_id"]
    )

    op.create_table(
        "receipt_variance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "receipt_id", sa.Integer(), sa.ForeignKey("receipt.id"), nullable=False
        ),
        sa.Column(
            "receipt_line_id",
            sa.Integer(),
            sa.ForeignKey("receipt_line.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_grant_id", sa.String(64), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('over_receipt','short_receipt')", name="ck_variance_kind"
        ),
        sa.CheckConstraint(
            "state IN ('open','accepted','rejected','closed')", name="ck_variance_state"
        ),
        sa.CheckConstraint("qty > 0", name="ck_variance_qty"),
    )
    op.create_index("ix_receipt_variance_receipt", "receipt_variance", ["receipt_id"])
    op.create_index(
        "ix_receipt_variance_line", "receipt_variance", ["receipt_line_id"]
    )
    op.create_index("ix_receipt_variance_kind", "receipt_variance", ["kind"])
    op.create_index("ix_receipt_variance_state", "receipt_variance", ["state"])

    op.create_table(
        "putaway_demand",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "receipt_id", sa.Integer(), sa.ForeignKey("receipt.id"), nullable=False
        ),
        sa.Column(
            "receipt_line_id",
            sa.Integer(),
            sa.ForeignKey("receipt_line.id"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("qty > 0", name="ck_putaway_demand_qty"),
        sa.CheckConstraint(
            "state IN ('pending','claimed','done','cancelled')",
            name="ck_putaway_demand_state",
        ),
    )
    op.create_index("ix_putaway_demand_receipt", "putaway_demand", ["receipt_id"])
    op.create_index(
        "ix_putaway_demand_line", "putaway_demand", ["receipt_line_id"]
    )
    op.create_index("ix_putaway_demand_warehouse", "putaway_demand", ["warehouse_id"])
    op.create_index(
        "ix_putaway_demand_identity", "putaway_demand", ["identity_id"]
    )
    op.create_index("ix_putaway_demand_state", "putaway_demand", ["state"])
    op.create_index(
        "ix_putaway_demand_pending", "putaway_demand", ["warehouse_id", "state"]
    )


def downgrade() -> None:
    # Refuse to drop receiving history silently: an operator must decide.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT count(*) FROM receipt_variance WHERE state IN ('open','accepted')
            """
        )
    ).scalar_one()
    if rows:
        raise RuntimeError(
            "downgrade blocked: receipt_variance holds decided/accepted differences; "
            "downgrading would destroy receiving history"
        )
    for table in (
        "putaway_demand",
        "receipt_variance",
        "receipt_confirmation",
        "receipt_hu_allocation",
        "receipt_line",
        "receipt",
        "inbound_line",
        "inbound_order",
    ):
        op.drop_table(table)
