"""P0005.5: quality history, persisted position discrepancies and serial policy.

Three facts the remaining standard capabilities need to be *auditable* rather than inferred:

* every quality transition is recorded with its source, target, quantities and approval, so a
  conversion can be traced instead of guessed from the ledger;
* a position discrepancy is its own row (with diagnosis and resolution evidence) instead of
  being recomputed on demand, because "we looked and found a mismatch" is a business fact;
* a serial-controlled product declares its policy explicitly, so "one piece per serial" is
  master data rather than an assumption.

No historical migration is modified; nothing is back-filled with invented values.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

STATES = ("open", "verified", "resolved", "rejected")


def _in(values) -> str:
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "quality_transition",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False,
                  index=True),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("product.id"), nullable=False,
                  index=True),
        sa.Column("from_identity_id", sa.Integer,
                  sa.ForeignKey("inventory_identity.id"), nullable=False, index=True),
        sa.Column("to_identity_id", sa.Integer,
                  sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("location_id", sa.Integer, sa.ForeignKey("location.id"), nullable=False),
        sa.Column("from_status", sa.String(24), nullable=False),
        sa.Column("to_status", sa.String(24), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=True),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.Column("approval_id", sa.String(64), nullable=True),
        sa.Column("command_ref", sa.String(64), nullable=True, index=True),
        sa.Column("reason", sa.String(255), nullable=True),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_quality_transition_qty"),
    )
    op.create_table(
        "position_mismatch",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=True,
                  index=True),
        sa.Column("hu_id", sa.Integer, sa.ForeignKey("handling_unit.id"), nullable=True),
        sa.Column("identity_id", sa.Integer, sa.ForeignKey("inventory_identity.id"),
                  nullable=True),
        sa.Column("task_id", sa.Integer, sa.ForeignKey("warehouse_task.id"),
                  nullable=True),
        sa.Column("expected_location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=True),
        sa.Column("observed_location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("detected_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("diagnosis", sa.JSON),
        sa.Column("resolution", sa.JSON),
        sa.Column("resolved_by", sa.String(64)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(f"state IN ('{_in(STATES)}')", name="ck_position_mismatch_state"),
    )
    op.add_column("product", sa.Column("serial_policy", sa.String(24)))


def downgrade() -> None:
    op.drop_column("product", "serial_policy")
    op.drop_table("position_mismatch")
    op.drop_table("quality_transition")
