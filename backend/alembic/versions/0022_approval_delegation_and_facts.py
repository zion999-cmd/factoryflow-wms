"""P0005.1 third review: real responsibility identity and preserved subject facts.

Approval rows now record the *responsibility* chain (requester, the human behind an agent,
the delegation row) so separation of duties compares people rather than usernames, and the
raw business facts that produced a narrow digest, so an approver can re-verify the subject
instead of silently skipping the check.

`api_command` gains the delegation identity too: an agent must not inherit another agent's
history just because both report the same delegator name.

Additive only; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approval_request",
                  sa.Column("requester_delegator", sa.String(64), nullable=True))
    op.add_column("approval_request",
                  sa.Column("requester_delegation_id", sa.Integer, nullable=True))
    op.add_column("approval_request", sa.Column("subject_facts", sa.JSON, nullable=True))
    op.add_column("api_command",
                  sa.Column("delegation_id", sa.Integer, nullable=True))


def downgrade() -> None:
    op.drop_column("api_command", "delegation_id")
    op.drop_column("approval_request", "subject_facts")
    op.drop_column("approval_request", "requester_delegation_id")
    op.drop_column("approval_request", "requester_delegator")
