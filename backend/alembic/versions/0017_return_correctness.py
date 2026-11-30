"""P0004.2-F review: return idempotency digest.

`receive_return()` was idempotent on `receipt_no` alone, so the same receipt
number with a different order/location/quantity silently replayed. The request
digest is now stored, which is what makes "same reference, different request" a
conflict instead of a replay.

Existing rows get NULL: a replay against a pre-0017 receipt cannot be compared,
so the service treats it as unverified and refuses rather than guessing.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "return_receipt", sa.Column("request_digest", sa.String(64), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("return_receipt", "request_digest")
