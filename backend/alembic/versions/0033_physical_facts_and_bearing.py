"""P0005.3 rework: the physical facts the capacity rules actually need.

Three gaps were found while reviewing the first implementation:

* a product had no category, so a "category restriction" was guessed from the product name;
* nothing recorded how much load a container can *bear*, so a lower pallet in a stack could
  not refuse the weight standing on it;
* "one physical position per HU" was only a service-level rule, so two concurrent
  transactions could both take the last position.

So: `product.category` (real master data), `hu_type.max_bearing_weight_kg` and a partial
unique index on `stack_position.occupied_by_hu_id`. All additive/nullable - no historical
migration is modified and no value is invented.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product", sa.Column("category", sa.String(64), nullable=True,
                                       index=True))
    op.add_column("hu_type", sa.Column("max_bearing_weight_kg", sa.Numeric(12, 4)))
    #: One HU stands in at most one physical position - enforced by the database, not by a
    #: service that two transactions can both pass.
    op.create_index(
        "uq_stack_position_hu", "stack_position", ["occupied_by_hu_id"], unique=True,
        postgresql_where=sa.text("occupied_by_hu_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_stack_position_hu", table_name="stack_position")
    op.drop_column("hu_type", "max_bearing_weight_kg")
    op.drop_column("product", "category")
