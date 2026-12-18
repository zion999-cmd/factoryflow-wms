"""0061 异常换装的原案、实际目标和守恒过账凭证。"""
from alembic import op
import sqlalchemy as sa

revision = "0061"
down_revision = "0060"
branch_labels = depends_on = None

STATES = "'open','investigated','restore','scrap','recovered','posted','disposed','closed'"


def _states(allowed):
    op.drop_constraint("ck_incident_state", "stock_incident", type_="check")
    op.create_check_constraint("ck_incident_state", "stock_incident",
                               f"state IN ({allowed}) AND version > 0 AND qty > 0")


def upgrade():
    _states(STATES + ",'repack','repacked'")
    op.create_table("incident_repack",
        sa.Column("incident_id", sa.Integer(), sa.ForeignKey("stock_incident.id"), primary_key=True),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("command_id", sa.Integer(), sa.ForeignKey("posting_command.id"), nullable=False, unique=True),
        sa.Column("container", sa.String(64), nullable=False))


def downgrade():
    if op.get_bind().scalar(sa.text(
            "select exists(select from incident_action where action in ('repack','package'))")):
        raise RuntimeError("已存在换装判定或实作记录，禁止丢弃历史。")
    op.drop_table("incident_repack")
    _states(STATES)
