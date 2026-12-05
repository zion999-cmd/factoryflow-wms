"""P0005.2 rework: an empty `can_hold` means "nests nothing", not "nests anything".

Before this revision the two cases were indistinguishable: `can_hold` was always written as
a list, so an empty list silently fell back to the built-in matrix. That made "this type
holds no children" impossible to express and inverted the intent of a deliberately empty
configuration.

NULL now means "no explicit rule, use the built-in matrix"; a list - including an empty one
- is the complete rule. Rows written by the earlier checkpoint carry `[]` from the default,
so they are normalised to NULL to keep their previous meaning.

Additive and reversible; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # `[]` was the old "nothing configured" default; only NULL means that now.
    bind.execute(sa.text(
        "UPDATE hu_type SET can_hold = NULL "
        "WHERE can_hold IS NOT NULL AND jsonb_array_length(can_hold::jsonb) = 0"
    ))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(
        "UPDATE hu_type SET can_hold = '[]'::json WHERE can_hold IS NULL"
    ))
