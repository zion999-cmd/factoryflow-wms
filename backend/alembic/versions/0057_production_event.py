"""0057 工单备料任务及生产交接事件。"""
import sqlalchemy as sa
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = depends_on = None

KINDS = "'putaway','transfer','pick','count','repack','removal','replenish','relocation'"


def task_kind(kinds):
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint("ck_warehouse_task_kind", "warehouse_task", f"kind IN ({kinds})")


def upgrade():
    task_kind(KINDS + ",'production'")
    op.create_table("production_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        *[sa.Column(field, sa.Integer(), sa.ForeignKey(table + ".id"), nullable=False)
          for field, table in (("warehouse_id", "warehouse"), ("owner_id", "owner"),
              ("line_id", "production_line"), ("group_id", "reservation_group"), ("task_id", "warehouse_task"))],
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("issued_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("event_no", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("note", sa.String(200)),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("warehouse_id", "owner_id", "event_no", name="uq_production_event"),
        sa.CheckConstraint("qty > 0 AND issued_qty >= 0 AND issued_qty <= qty", name="ck_production_event_qty"),
        sa.CheckConstraint("action IN ('prepare','withdraw','deliver','handover','consume','return')",
                           name="ck_production_action"))
    for field in ("line_id", "group_id", "task_id"):
        op.create_index("ix_production_event_" + field, "production_event", [field])


def downgrade():
    task_kind(KINDS)
    op.drop_table("production_event")
