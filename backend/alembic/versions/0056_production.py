"""0056 生产工单及展开物料需求。"""
import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "production_order",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("priority", sa.String(12), nullable=False),
        sa.Column("custody", sa.String(8), nullable=False),
        sa.Column("required_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("responsible", sa.String(64), nullable=False),
        sa.Column("note", sa.String(240)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("warehouse_id", "owner_id", "order_no", name="uq_production_reference"),
        sa.CheckConstraint("state IN ('draft','released','cancelled','closed')", name="ck_production_state"),
        sa.CheckConstraint("priority IN ('normal','urgent')", name="ck_production_priority"),
        sa.CheckConstraint("custody IN ('wms','mes')", name="ck_production_custody"),
        sa.CheckConstraint("version > 0", name="ck_production_version"),
    )
    op.create_table(
        "production_line",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("production_order.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=False, index=True),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.UniqueConstraint("order_id", "product_id", name="uq_production_product"),
        sa.UniqueConstraint("order_id", "line_no", name="uq_production_line"),
        sa.CheckConstraint("qty > 0 AND line_no > 0", name="ck_production_quantity"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM production_order)")):
        raise RuntimeError("存在生产需求，请使用备份恢复。")
    op.drop_table("production_line")
    op.drop_table("production_order")
