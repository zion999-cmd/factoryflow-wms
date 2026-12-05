"""P0005.2: packing unit lifecycle and box-level traceability.

`packing_unit` was a bare (code, hu_id, shipment_id) row, so a shipping container could not
be opened, sealed, reopened, unpacked or repacked, and nothing linked a carton back to the
stock it carried.

The unit stays a *shipping instance* over an existing HU: the HU owns the physical container
and the stock, the packing unit owns the commercial lifecycle and the traceability chain.
No second content model is introduced - contents are always read through the HU.

Additive only; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

STATES = ("open", "sealed", "unpacked", "repacked", "shipped", "cancelled")


def upgrade() -> None:
    op.add_column("packing_unit", sa.Column("warehouse_id", sa.Integer,
                                            sa.ForeignKey("warehouse.id"), nullable=True))
    op.add_column("packing_unit", sa.Column("packaging_spec_id", sa.Integer,
                                            sa.ForeignKey("packaging_spec.id"),
                                            nullable=True))
    op.add_column("packing_unit", sa.Column("state", sa.String(16), nullable=False,
                                            server_default="open"))
    op.add_column("packing_unit", sa.Column("sealed_at", sa.DateTime(timezone=True)))
    op.add_column("packing_unit", sa.Column("sealed_by", sa.String(64)))
    op.add_column("packing_unit", sa.Column("repack_of_id", sa.Integer,
                                            sa.ForeignKey("packing_unit.id")))
    op.add_column("packing_unit", sa.Column("note", sa.String(500)))
    op.create_check_constraint(
        "ck_packing_unit_state", "packing_unit",
        "state IN ('" + "','".join(STATES) + "')",
    )
    op.create_index("ix_packing_unit_state", "packing_unit", ["state"])
    op.create_index("ix_packing_unit_shipment", "packing_unit", ["shipment_id"])
    # One live unit per HU: a physical container cannot be two shipments at once. The
    # index is on (hu_id) for the units that are still open/sealed.
    op.create_index(
        "uq_packing_unit_live_hu", "packing_unit", ["hu_id"], unique=True,
        postgresql_where=sa.text("state IN ('open', 'sealed') AND hu_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_packing_unit_live_hu", table_name="packing_unit")
    op.drop_index("ix_packing_unit_shipment", table_name="packing_unit")
    op.drop_index("ix_packing_unit_state", table_name="packing_unit")
    op.drop_constraint("ck_packing_unit_state", "packing_unit", type_="check")
    for column in ("note", "repack_of_id", "sealed_by", "sealed_at", "state",
                   "packaging_spec_id", "warehouse_id"):
        op.drop_column("packing_unit", column)
