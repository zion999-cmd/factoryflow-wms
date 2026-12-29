"""Capture provable definition versions without reconstructing missing history."""
from alembic import op
import sqlalchemy as sa

revision = "0078"
down_revision = "0077"
branch_labels = depends_on = None


def upgrade():
    op.execute("LOCK TABLE definition_item IN SHARE ROW EXCLUSIVE MODE")
    op.create_table(
        "definition_revision",
        # Snapshot identifiers must outlive a retired installation record.
        sa.Column("item_id", sa.Integer, primary_key=True),
        sa.Column("group_code", sa.String(64), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(400), nullable=False),
        sa.Column("sort_order", sa.Integer, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("actor", sa.String(128)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("""
        INSERT INTO definition_revision
            (item_id,group_code,code,version,operation,name,description,sort_order,active)
        SELECT id,group_code,code,version,'baseline',name,description,sort_order,active FROM definition_item
    """)


def downgrade():
    op.execute("LOCK TABLE definition_item, definition_revision IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS (SELECT FROM definition_revision WHERE operation <> 'baseline')"
    )):
        raise RuntimeError("已有字典变更历史，禁止丢弃版本。请使用停写备份恢复。")
    op.drop_table("definition_revision")
