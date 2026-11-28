"""Initial schema: warehouse, location, product, stock ledger and balance.

The stock ledger is append-only: a trigger blocks UPDATE and DELETE.
The balance has a unique key on (location_id, product_id, batch) with
NULLS NOT DISTINCT so a null batch is a concrete key value.

Revision ID: 0001
Revises:
Create Date: 2026-11-28

"""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "warehouse",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "location",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "warehouse_id",
            sa.Integer(),
            sa.ForeignKey("warehouse.id"),
            nullable=False,
        ),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="bulk"),
    )
    op.create_index("ix_location_warehouse_id", "location", ["warehouse_id"])

    op.create_table(
        "product",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sku", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False, server_default="EA"),
        sa.Column(
            "batch_tracked", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )

    op.create_table(
        "stock_ledger",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.Integer(),
            sa.ForeignKey("warehouse.id"),
            nullable=False,
        ),
        sa.Column(
            "location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column(
            "product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False
        ),
        sa.Column("batch", sa.String(64), nullable=True),
        sa.Column("qty_change", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("movement_type", sa.String(32), nullable=False),
        sa.Column("task_ref", sa.String(64), nullable=True),
        sa.Column("external_ref", sa.String(64), nullable=True, unique=True),
        sa.Column("actor", sa.String(64), nullable=False, server_default="system"),
        sa.Column("note", sa.String(500), nullable=True),
    )
    op.create_index(
        "ix_stock_ledger_key", "stock_ledger", ["location_id", "product_id", "batch"]
    )
    op.create_index(
        "ix_stock_ledger_product_at", "stock_ledger", ["product_id", "at"]
    )
    op.create_index("ix_stock_ledger_warehouse_id", "stock_ledger", ["warehouse_id"])

    op.create_table(
        "stock_balance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "warehouse_id",
            sa.Integer(),
            sa.ForeignKey("warehouse.id"),
            nullable=False,
        ),
        sa.Column(
            "location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column(
            "product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False
        ),
        sa.Column("batch", sa.String(64), nullable=True),
        sa.Column("on_hand", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("reserved", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "location_id",
            "product_id",
            "batch",
            name="uq_stock_balance_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_stock_balance_product", "stock_balance", ["product_id", "warehouse_id"]
    )

    # Append-only ledger: a mistake is corrected by a new row, never by UPDATE/DELETE.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION block_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only: rows cannot be updated or deleted',
                TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER stock_ledger_append_only
        BEFORE UPDATE OR DELETE ON stock_ledger
        FOR EACH ROW EXECUTE FUNCTION block_change();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS stock_ledger_append_only ON stock_ledger")
    op.execute("DROP FUNCTION IF EXISTS block_change()")
    op.drop_table("stock_balance")
    op.drop_table("stock_ledger")
    op.drop_table("product")
    op.drop_table("location")
    op.drop_table("warehouse")
