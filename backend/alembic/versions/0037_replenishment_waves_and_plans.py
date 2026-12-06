"""P0005.4: replenishment rules, waves and strategy runs.

The policy layer needs three persisted facts, none of which is a second authority on stock:

* a **replenishment rule** says where a pickface should be topped up from, and to what level;
* a **wave** groups existing outbound orders for picking; the stock facts stay in the orders,
  allocations and tasks the system already has;
* a **strategy run** records that a policy actually ran - its parameters, its result summary
  and where the request came from - which is also what makes "run it twice" harmless.

Task kinds grow `replenish` and `relocation`, because moving stock for those reasons is real
warehouse work and must use the same task machinery.

Additive and reversible; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

BEFORE_KINDS = ("putaway", "transfer", "pick", "count", "repack", "removal")
AFTER_KINDS = BEFORE_KINDS + ("replenish", "relocation")
WAVE_STATES = ("draft", "planned", "released", "picking", "completed", "cancelled")


def _in(values) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "replenishment_rule",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False,
                  index=True),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("product.id"), nullable=False,
                  index=True),
        sa.Column("from_location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=True),
        sa.Column("to_location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=False, index=True),
        sa.Column("min_level", sa.Numeric(20, 4), nullable=False),
        sa.Column("target_level", sa.Numeric(20, 4), nullable=False),
        sa.Column("safety_stock", sa.Numeric(20, 4), nullable=False,
                  server_default="0"),
        sa.Column("batch_qty", sa.Numeric(20, 4), nullable=True),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("target_level > min_level", name="ck_rule_levels"),
        sa.CheckConstraint("min_level >= 0 AND safety_stock >= 0", name="ck_rule_non_negative"),
        sa.UniqueConstraint("warehouse_id", "owner_id", "product_id", "to_location_id",
                            name="uq_replenishment_rule"),
    )

    op.create_table(
        "wave",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("wave_no", sa.String(64), nullable=False),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False,
                  index=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("params", sa.JSON),
        sa.Column("note", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"state IN ('{_in(WAVE_STATES)}')", name="ck_wave_state"),
        sa.UniqueConstraint("warehouse_id", "wave_no", name="uq_wave_no"),
    )
    op.create_table(
        "wave_order",
        sa.Column("wave_id", sa.Integer, sa.ForeignKey("wave.id"), primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("outbound_order.id"),
                  primary_key=True, index=True),
        sa.Column("added_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("order_id", name="uq_wave_order_order"),
    )

    op.create_table(
        "strategy_run",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(48), nullable=False, index=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=True),
        sa.Column("params", sa.JSON),
        sa.Column("result", sa.JSON),
        sa.Column("source", sa.String(32), nullable=False, server_default="manual"),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )

    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", f"kind IN ('{_in(AFTER_KINDS)}')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", f"kind IN ('{_in(BEFORE_KINDS)}')"
    )
    op.drop_table("strategy_run")
    op.drop_table("wave_order")
    op.drop_table("wave")
    op.drop_table("replenishment_rule")
