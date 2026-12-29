"""Counterparty statements without any writes to inventory."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0083"
down_revision = "0082"
branch_labels = depends_on = None


def stamped():
    return (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
    )


def upgrade():
    op.create_table(
        "statement_rule",
        *stamped(),
        sa.Column(
            "warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=False
        ),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False),
        sa.Column(
            "partner_id", sa.Integer, sa.ForeignKey("partner.id"), nullable=False
        ),
        sa.Column("side", sa.String(12), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("policy", JSONB, nullable=False),
        sa.Column("party", JSONB, nullable=False),
        sa.UniqueConstraint(
            "warehouse_id",
            "owner_id",
            "side",
            "partner_id",
            "title",
            "version",
            name="uq_statement_version",
        ),
        sa.CheckConstraint("side in ('customer','supplier') AND version>0"),
    )
    op.create_table(
        "statement_batch",
        *stamped(),
        sa.Column(
            "rule_id", sa.Integer, sa.ForeignKey("statement_rule.id"), nullable=False
        ),
        sa.Column("filename", sa.String(120), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("original", sa.Text, nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("summary", JSONB, nullable=False),
        sa.UniqueConstraint("rule_id", "digest", name="uq_statement_digest"),
    )
    op.create_index("ix_statement_batches", "statement_batch", ["rule_id", "at"])
    op.create_table(
        "statement_review",
        *stamped(),
        sa.Column(
            "batch_id", sa.Integer, sa.ForeignKey("statement_batch.id"), nullable=False
        ),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("opinion", sa.String(512), nullable=False),
        sa.UniqueConstraint("batch_id", name="uq_statement_review"),
        sa.CheckConstraint("decision in ('confirmed','disputed')"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM statement_rule)")):
        raise RuntimeError("存在企业对账规则或在办批次，不能无损降级。")
    for name in ("statement_review", "statement_batch", "statement_rule"):
        op.drop_table(name)
