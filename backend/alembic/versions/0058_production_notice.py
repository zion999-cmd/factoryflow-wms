"""0058 完工和制造退料通知关联原工单、交接任务与入库单。"""
import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = depends_on = None


def upgrade():
    op.create_table("production_notice",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("production_order.id"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("warehouse_task.id")),
        sa.Column("inbound_id", sa.Integer(), sa.ForeignKey("inbound_order.id"), nullable=False, unique=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("warehouse_id", "owner_id", "reference", name="uq_production_notice"),
        sa.CheckConstraint("(kind = 'finished' AND task_id IS NULL) OR "
                           "(kind IN ('unused','defect') AND task_id IS NOT NULL)", name="ck_production_notice_kind"))
    for field in ("order_id", "task_id"):
        op.create_index("ix_production_notice_" + field, "production_notice", [field])


def downgrade():
    op.drop_table("production_notice")
