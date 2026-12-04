"""P0005.1: production identity, RBAC scopes and a persisted approval platform.

The process-local `StaticTokenVerifier` and `InMemoryApprovalRegistry` were never
production authority. This migration adds the durable facts they lacked: principals,
roles and permissions, per-principal warehouse/owner scopes, server-side sessions, and
an approval request whose execution grant is a row consumed exactly once inside the
business transaction.

No inventory table is touched: authorization and approval are new facts beside the
ledger, never a second ledger.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_principal",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("delegator_code", sa.String(64), nullable=True),
        sa.Column("failed_logins", sa.Integer, nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('user','service','device','agent')",
                           name="ck_app_principal_kind"),
        sa.CheckConstraint("status IN ('active','disabled')",
                           name="ck_app_principal_status"),
    )
    op.create_table(
        "app_role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "app_role_permission",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("role_id", sa.Integer, sa.ForeignKey("app_role.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("permission", sa.String(64), nullable=False),
        sa.UniqueConstraint("role_id", "permission", name="uq_app_role_permission"),
    )
    op.create_table(
        "app_principal_role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("principal_id", sa.Integer,
                  sa.ForeignKey("app_principal.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("role_id", sa.Integer, sa.ForeignKey("app_role.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.UniqueConstraint("principal_id", "role_id", name="uq_app_principal_role"),
    )
    op.create_table(
        "app_warehouse_scope",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("principal_id", sa.Integer,
                  sa.ForeignKey("app_principal.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"),
                  nullable=False),
        sa.UniqueConstraint("principal_id", "warehouse_id", name="uq_app_wh_scope"),
    )
    op.create_table(
        "app_owner_scope",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("principal_id", sa.Integer,
                  sa.ForeignKey("app_principal.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False),
        sa.UniqueConstraint("principal_id", "owner_id", name="uq_app_owner_scope"),
    )
    op.create_table(
        "user_session",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False, unique=True),
        sa.Column("principal_id", sa.Integer,
                  sa.ForeignKey("app_principal.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("issued_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delegated_by", sa.String(64), nullable=True),
    )
    op.create_table(
        "approval_request",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("approval_id", sa.String(36), nullable=False, unique=True),
        sa.Column("capability_id", sa.String(32), nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="requested"),
        sa.Column("requested_by", sa.String(64), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("scope", sa.JSON, nullable=False),
        sa.Column("scope_digest", sa.String(64), nullable=False),
        sa.Column("warehouse_id", sa.Integer, nullable=True),
        sa.Column("owner_id", sa.Integer, nullable=True),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(200), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_by", sa.String(64), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested','approved','rejected','revoked','expired','consumed')",
            name="ck_approval_request_status",
        ),
    )
    op.create_index("ix_approval_request_status", "approval_request", ["status"])
    op.create_table(
        "api_command",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("command_ref", sa.String(96), nullable=False, unique=True),
        sa.Column("capability_id", sa.String(32), nullable=False),
        sa.Column("principal_id", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="succeeded"),
        sa.Column("result", sa.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('succeeded','failed','unknown')",
                           name="ck_api_command_status"),
    )


def downgrade() -> None:
    op.drop_table("api_command")
    op.drop_index("ix_approval_request_status", table_name="approval_request")
    op.drop_table("approval_request")
    op.drop_table("user_session")
    op.drop_table("app_owner_scope")
    op.drop_table("app_warehouse_scope")
    op.drop_table("app_principal_role")
    op.drop_table("app_role_permission")
    op.drop_table("app_role")
    op.drop_table("app_principal")
