"""0049 出库剩余处置。不得推算历史终止量。"""
from alembic import op
import sqlalchemy as sa

revision = "0049"
down_revision = "0048"
branch_labels = depends_on = None


def upgrade():
    op.add_column("outbound_line", sa.Column("waived_qty", sa.Numeric(20, 4),
                                            nullable=False, server_default="0"))
    op.create_check_constraint("ck_outbound_waived", "outbound_line",
                               "waived_qty >= 0 AND (waived_qty = 0 OR waived_qty + shipped_qty = qty)")
    op.create_table("outbound_disposition",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("outbound_order.id"), nullable=False, index=True),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("action IN ('stop','reopen','discard_plan')", name="ck_outbound_disposition_action"),
        sa.UniqueConstraint("order_id", "digest", name="uq_outbound_disposition_digest"))


def downgrade():
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS(SELECT 1 FROM outbound_disposition)
            OR EXISTS(SELECT 1 FROM outbound_line WHERE waived_qty <> 0)
    """)):
        raise RuntimeError("已有出库剩余处置，须使用升级前备份恢复。")
    op.drop_table("outbound_disposition")
    op.drop_constraint("ck_outbound_waived", "outbound_line", type_="check")
    op.drop_column("outbound_line", "waived_qty")
