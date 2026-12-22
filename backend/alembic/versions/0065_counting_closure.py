"""0065 盘点闭环：范围与策略、应盘项目、任务分派、复盘失效与空库位核实。

P0007 §5.12 / §12：盘点从「手动列库位 + 单次录入」补齐为完整业务闭环。

* `count_plan` 记录服务端解析出的范围类型（warehouse / zone / locations / product）与策略
  （full / cycle / spot）、抽盘样本量、任务分派与被分派人认领时间；`method` 允许 `product`。
* `count_item` 保存服务端根据范围确定并冻结的**应盘项目**（库位 × 库存身份；空库位一项
  `identity_id IS NULL` 表示「空库位实物核实」），是关闭核清与完成进度的唯一依据。
* `count_result.identity_id` / `uom` 允许为空：空库位核实项没有库存身份（实盘 0），不得
  用虚构身份代表；空库位若发现实物必须逐项指明真实库存身份。
* `count_variance.state` 增加 `superseded`：复盘（新一轮实盘）使旧差异及其未过账调整失效，
  历史记录保留不删除。
"""
from alembic import op
import sqlalchemy as sa

revision = "0065"
down_revision = "0064"
branch_labels = depends_on = None


def upgrade():
    op.add_column("count_plan", sa.Column(
        "scope_kind", sa.String(16), nullable=False, server_default="locations"))
    op.add_column("count_plan", sa.Column(
        "policy", sa.String(16), nullable=False, server_default="full"))
    op.add_column("count_plan", sa.Column(
        "product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=True))
    op.add_column("count_plan", sa.Column("sample_size", sa.Integer(), nullable=True))
    op.add_column("count_plan", sa.Column("assigned_to", sa.String(64), nullable=True))
    op.add_column("count_plan", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("count_plan", sa.Column("assigned_by", sa.String(64), nullable=True))
    op.add_column("count_plan", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_count_plan_scope_kind", "count_plan",
        "scope_kind IN ('warehouse','zone','locations','product')")
    op.create_check_constraint(
        "ck_count_plan_policy", "count_plan", "policy IN ('full','cycle','spot')")
    op.create_check_constraint(
        "ck_count_plan_sample_size", "count_plan",
        "sample_size IS NULL OR sample_size > 0")
    op.drop_constraint("ck_count_plan_method", "count_plan", type_="check")
    op.create_check_constraint(
        "ck_count_plan_method", "count_plan",
        "method IN ('full','zone','location','identity','product')")

    op.create_table(
        "count_item",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("count_plan.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("scope_id", sa.Integer(), sa.ForeignKey("count_scope.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"),
                  nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("product.id"), nullable=True),
        sa.Column("uom", sa.String(16), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.CheckConstraint("state IN ('pending','counted')", name="ck_count_item_state"),
    )
    op.create_index("ix_count_item_plan", "count_item", ["plan_id"])
    op.create_index("ix_count_item_scope", "count_item", ["scope_id"])
    op.create_index("ix_count_item_location", "count_item", ["location_id"])
    op.create_index("ix_count_item_identity", "count_item", ["identity_id"])
    op.create_index(
        "uq_count_item_identity", "count_item", ["plan_id", "location_id", "identity_id"],
        unique=True, postgresql_where=sa.text("identity_id IS NOT NULL"))
    op.create_index(
        "uq_count_item_empty", "count_item", ["plan_id", "location_id"],
        unique=True, postgresql_where=sa.text("identity_id IS NULL"))

    op.drop_constraint("ck_count_variance_state", "count_variance", type_="check")
    op.create_check_constraint(
        "ck_count_variance_state", "count_variance",
        "state IN ('open','reviewed','approved','rejected','closed','superseded')")

    op.alter_column("count_result", "identity_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column("count_result", "uom", existing_type=sa.String(16), nullable=True)


def downgrade():
    # 空库位核实项没有身份，无法在 NOT NULL 约束下保留；存在这类记录时拒绝降级，避免伪造身份。
    bind = op.get_bind()
    empty = bind.scalar(sa.text(
        "select exists(select 1 from count_result where identity_id is null)"))
    if empty:
        raise RuntimeError("已有空库位核实记录，禁止降级为强制库存身份的旧结构。")
    op.alter_column("count_result", "uom", existing_type=sa.String(16), nullable=False)
    op.alter_column("count_result", "identity_id", existing_type=sa.Integer(), nullable=False)
    bind.execute(sa.text(
        "update count_variance set state = 'open' where state = 'superseded'"))
    op.drop_constraint("ck_count_variance_state", "count_variance", type_="check")
    op.create_check_constraint(
        "ck_count_variance_state", "count_variance",
        "state IN ('open','reviewed','approved','rejected','closed')")
    op.drop_index("uq_count_item_empty", table_name="count_item")
    op.drop_index("uq_count_item_identity", table_name="count_item")
    op.drop_table("count_item")
    op.drop_constraint("ck_count_plan_method", "count_plan", type_="check")
    op.create_check_constraint(
        "ck_count_plan_method", "count_plan",
        "method IN ('full','zone','location','identity')")
    for name in ("ck_count_plan_sample_size", "ck_count_plan_policy", "ck_count_plan_scope_kind"):
        op.drop_constraint(name, "count_plan", type_="check")
    for column in ("claimed_at", "assigned_by", "assigned_at", "assigned_to", "sample_size",
                   "policy", "scope_kind"):
        op.drop_column("count_plan", column)
    op.drop_constraint("count_plan_product_id_fkey", "count_plan", type_="foreignkey")
    op.drop_column("count_plan", "product_id")
