"""0055 待检判定保留实际抽检记录。"""
import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = depends_on = None


def upgrade():
    op.add_column("quality_transition", sa.Column("inspection", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text(
            "SELECT EXISTS(SELECT 1 FROM quality_transition WHERE inspection IS NOT NULL)")):
        raise RuntimeError("已登记检验事实，请使用升级前备份恢复。")
    op.drop_column("quality_transition", "inspection")
