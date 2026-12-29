"""Append-only process definitions and participation, no inferred historical approvals."""

from alembic import op
import sqlalchemy as sa

revision = "0080"
down_revision = "0079"
branch_labels = depends_on = None


def stamp(name):
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade():
    op.create_table(
        "flow_revision",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("topic", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("graph", sa.JSON(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("basis", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        stamp("created_at"),
        sa.UniqueConstraint("topic", "version", name="uq_flow_revision"),
        sa.CheckConstraint(
            "version>0 and state in ('draft','published','retired')",
            name="ck_flow_revision",
        ),
    )
    op.create_index(
        "ix_flow_publication", "flow_revision", ["topic", "state", "version"]
    )
    op.create_table(
        "flow_run",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "revision_id",
            sa.Integer(),
            sa.ForeignKey("flow_revision.id"),
            nullable=False,
        ),
        sa.Column(
            "approval_id",
            sa.Integer(),
            sa.ForeignKey("approval_request.id"),
            unique=True,
        ),
        sa.Column(
            "demand_id", sa.Integer(), sa.ForeignKey("putaway_demand.id"), unique=True
        ),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id")),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id")),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("path", sa.JSON(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        stamp("since"),
        sa.CheckConstraint(
            "(approval_id IS NULL) <> (demand_id IS NULL)", name="ck_flow_source"
        ),
        sa.CheckConstraint("position >= 0 and version > 0", name="ck_flow_cursor"),
    )
    op.create_index("ix_flow_run_revision", "flow_run", ["revision_id", "state"])
    op.create_index(
        "ix_flow_run_inbox", "flow_run", ["warehouse_id", "owner_id", "state"]
    )
    op.create_table(
        "flow_event",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("flow_run.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(40), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        stamp("created_at"),
        sa.UniqueConstraint("run_id", "seq", name="uq_flow_event"),
    )


def downgrade():
    op.execute("LOCK TABLE flow_revision,flow_run,flow_event IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT FROM flow_revision)")):
        raise RuntimeError(
            "存在企业流程记录，禁止降级丢失版本和在办依据。请停写并按核对后的备份恢复。"
        )
    for table in ("flow_event", "flow_run", "flow_revision"):
        op.drop_table(table)
