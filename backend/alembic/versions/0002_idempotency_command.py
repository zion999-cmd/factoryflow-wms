"""Idempotency: PostingCommand + command_id on ledger; drop external_ref.

A business operation is identified by PostingCommand.command_ref (unique) and
its content hash. Many ledger rows may reference one command.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28

"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "posting_command",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("command_ref", sa.String(64), nullable=False, unique=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.add_column(
        "stock_ledger",
        sa.Column(
            "command_id",
            sa.Integer(),
            sa.ForeignKey("posting_command.id"),
            nullable=True,
        ),
    )
    op.create_index("ix_stock_ledger_command_id", "stock_ledger", ["command_id"])

    # Replace the old single-ledger idempotency key with the command linkage.
    op.drop_constraint("stock_ledger_external_ref_key", "stock_ledger", type_="unique")
    op.drop_column("stock_ledger", "external_ref")


def downgrade() -> None:
    op.add_column(
        "stock_ledger", sa.Column("external_ref", sa.String(64), nullable=True)
    )
    op.create_unique_constraint(
        "stock_ledger_external_ref_key", "stock_ledger", ["external_ref"]
    )
    op.drop_index("ix_stock_ledger_command_id", table_name="stock_ledger")
    op.drop_column("stock_ledger", "command_id")
    op.drop_table("posting_command")
