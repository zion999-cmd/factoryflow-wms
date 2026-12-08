"""P0006.2 Designer: design metadata that is explicitly *not* a business fact.

The Warehouse Designer needs somewhere to keep canvas drafts, DXF underlays and layer
visibility. Those are working material for an implementation engineer, not part of the
warehouse model - a draft must never become a location, and a DXF underlay must never be
mistaken for a measured boundary.

So this migration adds exactly two side tables and touches no business table:

* `design_draft` - a saved design payload (rack grid, floor area, bulk edit, Excel batch)
  with its status (`draft` / `applied` / `discarded`) and the command reference that applied
  it, when it was applied;
* `design_background` - a DXF underlay reduced to normalised geometry, its layer names and
  the calibration the operator set.

Both carry the warehouse they belong to and the principal that created them. There is
deliberately no foreign key into `location` or `stock`: these rows cannot be used to
derive stock, capacity or availability.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "design_draft",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("applied_command_ref", sa.String(64)),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('rack_grid','floor_area','bulk_edit','excel','dxf')",
                           name="ck_design_draft_kind"),
        sa.CheckConstraint("status IN ('draft','applied','discarded')",
                           name="ck_design_draft_status"),
    )
    op.create_index("ix_design_draft_warehouse", "design_draft", ["warehouse_id", "kind"])

    op.create_table(
        "design_background",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False, server_default="dxf"),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('dxf')", name="ck_design_background_kind"),
    )
    op.create_index("ix_design_background_warehouse", "design_background",
                    ["warehouse_id", "kind"])


def downgrade() -> None:
    op.drop_index("ix_design_background_warehouse", table_name="design_background")
    op.drop_table("design_background")
    op.drop_index("ix_design_draft_warehouse", table_name="design_draft")
    op.drop_table("design_draft")
