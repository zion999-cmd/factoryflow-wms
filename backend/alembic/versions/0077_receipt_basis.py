"""保留动态命令的最小授权依据，旧命令不补造请求事实。"""

from alembic import op
import sqlalchemy as sa

revision = "0077"
down_revision = "0076"
branch_labels = depends_on = None


def upgrade():
    op.add_column("api_command", sa.Column("receipt_basis", sa.JSON(), nullable=True))


def downgrade():
    # Even pre-upgrade commands with NULL basis would be readable by the
    # old gateway without the new checks. Serialize the check with inserts.
    op.execute("LOCK TABLE api_command IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM api_command)")):
        raise RuntimeError("已有命令回执，不能退回旧版授权行为。请核对停写备份。")
    op.drop_column("api_command", "receipt_basis")
