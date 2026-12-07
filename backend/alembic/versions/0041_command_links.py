"""P0005.5 checkpoint B: link a posting command to its approval and to what it compensates.

Two追溯 needs a *fact*, not a naming convention:

* a compensation is posted by a new command; without a column the only link back to the
  command it reverses would be a string in `stock_ledger.note`, which a later rename or a
  translated note would silently break (CAP-AUD-004);
* a high-risk execution consumes an approval; storing the approval reference on the command
  makes "which approval produced this stock movement" answerable in both directions
  (CAP-INV-001 §审批关联) instead of guessing from timing.

Both columns are nullable and additive: existing commands keep NULL, which the trace reports
as "unknown" rather than inventing a source.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("posting_command", sa.Column("compensates_command_id", sa.Integer,
                                               nullable=True))
    op.add_column("posting_command", sa.Column("approval_ref", sa.String(64), nullable=True))
    op.create_foreign_key("fk_posting_command_compensates", "posting_command",
                          "posting_command", ["compensates_command_id"], ["id"])
    op.create_index("ix_posting_command_compensates", "posting_command",
                    ["compensates_command_id"])
    op.create_index("ix_posting_command_approval", "posting_command", ["approval_ref"])


def downgrade() -> None:
    op.drop_index("ix_posting_command_approval", table_name="posting_command")
    op.drop_index("ix_posting_command_compensates", table_name="posting_command")
    op.drop_constraint("fk_posting_command_compensates", "posting_command",
                       type_="foreignkey")
    op.drop_column("posting_command", "approval_ref")
    op.drop_column("posting_command", "compensates_command_id")
