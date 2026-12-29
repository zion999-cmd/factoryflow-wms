"""Preserve exact command attribution for newly inserted facts only."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0081"
down_revision = "0080"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "business_origin",
        sa.Column("source", sa.String(48), primary_key=True),
        sa.Column("row_id", sa.BigInteger(), primary_key=True),
        sa.Column("command_id", sa.Integer(), sa.ForeignKey("api_command.id")),
        sa.Column("capability_id", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("delegated_by", sa.String(64)),
        sa.Column("operation", sa.String(64)),
        sa.Column("roles", ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
    )
    op.create_index("ix_business_origin_command", "business_origin", ["command_id"])
    op.execute("""CREATE FUNCTION protect_business_origin() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'business_origin is append only'; END $$""")
    op.execute("""CREATE TRIGGER business_origin_immutable BEFORE UPDATE OR DELETE ON business_origin
      FOR EACH ROW EXECUTE FUNCTION protect_business_origin()""")


def downgrade():
    op.execute("LOCK TABLE business_origin IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM business_origin)")):
        raise RuntimeError("已记录命令与业务凭证的关系，禁止丢弃。请恢复升级前备份。")
    op.drop_table("business_origin")
    op.execute("DROP FUNCTION protect_business_origin()")
