"""保留动态命令的最小授权依据，旧命令不补造请求事实。"""

from alembic import op
import sqlalchemy as sa

revision = "0077"
down_revision = "0076"
branch_labels = depends_on = None


def upgrade():
    op.add_column("api_command", sa.Column("receipt_basis", sa.JSON(), nullable=True))


def downgrade():
    raise RuntimeError(
        "退回 0076 会丢失回执授权依据并恢复旧的读取行为。请恢复停写备份。"
    )
