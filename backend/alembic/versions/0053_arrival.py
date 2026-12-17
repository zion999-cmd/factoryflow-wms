"""0053 分车到货通知、预约与原单行计划。"""
import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = depends_on = None


def upgrade():
    timestamp = sa.DateTime(timezone=True)
    op.create_table(
        "arrival_notice",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("notice_no", sa.String(64), nullable=False, unique=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("inbound_order.id"), nullable=False),
        sa.Column("dock_id", sa.Integer(), sa.ForeignKey("location.id")),
        sa.Column("expected_at", timestamp, nullable=False),
        sa.Column("initial_expected_at", timestamp, nullable=False),
        sa.Column("window_end", timestamp),
        sa.Column("supplier_ref", sa.String(120)),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("changed_by", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(200)),
        sa.Column("created_at", timestamp, nullable=False, server_default=sa.func.now()),
        sa.Column("changed_at", timestamp, nullable=False),
        sa.Column("receipt_id", sa.Integer(), sa.ForeignKey("receipt.id"), unique=True),
        sa.CheckConstraint("state IN ('expected','scheduled','arrived','cancelled')", name="ck_arrival_state"),
        sa.CheckConstraint("version > 0", name="ck_arrival_revision"),
        sa.CheckConstraint("(state = 'arrived') = (receipt_id IS NOT NULL)", name="ck_arrival_receipt"),
        sa.CheckConstraint("(dock_id IS NULL AND window_end IS NULL AND state IN ('expected','cancelled')) OR "
                           "(dock_id IS NOT NULL AND window_end IS NOT NULL AND window_end > expected_at "
                           "AND state != 'expected')", name="ck_arrival_window"),
    )
    op.create_index("ix_arrival_notice_order_id", "arrival_notice", ["order_id"])
    op.create_index("ix_arrival_slot", "arrival_notice", ["dock_id", "expected_at", "window_end"])
    op.create_table(
        "arrival_plan_line",
        sa.Column("notice_id", sa.Integer(), sa.ForeignKey("arrival_notice.id"), primary_key=True),
        sa.Column("inbound_line_id", sa.Integer(), sa.ForeignKey("inbound_line.id"), primary_key=True),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_arrival_line_qty"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from arrival_notice)")):
        raise RuntimeError("已有到货通知，请先核对业务并使用升级前备份恢复。")
    op.drop_table("arrival_plan_line")
    op.drop_table("arrival_notice")
