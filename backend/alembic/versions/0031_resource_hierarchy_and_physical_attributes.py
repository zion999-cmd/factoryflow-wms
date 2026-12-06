"""P0005.3: warehouse resource hierarchy and physical attributes.

The warehouse had site -> warehouse -> zone -> location, and locations carried only a capacity
and a max weight. That is not enough to answer "may this HU stand here": there is no aisle,
rack or level, no dimensions, no volume, no storage mode, no per-location restriction, and no
physical facts about the load itself.

Everything here is additive and nullable on purpose: an existing warehouse keeps working
without physical constraints, and a missing measurement stays `NULL` rather than being
invented as zero (a zero weight would silently "prove" that anything fits).

No historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

STORAGE_MODES = ("fixed", "random", "mixed")
RESTRICTION_KINDS = ("product", "product_category", "hu_type", "owner")
WORKSTATION_KINDS = ("receiving", "putaway", "picking", "packing", "staging", "shipping")


def _in(values) -> str:
    return "','".join(values)


def upgrade() -> None:
    # --- hierarchy: aisle -> rack -> level -------------------------------------
    op.create_table(
        "aisle",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("warehouse_id", "code", name="uq_aisle_warehouse_code"),
    )
    op.create_table(
        "rack",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("aisle_id", sa.Integer, sa.ForeignKey("aisle.id"), nullable=False,
                  index=True),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("levels", sa.Integer, nullable=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("aisle_id", "code", name="uq_rack_aisle_code"),
        sa.CheckConstraint("levels IS NULL OR levels >= 1", name="ck_rack_levels"),
    )
    op.add_column("location", sa.Column("aisle_id", sa.Integer,
                                        sa.ForeignKey("aisle.id"), nullable=True,
                                        index=True))
    op.add_column("location", sa.Column("rack_id", sa.Integer,
                                        sa.ForeignKey("rack.id"), nullable=True,
                                        index=True))
    op.add_column("location", sa.Column("level_no", sa.Integer, nullable=True))

    # --- physical attributes of a location -------------------------------------
    op.add_column("location", sa.Column("length_cm", sa.Numeric(12, 2)))
    op.add_column("location", sa.Column("width_cm", sa.Numeric(12, 2)))
    op.add_column("location", sa.Column("height_cm", sa.Numeric(12, 2)))
    op.add_column("location", sa.Column("max_volume_l", sa.Numeric(20, 4)))
    op.add_column("location", sa.Column("storage_mode", sa.String(16), nullable=True,
                                        server_default="mixed"))
    op.create_check_constraint(
        "ck_location_storage_mode", "location",
        f"storage_mode IS NULL OR storage_mode IN ('{_in(STORAGE_MODES)}')",
    )
    op.create_check_constraint(
        "ck_location_positive_dimensions", "location",
        "COALESCE(length_cm,0) >= 0 AND COALESCE(width_cm,0) >= 0 "
        "AND COALESCE(height_cm,0) >= 0 AND COALESCE(max_volume_l,0) >= 0",
    )

    # --- location restrictions -------------------------------------------------
    op.create_table(
        "location_restriction",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=False, index=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("ref_code", sa.String(64), nullable=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint(
            f"kind IN ('{_in(RESTRICTION_KINDS)}')", name="ck_location_restriction_kind"
        ),
        sa.UniqueConstraint("location_id", "kind", "ref_code",
                            name="uq_location_restriction"),
    )

    # --- workstations decoupled from physical locations ------------------------
    op.create_table(
        "workstation",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False, index=True),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint(
            f"kind IN ('{_in(WORKSTATION_KINDS)}')", name="ck_workstation_kind"
        ),
        sa.UniqueConstraint("warehouse_id", "code", name="uq_workstation_warehouse_code"),
    )
    op.create_table(
        "workstation_location",
        sa.Column("workstation_id", sa.Integer, sa.ForeignKey("workstation.id"),
                  nullable=False, index=True),
        sa.Column("location_id", sa.Integer, sa.ForeignKey("location.id"),
                  nullable=False, index=True),
        sa.PrimaryKeyConstraint("workstation_id", "location_id",
                                name="pk_workstation_location"),
    )

    # --- physical facts of the load -------------------------------------------
    op.add_column("hu_type", sa.Column("tare_weight_kg", sa.Numeric(12, 4)))
    op.add_column("hu_type", sa.Column("length_cm", sa.Numeric(12, 2)))
    op.add_column("hu_type", sa.Column("width_cm", sa.Numeric(12, 2)))
    op.add_column("hu_type", sa.Column("height_cm", sa.Numeric(12, 2)))

    op.add_column("handling_unit", sa.Column("tare_weight_kg", sa.Numeric(12, 4)))
    op.add_column("handling_unit", sa.Column("net_weight_kg", sa.Numeric(12, 4)))
    op.add_column("handling_unit", sa.Column("length_cm", sa.Numeric(12, 2)))
    op.add_column("handling_unit", sa.Column("width_cm", sa.Numeric(12, 2)))
    op.add_column("handling_unit", sa.Column("height_cm", sa.Numeric(12, 2)))

    op.add_column("product", sa.Column("unit_net_weight_kg", sa.Numeric(12, 6)))
    op.add_column("product", sa.Column("unit_volume_l", sa.Numeric(12, 6)))

    op.add_column("carrier", sa.Column("tare_weight_kg", sa.Numeric(12, 4)))
    op.add_column("packaging_spec", sa.Column("tare_weight_kg", sa.Numeric(12, 4)))

    # --- stacking: which HU types a stack may hold ----------------------------
    op.add_column("storage_stack", sa.Column("allowed_hu_types", sa.JSON))
    op.add_column("stack_position", sa.Column("active", sa.Boolean, nullable=False,
                                              server_default=sa.true()))


def downgrade() -> None:
    op.drop_column("stack_position", "active")
    op.drop_column("storage_stack", "allowed_hu_types")
    for table, column in (
        ("packaging_spec", "tare_weight_kg"),
        ("carrier", "tare_weight_kg"),
        ("product", "unit_volume_l"),
        ("product", "unit_net_weight_kg"),
        ("handling_unit", "height_cm"),
        ("handling_unit", "width_cm"),
        ("handling_unit", "length_cm"),
        ("handling_unit", "net_weight_kg"),
        ("handling_unit", "tare_weight_kg"),
        ("hu_type", "height_cm"),
        ("hu_type", "width_cm"),
        ("hu_type", "length_cm"),
        ("hu_type", "tare_weight_kg"),
    ):
        op.drop_column(table, column)
    op.drop_table("workstation_location")
    op.drop_table("workstation")
    op.drop_table("location_restriction")
    op.drop_constraint("ck_location_positive_dimensions", "location", type_="check")
    op.drop_constraint("ck_location_storage_mode", "location", type_="check")
    for column in ("storage_mode", "max_volume_l", "height_cm", "width_cm", "length_cm",
                   "level_no", "rack_id", "aisle_id"):
        op.drop_column("location", column)
    op.drop_table("rack")
    op.drop_table("aisle")
