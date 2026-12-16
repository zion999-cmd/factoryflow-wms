"""0048 出库承诺与履约跟进。历史交期未知，优先级按普通处理。"""
import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = depends_on = None


def upgrade():
    op.add_column("outbound_order", sa.Column("promised_at", sa.DateTime(timezone=True)))
    op.add_column("outbound_order", sa.Column("priority", sa.String(12),
                                             nullable=False, server_default="normal"))
    op.create_check_constraint("ck_outbound_priority", "outbound_order", "priority IN ('normal','urgent')")
    op.create_table("fulfilment_note",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("outbound_order.id"), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("reason", sa.String(24), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("order_id", "revision", name="uq_fulfilment_revision"),
        sa.CheckConstraint("revision > 0", name="ck_fulfilment_revision"))


def downgrade():
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS(SELECT 1 FROM fulfilment_note)
            OR EXISTS(SELECT 1 FROM outbound_order WHERE promised_at IS NOT NULL OR priority != 'normal')
    """)):
        raise RuntimeError("已有发运承诺或跟进事实，请恢复升级前备份。")
    op.drop_table("fulfilment_note")
    op.drop_constraint("ck_outbound_priority", "outbound_order", type_="check")
    op.drop_column("outbound_order", "priority")
    op.drop_column("outbound_order", "promised_at")
