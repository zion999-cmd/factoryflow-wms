"""0060 库存异常与每版处置记录。"""
import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = depends_on = None


def upgrade():
    op.create_table("stock_incident",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("owner.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("hold_id", sa.Integer(), sa.ForeignKey("stock_hold.id"), unique=True, nullable=False),
        sa.Column("reference", sa.String(64), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("reporter", sa.String(64), nullable=False),
        sa.Column("responsible", sa.String(64), nullable=False),
        sa.Column("scrap_no", sa.String(64), unique=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("reverse_document.id"), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("warehouse_id", "owner_id", "reference", name="uq_incident_reference"),
        sa.CheckConstraint("state IN ('open','investigated','restore','scrap','recovered','posted','disposed','closed')"
                        " AND version > 0 AND qty > 0", name="ck_incident_state"),
        sa.CheckConstraint("(state IN ('scrap','posted','disposed') AND scrap_no IS NOT NULL) OR "
                        "(state = 'closed') OR (state NOT IN ('scrap','posted','disposed') AND scrap_no IS NULL)",
                        name="ck_incident_scrap"))

    op.create_table("incident_action",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("incident_id", sa.Integer(), sa.ForeignKey("stock_incident.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("note", sa.String(240), nullable=False),
        sa.Column("evidence", sa.String(120), nullable=False),
        sa.Column("scrap_no", sa.String(64)),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("incident_id", "version", name="uq_incident_action"))


def downgrade():
    op.drop_table("incident_action")
    op.drop_table("stock_incident")
