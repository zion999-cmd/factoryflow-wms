"""Preserve the actual counterparty at issue. Never infer it from free-text references."""
from alembic import op
import sqlalchemy as sa

revision = "0079"
down_revision = "0078"
branch_labels = depends_on = None

ORDERS = ("inbound_order", "outbound_order")


def upgrade():
    op.add_column("partner", sa.Column("classification", sa.JSON(none_as_null=True)))
    for table in ORDERS:
        op.add_column(table, sa.Column("partner_id", sa.Integer))
        op.add_column(table, sa.Column("partner_snapshot", sa.JSON(none_as_null=True)))
        op.create_foreign_key(f"fk_{table}_partner", table, "partner", ["partner_id"], ["id"])
        op.create_check_constraint(f"ck_{table}_partner", table,
                                   "(partner_id IS NULL) = (partner_snapshot IS NULL)")
        op.create_index(f"ix_{table}_partner_id", table, ["partner_id"])


def downgrade():
    op.execute("LOCK TABLE partner, inbound_order, outbound_order IN ACCESS EXCLUSIVE MODE")
    conn = op.get_bind()
    if conn.scalar(sa.text("SELECT EXISTS(SELECT FROM partner WHERE classification IS NOT NULL)")) or any(
        conn.scalar(sa.text(f"SELECT EXISTS(SELECT FROM {table} WHERE partner_id IS NOT NULL)"))
        for table in ORDERS
    ):
        raise RuntimeError("业务伙伴已有分类或单据引用，不能丢弃关联，请使用停写备份恢复。")
    for table in reversed(ORDERS):
        op.drop_index(f"ix_{table}_partner_id", table_name=table)
        op.drop_constraint(f"ck_{table}_partner", table)
        op.drop_constraint(f"fk_{table}_partner", table)
        op.drop_column(table, "partner_snapshot")
        op.drop_column(table, "partner_id")
    op.drop_column("partner", "classification")
