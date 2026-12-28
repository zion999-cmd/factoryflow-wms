"""Versioned assistant configuration, independent of warehouse facts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0075"
down_revision = "0074"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "assistant_publication",
        sa.Column("kind", sa.String(24), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("document", JSONB(), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("version>0", name="ck_assistant_publication_version"),
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS(SELECT FROM assistant_publication)")
    ):
        raise RuntimeError("已有助手发布记录，降级会丢失发布控制及审计依据。")
    op.drop_table("assistant_publication")
