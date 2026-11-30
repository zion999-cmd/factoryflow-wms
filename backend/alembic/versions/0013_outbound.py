"""P0004.2-D: outbound demand, allocation, staging binding and shipment.

Six tables, each one a different kind of fact:

  outbound_order / outbound_line   what the customer asked for
  outbound_allocation              which stock we intend to use (a plan)
  staging_binding                  which outbound line the picked stock belongs to
  shipment / shipment_line         what actually left
  packing_unit                     the container a binding travelled in

`outbound_allocation` is deliberately *not* `ReservationAllocation`: the plan and
the claim are different objects with different lifecycles. The plan is a business
decision; the claim moves `stock_balance.reserved` and is managed by the existing
reservation service. Keeping them separate is what makes "allocated but not yet
reserved" observable and lets a short allocation be recorded instead of hidden.

Constraints that encode the rules rather than trusting the service:

  * a binding never ships more than it holds (`shipped_qty <= qty`)
  * a shipment line's quantity cannot be zero or negative
  * one allocation per `command_ref` (idempotent allocation)

`task_line.reservation_allocation_id` is added so a pick line can name exactly
which reservation slice it fulfils — the link that keeps "business allocation ↔
reservation allocation" traceable both ways.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

OUTBOUND_STATES = (
    "draft",
    "open",
    "partially_allocated",
    "allocated",
    "picking",
    "staged",
    "partially_shipped",
    "shipped",
    "closed",
    "cancelled",
)
OUTBOUND_LINE_STATES = (
    "open",
    "partially_allocated",
    "allocated",
    "picking",
    "staged",
    "partially_shipped",
    "shipped",
    "cancelled",
)
ALLOCATION_STATES = ("allocated", "reserved", "picked", "shipped", "released")
BINDING_STATES = ("bound", "partially_shipped", "fulfilled", "released")
SHIPMENT_STATES = ("draft", "shipped", "cancelled")
SHIPMENT_LINE_STATES = ("draft", "shipped", "cancelled")
TASK_KINDS = ("putaway", "transfer", "pick")


def _in(values: tuple[str, ...]) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "outbound_order",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("customer_ref", sa.String(120), nullable=True),
        sa.Column("state", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("staging_location_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_no", name="uq_outbound_order_no"),
        sa.CheckConstraint(
            f"state IN ('{_in(OUTBOUND_STATES)}')", name="ck_outbound_order_state"
        ),
    )
    op.create_index("ix_outbound_order_no", "outbound_order", ["order_no"])
    op.create_index("ix_outbound_order_warehouse", "outbound_order", ["warehouse_id"])
    op.create_index("ix_outbound_order_owner", "outbound_order", ["owner_id"])
    op.create_index("ix_outbound_order_state", "outbound_order", ["state"])

    op.create_table(
        "outbound_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "order_id",
            sa.Integer(),
            sa.ForeignKey("outbound_order.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("lot_code", sa.String(64), nullable=True),
        sa.Column("allocated_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("short_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("picked_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("shipped_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("state", sa.String(24), nullable=False, server_default="open"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_outbound_line_no"),
        sa.CheckConstraint("qty > 0", name="ck_outbound_line_qty"),
        sa.CheckConstraint("allocated_qty >= 0", name="ck_outbound_line_allocated"),
        sa.CheckConstraint("short_qty >= 0", name="ck_outbound_line_short"),
        sa.CheckConstraint("picked_qty >= 0", name="ck_outbound_line_picked"),
        sa.CheckConstraint("shipped_qty >= 0", name="ck_outbound_line_shipped"),
        sa.CheckConstraint(
            f"state IN ('{_in(OUTBOUND_LINE_STATES)}')", name="ck_outbound_line_state"
        ),
    )
    op.create_index("ix_outbound_line_order", "outbound_line", ["order_id"])
    op.create_index("ix_outbound_line_product", "outbound_line", ["product_id"])

    op.create_table(
        "outbound_allocation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "order_line_id",
            sa.Integer(),
            sa.ForeignKey("outbound_line.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column(
            "location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="allocated"),
        sa.Column(
            "reservation_group_id", sa.Integer(), sa.ForeignKey("reservation_group.id")
        ),
        sa.Column("picked_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("shipped_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("command_ref", name="uq_outbound_allocation_cmd"),
        sa.CheckConstraint("qty > 0", name="ck_outbound_allocation_qty"),
        sa.CheckConstraint(
            f"state IN ('{_in(ALLOCATION_STATES)}')", name="ck_outbound_allocation_state"
        ),
    )
    op.create_index("ix_outbound_allocation_line", "outbound_allocation", ["order_line_id"])
    op.create_index("ix_outbound_allocation_identity", "outbound_allocation", ["identity_id"])
    op.create_index("ix_outbound_allocation_location", "outbound_allocation", ["location_id"])
    op.create_index("ix_outbound_allocation_state", "outbound_allocation", ["state"])

    op.create_table(
        "shipment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shipment_no", sa.String(64), nullable=False),
        sa.Column(
            "outbound_order_id",
            sa.Integer(),
            sa.ForeignKey("outbound_order.id"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("carrier_ref", sa.String(64), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("shipment_no", name="uq_shipment_no"),
        sa.CheckConstraint(
            f"state IN ('{_in(SHIPMENT_STATES)}')", name="ck_shipment_state"
        ),
    )
    op.create_index("ix_shipment_no", "shipment", ["shipment_no"])
    op.create_index("ix_shipment_order", "shipment", ["outbound_order_id"])
    op.create_index("ix_shipment_state", "shipment", ["state"])

    op.create_table(
        "packing_unit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("shipment_id", sa.Integer(), sa.ForeignKey("shipment.id")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("code", name="uq_packing_unit_code"),
    )

    op.create_table(
        "staging_binding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "outbound_line_id",
            sa.Integer(),
            sa.ForeignKey("outbound_line.id"),
            nullable=False,
        ),
        sa.Column(
            "allocation_id",
            sa.Integer(),
            sa.ForeignKey("outbound_allocation.id"),
            nullable=False,
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("packing_unit_id", sa.Integer(), sa.ForeignKey("packing_unit.id")),
        sa.Column(
            "staging_location_id",
            sa.Integer(),
            sa.ForeignKey("location.id"),
            nullable=False,
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("shipped_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="bound"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("qty > 0", name="ck_staging_binding_qty"),
        sa.CheckConstraint("shipped_qty >= 0", name="ck_staging_binding_shipped"),
        # A binding can never ship more than it holds.
        sa.CheckConstraint("shipped_qty <= qty", name="ck_staging_binding_ship_le_qty"),
        sa.CheckConstraint(
            f"state IN ('{_in(BINDING_STATES)}')", name="ck_staging_binding_state"
        ),
    )
    op.create_index("ix_staging_binding_line", "staging_binding", ["outbound_line_id"])
    op.create_index("ix_staging_binding_alloc", "staging_binding", ["allocation_id"])
    op.create_index("ix_staging_binding_identity", "staging_binding", ["identity_id"])
    op.create_index(
        "ix_staging_binding_stage", "staging_binding", ["staging_location_id", "state"]
    )

    op.create_table(
        "shipment_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "shipment_id",
            sa.Integer(),
            sa.ForeignKey("shipment.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column(
            "binding_id", sa.Integer(), sa.ForeignKey("staging_binding.id"), nullable=False
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("hu_id", sa.Integer(), sa.ForeignKey("handling_unit.id")),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.UniqueConstraint("shipment_id", "line_no", name="uq_shipment_line_no"),
        sa.CheckConstraint("qty > 0", name="ck_shipment_line_qty"),
        sa.CheckConstraint(
            f"state IN ('{_in(SHIPMENT_LINE_STATES)}')", name="ck_shipment_line_state"
        ),
    )
    op.create_index("ix_shipment_line_shipment", "shipment_line", ["shipment_id"])
    op.create_index("ix_shipment_line_binding", "shipment_line", ["binding_id"])

    # Pick tasks name the reservation slice they fulfil, so the business
    # allocation and the reservation allocation stay traceable both ways.
    op.add_column(
        "task_line",
        sa.Column("outbound_allocation_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_task_line_outbound_allocation",
        "task_line",
        "outbound_allocation",
        ["outbound_allocation_id"],
        ["id"],
    )
    op.create_index(
        "ix_task_line_outbound_allocation", "task_line", ["outbound_allocation_id"]
    )

    # A pick task is still a warehouse task; only the vocabulary grows.
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind",
        "warehouse_task",
        f"kind IN ('{_in(TASK_KINDS)}')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    shipped = bind.execute(
        sa.text("SELECT count(*) FROM staging_binding WHERE shipped_qty > 0")
    ).scalar_one()
    if shipped:
        raise RuntimeError(
            "downgrade blocked: shipped quantities exist; dropping the bindings "
            "would orphan the shipment history"
        )
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", "kind IN ('putaway','transfer')"
    )
    op.drop_index("ix_task_line_outbound_allocation", table_name="task_line")
    op.drop_constraint(
        "fk_task_line_outbound_allocation", "task_line", type_="foreignkey"
    )
    op.drop_column("task_line", "outbound_allocation_id")
    for table in (
        "shipment_line",
        "staging_binding",
        "packing_unit",
        "shipment",
        "outbound_allocation",
        "outbound_line",
        "outbound_order",
    ):
        op.drop_table(table)
