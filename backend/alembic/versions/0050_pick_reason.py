"""0050 任务执行的短拣原因。历史事实未知，不用备注推断。"""
import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = depends_on = None


def upgrade():
    op.add_column("task_execution", sa.Column("short_reason", sa.String(24)))
    op.create_check_constraint("ck_task_execution_short_reason", "task_execution",
        "short_reason IS NULL OR (kind='confirm' AND short_reason IN "
        "('missing','damage','quality','inaccessible','other','unknown'))")


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from task_execution where short_reason is not null)")):
        raise RuntimeError("已有短拣事实，请从备份恢复。")
    op.drop_constraint("ck_task_execution_short_reason", "task_execution", type_="check")
    op.drop_column("task_execution", "short_reason")
