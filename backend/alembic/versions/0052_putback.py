"""0052 在出库余量处置记录中保留退拣依据。"""
import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = depends_on = None


def _actions(values):
    op.drop_constraint("ck_outbound_disposition_action", "outbound_disposition", type_="check")
    op.create_check_constraint("ck_outbound_disposition_action", "outbound_disposition", f"action IN ({values})")


def upgrade():
    _actions("'stop','reopen','discard_plan','putback'")


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from outbound_disposition where action='putback')")):
        raise RuntimeError("已有退拣记录，请使用升级前备份恢复。")
    _actions("'stop','reopen','discard_plan'")
