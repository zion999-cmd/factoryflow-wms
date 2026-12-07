"""P0005.5 checkpoint A: a product can require inspection on receipt.

"Every receipt of this SKU must be inspected" is master data, not a per-receipt argument:
relying on the caller to pass `quality_status` would let a receipt slip into AVAILABLE by
omission. The column defaults to false, so ordinary receipts keep their existing behaviour.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product", sa.Column("inspection_required", sa.Boolean, nullable=False,
                                       server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("product", "inspection_required")
