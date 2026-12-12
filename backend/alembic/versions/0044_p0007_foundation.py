"""P0007 foundation: definitions, business partners, and role versions.

Three additions, each of which the foundation design requires before a customer can configure a
warehouse from an empty installation:

* `definition_group` / `definition_item` - the maintainable part of the product's vocabulary
  (product categories, reason codes). Fixed vocabularies stay in code: only what carries no
  behaviour may become a customer row.
* `partner`, `partner_role`, `partner_owner` - suppliers, customers and carriers as parties,
  separate from `owner` (which decides stock ownership), with an explicit per-owner link.
* `app_role.version` / `app_role.active` - editing a role must be able to replace (not merge)
  its permissions under a version guard, and disabling a role must stop granting immediately
  without deleting the history.

Nothing here rewrites stock, ledger, identity or task history. Existing roles are backfilled to
`version = 1, active = true`, which is exactly what they behaved as before.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "definition_group",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("kind", sa.String(16), nullable=False, server_default="configurable"),
        sa.Column("description", sa.String(400), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "definition_item",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("group_code", sa.String(64), nullable=False, index=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(400), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("group_code", "code", name="uq_definition_item_group_code"),
    )

    op.create_table(
        "partner",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "partner_role",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("partner_id", sa.Integer,
                  sa.ForeignKey("partner.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.UniqueConstraint("partner_id", "role", name="uq_partner_role"),
    )
    op.create_table(
        "partner_owner",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("partner_id", sa.Integer,
                  sa.ForeignKey("partner.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False, index=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("partner_id", "owner_id", name="uq_partner_owner"),
    )

    op.add_column("app_role", sa.Column("version", sa.Integer, nullable=False,
                                        server_default="1"))
    op.add_column("app_role", sa.Column("active", sa.Boolean, nullable=False,
                                        server_default=sa.true()))


def downgrade() -> None:
    op.drop_column("app_role", "active")
    op.drop_column("app_role", "version")
    op.drop_table("partner_owner")
    op.drop_table("partner_role")
    op.drop_table("partner")
    op.drop_table("definition_item")
    op.drop_table("definition_group")
