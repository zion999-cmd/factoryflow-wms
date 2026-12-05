"""P0005.1 二次复审: approval scope as sets, and a truthful command snapshot.

A single nullable `warehouse_id`/`owner_id` cannot express "this rebuild touches three
owners" or "this return touches two warehouses", and `NULL` must never mean "no
restriction". The approval row therefore stores the authorised warehouse and owner *sets*
that were proven when the request was filed, and every decide/consume re-proves them.

`api_command` gains the execution-time authority snapshot (principal, delegation, required
permissions, warehouse/owner sets, explicit global scope) so a replay can be re-authorised
conservatively without re-running the business write.

Additive only; no historical migration is modified.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approval_request",
                  sa.Column("warehouse_ids", sa.JSON, nullable=True))
    op.add_column("approval_request",
                  sa.Column("owner_ids", sa.JSON, nullable=True))
    op.add_column("api_command",
                  sa.Column("principal_type", sa.String(16), nullable=True))
    op.add_column("api_command",
                  sa.Column("delegated_by", sa.String(64), nullable=True))
    op.add_column("api_command",
                  sa.Column("warehouse_ids", sa.JSON, nullable=True))
    op.add_column("api_command",
                  sa.Column("owner_ids", sa.JSON, nullable=True))
    op.add_column("api_command",
                  sa.Column("global_scope", sa.Boolean, nullable=True))


def downgrade() -> None:
    op.drop_column("api_command", "global_scope")
    op.drop_column("api_command", "owner_ids")
    op.drop_column("api_command", "warehouse_ids")
    op.drop_column("api_command", "delegated_by")
    op.drop_column("api_command", "principal_type")
    op.drop_column("approval_request", "owner_ids")
    op.drop_column("approval_request", "warehouse_ids")
