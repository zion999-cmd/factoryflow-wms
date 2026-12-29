"""Versioned report definitions and issuer-owned file evidence."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0082"
down_revision = "0081"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "report_revision",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("topic", sa.String(32), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("days", sa.Integer, nullable=False),
        sa.Column("shared", sa.Boolean, nullable=False),
        sa.Column("archived", sa.Boolean, nullable=False),
        sa.Column("design", JSONB, nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "warehouse_id",
            "owner_id",
            "topic",
            "author",
            "title",
            "version",
            name="uq_report_edition",
        ),
        sa.CheckConstraint("version>0 AND days BETWEEN 1 AND 3660"),
    )
    op.create_index(
        "ix_report_library",
        "report_revision",
        ["warehouse_id", "owner_id", "topic", "id"],
    )
    op.create_table(
        "report_run",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "revision_id",
            sa.Integer,
            sa.ForeignKey("report_revision.id"),
            nullable=False,
        ),
        sa.Column("schedule_id", sa.Integer, sa.ForeignKey("duty_schedule.id")),
        sa.Column("ticket", sa.Integer),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("worker", sa.String(64)),
        sa.Column("format", sa.String(4), nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.UniqueConstraint("schedule_id", "ticket", name="uq_report_run_ticket"),
        sa.CheckConstraint("format in ('csv','xlsx')"),
    )
    op.create_index(
        "ix_report_run_by_actor", "report_run", ["revision_id", "actor", "id"]
    )


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS(SELECT 1 FROM report_revision)")):
        raise RuntimeError("存在报表版本或运行证据，不能无损降级。")
    op.drop_table("report_run")
    op.drop_table("report_revision")
