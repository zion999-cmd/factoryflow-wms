"""0047 单据业务审批，既有单据的制单人不作推断。"""
import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = depends_on = None


def _scope():
    return [
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("warehouse_id", sa.Integer, sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("owner_id", sa.Integer, sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
    ]


def upgrade():
    for table in ("inbound_order", "outbound_order"):
        op.add_column(table, sa.Column("created_by", sa.String(64)))
        op.add_column(table, sa.Column("responsible", sa.String(64)))
    op.create_table("review_rule", *_scope(),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("conditions", sa.JSON, nullable=False),
        sa.Column("role_ids", sa.JSON, nullable=False),
        sa.UniqueConstraint("warehouse_id", "owner_id", "kind", name="uq_review_rule_scope"),
        sa.CheckConstraint("version > 0", name="ck_review_rule_version"))
    op.create_table("document_review", *_scope(),
        sa.Column("document_id", sa.Integer, nullable=False),
        sa.Column("document_no", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("creator", sa.String(64), nullable=False),
        sa.Column("applicant", sa.String(64), nullable=False),
        sa.Column("rule_version", sa.Integer, nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("role_ids", sa.JSON, nullable=False),
        sa.Column("step", sa.Integer, nullable=False),
        sa.Column("role_id", sa.Integer, sa.ForeignKey("app_role.id")),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("kind", "document_id", "revision", name="uq_doc_review_revision"),
        sa.CheckConstraint("revision > 0 AND step > 0", name="ck_doc_review_revision"),
        sa.CheckConstraint("state IN ('pending','approved','rejected','withdrawn','invalidated','executed')",
                           name="ck_doc_review_state"))
    op.create_index("ix_doc_review_inbox", "document_review", ["warehouse_id", "owner_id", "state", "role_id"])
    op.create_table("review_action",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("review_id", sa.Integer, sa.ForeignKey("document_review.id"), nullable=False),
        sa.Column("step", sa.Integer, nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_review_action_review_id", "review_action", ["review_id"])
    op.create_index("ix_review_action_actor", "review_action", ["actor", "action"])


def downgrade():
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS(SELECT 1 FROM review_rule) OR EXISTS(SELECT 1 FROM document_review)
            OR EXISTS(SELECT 1 FROM inbound_order WHERE created_by IS NOT NULL)
            OR EXISTS(SELECT 1 FROM outbound_order WHERE created_by IS NOT NULL)
    """)):
        raise RuntimeError("已记录业务审批或制单事实，请恢复升级前备份。")
    for table in ("review_action", "document_review", "review_rule"):
        op.drop_table(table)
    for table in ("outbound_order", "inbound_order"):
        op.drop_column(table, "responsible")
        op.drop_column(table, "created_by")
