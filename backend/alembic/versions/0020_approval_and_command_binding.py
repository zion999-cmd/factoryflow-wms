"""P0005.1 rework: bind approvals to an executor and commands to their authority.

`approval_request` gains `approved_for` (the principal the grant was issued to) and
`api_command` gains the authority snapshot needed to re-authorise a replay without
re-executing the business write: the required permissions and the warehouse/owner the
call operated on.

No inventory table is touched and no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approval_request",
                  sa.Column("approved_for", sa.String(64), nullable=True))
    op.add_column("api_command",
                  sa.Column("required_permissions", sa.JSON, nullable=True))
    op.add_column("api_command",
                  sa.Column("warehouse_id", sa.Integer, nullable=True))
    op.add_column("api_command",
                  sa.Column("owner_id", sa.Integer, nullable=True))


def downgrade() -> None:
    op.drop_column("api_command", "owner_id")
    op.drop_column("api_command", "warehouse_id")
    op.drop_column("api_command", "required_permissions")
    op.drop_column("approval_request", "approved_for")
