"""0063 暂存绑定记录产生它的拣货过账命令（脱托与换箱证明的精确依据）。"""
from alembic import op
import sqlalchemy as sa

revision = "0063"
down_revision = "0062"
branch_labels = depends_on = None


def upgrade():
    # `staging_binding` 记录拣出这批暂存的过账命令。整托拣货时它是把容器身份带到暂存的命令，
    # 部分拣货时它是把散件从容器身份脱托到暂存散件身份的命令。证明（`valid_binding` 的脱托
    # 与装箱链）只认该命令的两行守恒流水及其任务行，不再从同身份的历史流水中累计。
    op.add_column("staging_binding", sa.Column(
        "pick_command_id", sa.Integer(), sa.ForeignKey("posting_command.id"), nullable=True))
    op.create_index("ix_staging_binding_pick_command", "staging_binding",
                    ["pick_command_id"])


def downgrade():
    # 脱托绑定（暂存身份有别于分配身份）依赖该列作为唯一精确证明；存在此类绑定即拒绝降级，
    # 避免它们变得无法证明。普通绑定（身份与分配相同）不需要该列，可以降级。
    bound = op.get_bind().scalar(sa.text("""
        select exists(
          select 1 from staging_binding b
          join outbound_allocation a on a.id = b.allocation_id
          where b.identity_id <> a.identity_id)"""))
    if bound:
        raise RuntimeError("已有依赖拣货过账命令的脱托暂存绑定，禁止丢弃证明关联。")
    op.drop_index("ix_staging_binding_pick_command", table_name="staging_binding")
    op.drop_column("staging_binding", "pick_command_id")
