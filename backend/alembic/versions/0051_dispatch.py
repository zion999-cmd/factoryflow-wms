"""0051 发运要求和现场实物复核、装卸记录。"""
import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = depends_on = None


def upgrade():
    op.add_column("outbound_order", sa.Column("dispatch_mode", sa.String(12), nullable=False, server_default="direct"))
    op.create_check_constraint("ck_outbound_dispatch", "outbound_order", "dispatch_mode IN ('direct','checked')")
    op.create_table(
        "shipment_check",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("shipment_id", sa.Integer, sa.ForeignKey("shipment.id"), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.clock_timestamp()),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("observed", sa.JSON),
        sa.Column("transport_ref", sa.String(120)),
        sa.Column("note", sa.String(500)),
        sa.UniqueConstraint("shipment_id", "revision", name="uq_shipment_check_revision"),
        sa.CheckConstraint("revision > 0 AND action IN ('verify','load','unload')", name="ck_shipment_check_action"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("select exists(select 1 from outbound_order where dispatch_mode <> 'direct') "
                                    "or exists(select 1 from shipment_check)")):
        raise RuntimeError("已登记发运要求或实物记录，请从备份恢复。")
    op.drop_table("shipment_check")
    op.drop_constraint("ck_outbound_dispatch", "outbound_order", type_="check")
    op.drop_column("outbound_order", "dispatch_mode")
