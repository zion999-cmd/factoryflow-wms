"""P0005.2: HU types as master data, and carriers as physical equipment.

`handling_unit.hu_type` was free text, so mixing rules could not be enforced and an unknown
value silently behaved like any other. This migration adds the `hu_type` master table
(capacity, allowed nesting, allowed carrier types, mixing policy) and links handling units
to it. Every existing value is mapped explicitly; an unrecognised value becomes an
`UNVERIFIED` type whose policy is the strictest - it keeps its original text for traceability
and cannot be loaded without review.

`carrier` gains a model and a lifecycle state, so an occupied carrier cannot be handed to a
second pallet.

Additive only; no historical migration is modified and no inventory table is rebuilt.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

#: Known legacy values -> mixing policy. Anything else becomes UNVERIFIED.
KNOWN_TYPES = {
    "pallet": "MIXED_PRODUCT",
    "carton": "SINGLE_PRODUCT",
    "box": "SINGLE_PRODUCT",
    "tote": "SINGLE_PRODUCT",
    "ibc": "MIXED_PRODUCT",
    "drum": "SINGLE_IDENTITY",
    "stillage": "MIXED_PRODUCT",
}


def upgrade() -> None:
    op.create_table(
        "hu_type",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("mixing_policy", sa.String(24), nullable=False,
                  server_default="SINGLE_IDENTITY"),
        sa.Column("max_weight_kg", sa.Numeric(20, 4), nullable=True),
        sa.Column("capacity_l", sa.Numeric(20, 4), nullable=True),
        sa.Column("can_hold", sa.JSON, nullable=True),
        sa.Column("allowed_carrier_types", sa.JSON, nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "mixing_policy IN ('SINGLE_IDENTITY','SINGLE_PRODUCT','MIXED_PRODUCT')",
            name="ck_hu_type_mixing_policy",
        ),
        sa.CheckConstraint("status IN ('active','disabled','unverified')",
                           name="ck_hu_type_status"),
    )

    op.add_column("handling_unit", sa.Column("hu_type_code", sa.String(32), nullable=True))
    op.add_column("carrier", sa.Column("model", sa.String(64), nullable=True))
    op.add_column("carrier", sa.Column("carrier_status", sa.String(16), nullable=False,
                                       server_default="available"))
    op.create_check_constraint(
        "ck_carrier_status",
        "carrier",
        "carrier_status IN ('available','occupied','retired')",
    )

    bind = op.get_bind()
    # 1. one row per known type, plus a catch-all for anything unrecognised.
    for code, policy in KNOWN_TYPES.items():
        bind.execute(sa.text(
            "INSERT INTO hu_type (code, name, mixing_policy, status) "
            "VALUES (:c, :c, :p, 'active')"), {"c": code, "p": policy})
    bind.execute(sa.text(
        "INSERT INTO hu_type (code, name, mixing_policy, status) "
        "VALUES ('UNVERIFIED', 'Unverified legacy type', 'SINGLE_IDENTITY', 'unverified')"))

    # 2. existing handling units are mapped explicitly; unknown text keeps its value.
    bind.execute(sa.text(
        "UPDATE handling_unit SET hu_type_code = hu_type WHERE hu_type = ANY(:known)"
    ), {"known": list(KNOWN_TYPES)})
    bind.execute(sa.text(
        "UPDATE handling_unit SET hu_type_code = 'UNVERIFIED' "
        "WHERE hu_type_code IS NULL"
    ))

    # 3. existing carriers start from their real occupancy.
    bind.execute(sa.text(
        "UPDATE carrier SET carrier_status = CASE "
        "WHEN current_hu_id IS NOT NULL THEN 'occupied' "
        "WHEN active THEN 'available' ELSE 'retired' END"
    ))


def downgrade() -> None:
    op.drop_constraint("ck_carrier_status", "carrier", type_="check")
    op.drop_column("carrier", "carrier_status")
    op.drop_column("carrier", "model")
    op.drop_column("handling_unit", "hu_type_code")
    op.drop_table("hu_type")
