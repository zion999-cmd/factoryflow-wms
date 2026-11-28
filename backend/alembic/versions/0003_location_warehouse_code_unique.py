"""Location code is unique within a warehouse.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28

"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_location_warehouse_code", "location", ["warehouse_id", "code"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_location_warehouse_code", "location", type_="unique")
