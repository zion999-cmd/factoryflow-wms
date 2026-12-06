"""P0005.4: space data, ABC classes and strategy configuration.

Three things a policy layer needs before it can say anything useful:

* where things are - coordinates, a warehouse-local origin, layout versions and distances
  that are explicitly labelled `geometric`, `travel` or `unknown`;
* how products actually moved - an ABC table computed from real shipment/pick history, with
  the period, basis and parameters recorded next to the result, and a manual override kept
  distinct from the computed class;
* how a business wants to be served - a small, versioned strategy configuration.

All additive and nullable. A warehouse with no coordinates keeps working: the policy layer
falls back to the existing `pick_sequence` ordering, and a distance it cannot prove stays
`unknown` rather than being replaced by a straight line.

No historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

DISTANCE_KINDS = ("geometric", "travel", "unknown")
ABC_BASES = ("shipped_qty", "pick_frequency")
ABC_CLASSES = ("A", "B", "C", "UNCLASSIFIED")


def _in(values) -> str:
    return "','".join(values)


def upgrade() -> None:
    # --- layout versioning and a local origin --------------------------------
    op.create_table(
        "warehouse_layout",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("warehouse_id", "version", name="uq_layout_version"),
    )
    op.add_column("warehouse", sa.Column("origin_x_m", sa.Numeric(12, 3)))
    op.add_column("warehouse", sa.Column("origin_y_m", sa.Numeric(12, 3)))
    op.add_column("warehouse", sa.Column("rotation_deg", sa.Numeric(8, 3)))

    # --- coordinates for the existing resources ------------------------------
    for table in ("location", "zone"):
        op.add_column(table, sa.Column("x_m", sa.Numeric(12, 3)))
        op.add_column(table, sa.Column("y_m", sa.Numeric(12, 3)))
        op.add_column(table, sa.Column("z_m", sa.Numeric(12, 3)))
    op.add_column("zone", sa.Column("boundary", sa.JSON))
    op.add_column("workstation", sa.Column("x_m", sa.Numeric(12, 3)))
    op.add_column("workstation", sa.Column("y_m", sa.Numeric(12, 3)))

    # --- distances, explicitly typed -----------------------------------------
    op.create_table(
        "location_distance",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("from_kind", sa.String(16), nullable=False),
        sa.Column("from_ref", sa.String(64), nullable=False),
        sa.Column("to_kind", sa.String(16), nullable=False),
        sa.Column("to_ref", sa.String(64), nullable=False),
        sa.Column("distance_m", sa.Numeric(12, 3), nullable=False),
        sa.Column("distance_kind", sa.String(16), nullable=False,
                  server_default="unknown"),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            f"distance_kind IN ('{_in(DISTANCE_KINDS)}')", name="ck_distance_kind"
        ),
        sa.CheckConstraint("distance_m >= 0", name="ck_distance_non_negative"),
        sa.UniqueConstraint("warehouse_id", "from_kind", "from_ref", "to_kind", "to_ref",
                            name="uq_distance_pair"),
    )

    # --- ABC classes computed from real history ------------------------------
    op.create_table(
        "abc_class",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False,
                  index=True),
        sa.Column("product_id", sa.Integer, sa.ForeignKey("product.id"), nullable=False,
                  index=True),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("basis", sa.String(24), nullable=False),
        sa.Column("params", sa.JSON),
        sa.Column("metric_value", sa.Numeric(20, 4), nullable=False),
        sa.Column("share", sa.Numeric(12, 6), nullable=False),
        sa.Column("cumulative_share", sa.Numeric(12, 6), nullable=False),
        sa.Column("auto_class", sa.String(16), nullable=False),
        sa.Column("manual_class", sa.String(16), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(f"basis IN ('{_in(ABC_BASES)}')", name="ck_abc_basis"),
        sa.CheckConstraint(
            f"auto_class IN ('{_in(ABC_CLASSES)}')", name="ck_abc_auto_class"
        ),
        sa.CheckConstraint(
            "manual_class IS NULL OR manual_class IN "
            f"('{_in(ABC_CLASSES)}')",
            name="ck_abc_manual_class",
        ),
        sa.UniqueConstraint("warehouse_id", "owner_id", "product_id", "period_start",
                            "period_end", "basis", name="uq_abc_scope_period"),
    )

    # --- strategy configuration (versioned, disable-able) --------------------
    op.create_table(
        "strategy_config",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(48), nullable=False),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=True),
        sa.Column("params", sa.JSON, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", "warehouse_id", "owner_id",
                            name="uq_strategy_config_scope"),
    )


def downgrade() -> None:
    op.drop_table("strategy_config")
    op.drop_table("abc_class")
    op.drop_table("location_distance")
    # `workstation` only ever received x/y, so it must not drop a z column.
    for column in ("z_m", "y_m", "x_m"):
        op.drop_column("zone", column)
        op.drop_column("location", column)
    op.drop_column("workstation", "y_m")
    op.drop_column("workstation", "x_m")
    op.drop_column("zone", "boundary")
    op.drop_column("warehouse", "rotation_deg")
    op.drop_column("warehouse", "origin_y_m")
    op.drop_column("warehouse", "origin_x_m")
    op.drop_table("warehouse_layout")
