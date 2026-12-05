"""P0005.2 rework: a carrier that left with the goods is `departed`, not available.

Shipping a loaded carrier does not create an empty carrier standing in a bin: the appliance
travelled with the shipment and only comes back when it is physically recovered. The status
check constraint therefore gains `departed`, and recovery returns it to `available`.

Additive and reversible.
"""
from __future__ import annotations

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

STATES = ("available", "occupied", "departed", "retired")


def upgrade() -> None:
    op.drop_constraint("ck_carrier_status", "carrier", type_="check")
    op.create_check_constraint(
        "ck_carrier_status", "carrier",
        "carrier_status IN ('" + "','".join(STATES) + "')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_carrier_status", "carrier", type_="check")
    op.create_check_constraint(
        "ck_carrier_status", "carrier",
        "carrier_status IN ('available','occupied','retired')",
    )
