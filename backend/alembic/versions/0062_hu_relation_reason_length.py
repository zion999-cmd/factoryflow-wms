"""0062 HU 关系 reason 容纳业务说明（契约允许 255 字）。"""
from alembic import op
import sqlalchemy as sa

revision = "0062"
down_revision = "0061"
branch_labels = depends_on = None


def upgrade():
    # `hu_relation.reason` 是容器变更的业务原因，容器能力（CAP-WEB-016）与异常换装
    # （CAP-INC-004，240 字）都把完整说明放在这里。列宽 64 与契约不一致，长说明会在过账时
    # 触发数据库截断错误。扩到 255 保留完整文本，旧数据按原值保留（varchar 扩长不重写数据）。
    op.alter_column("hu_relation", "reason", type_=sa.String(255),
                    existing_type=sa.String(64), existing_nullable=True)


def downgrade():
    long_rows = op.get_bind().scalar(sa.text(
        "select count(*) from hu_relation where length(reason) > 64"))
    if long_rows:
        raise RuntimeError("已有超过 64 字的容器原因，禁止缩窄列宽以免截断历史。")
    op.alter_column("hu_relation", "reason", type_=sa.String(64),
                    existing_type=sa.String(255), existing_nullable=True)
