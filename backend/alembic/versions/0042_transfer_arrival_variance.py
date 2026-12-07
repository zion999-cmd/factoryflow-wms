"""P0005.5 checkpoint C: partial cross-warehouse arrival, its variance, and loss states.

A cross-warehouse delivery is a chain, not an event: goods leave, sit in an in-transit
bucket, and arrive - possibly in parts, possibly short, occasionally never. What the
warehouse knows at each step has to be storable, so this migration adds

* `transfer_variance` - what was expected, what actually arrived, and what happened to the
  remainder (accepted short, or still on the road);
* two more `task_transit` states - `LOST_WRITTEN_OFF` (a human decided the units are gone
  and stock was posted out) and `RECOVERED` (they came back), keeping `LOST` for the
  suspected case that changes no stock.

Nothing here rewrites history: the existing columns and rows keep their meaning.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

_OLD_STATES = ("PENDING", "CONFIRMED_ARRIVAL", "RETURNED", "LOST", "CANCELLED")
_NEW_STATES = _OLD_STATES + ("LOST_WRITTEN_OFF", "RECOVERED", "SHORT")


def upgrade() -> None:
    op.create_table(
        "transfer_variance",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("transfer_order.id"), nullable=False),
        sa.Column("transfer_line_id", sa.Integer, sa.ForeignKey("transfer_line.id"),
                  nullable=False),
        sa.Column("task_id", sa.Integer, sa.ForeignKey("warehouse_task.id"), nullable=False),
        sa.Column("task_line_id", sa.Integer, sa.ForeignKey("task_line.id"), nullable=False),
        sa.Column("identity_id", sa.Integer, sa.ForeignKey("inventory_identity.id"),
                  nullable=False),
        sa.Column("location_id", sa.Integer, sa.ForeignKey("location.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("expected_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("arrived_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("short_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(24), nullable=False, server_default="open"),
        sa.Column("reason", sa.String(200)),
        sa.Column("note", sa.String(500)),
        sa.Column("resolved_by", sa.String(64)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("recorded_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('short_arrival','over_arrival')", name="ck_transfer_variance_kind"),
        sa.CheckConstraint(
            "state IN ('open','accepted','closed')", name="ck_transfer_variance_state"),
        sa.Index("ix_transfer_variance_order", "order_id"),
        sa.Index("ix_transfer_variance_state", "state"),
    )

    op.drop_constraint("ck_task_transit_state", "task_transit", type_="check")
    op.create_check_constraint(
        "ck_task_transit_state", "task_transit",
        "state IN ('" + "','".join(_NEW_STATES) + "')")


def downgrade() -> None:
    # Rows in the new states have no representation in the old constraint; refusing to
    # downgrade silently lose them is better than pretending the data fits.
    op.drop_constraint("ck_task_transit_state", "task_transit", type_="check")
    op.create_check_constraint(
        "ck_task_transit_state", "task_transit",
        "state IN ('" + "','".join(_OLD_STATES) + "')")
    op.drop_index("ix_transfer_variance_state", table_name="transfer_variance")
    op.drop_index("ix_transfer_variance_order", table_name="transfer_variance")
    op.drop_table("transfer_variance")
