"""0054 原单明细要求的最短剩余效期。"""
import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = depends_on = None


def upgrade():
    for name in ("inbound_line", "outbound_line"):
        op.add_column(name, sa.Column("min_remaining_days", sa.Integer(), nullable=False, server_default="0"))
        op.create_check_constraint("ck_" + name + "_days", name, "min_remaining_days BETWEEN 0 AND 36500")


def downgrade():
    for name in ("inbound_line", "outbound_line"):
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS(SELECT 1 FROM {name} WHERE min_remaining_days > 0)")):
            raise RuntimeError("存在非零效期要求，请使用升级前备份恢复。")
    for name in ("inbound_line", "outbound_line"):
        op.drop_constraint("ck_" + name + "_days", name, type_="check")
        op.drop_column(name, "min_remaining_days")
