"""P0005.1: delegations as first-class facts, and session listing support.

Delegation was a column on the principal, which cannot express an expiry, a purpose or a
revocation that keeps its history. This migration adds `app_delegation` (agent acts for
user, with validity window and revocation) and indexes sessions for administrative
listing. No inventory table is touched.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_delegation",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("agent_code", sa.String(64), nullable=False, index=True),
        sa.Column("delegator_code", sa.String(64), nullable=False, index=True),
        sa.Column("purpose", sa.String(120), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("valid_from", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('active','revoked','expired')",
                           name="ck_app_delegation_status"),
        sa.UniqueConstraint("agent_code", "delegator_code", "status",
                            name="uq_app_delegation_active"),
    )
    op.create_index("ix_user_session_principal", "user_session", ["principal_id"])


def downgrade() -> None:
    op.drop_index("ix_user_session_principal", table_name="user_session")
    op.drop_table("app_delegation")
