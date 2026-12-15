"""0046 出库暂存装箱关联。既有库存、预占及暂存行保持原样。"""
import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = depends_on = None


def upgrade() -> None:
    op.create_table(
        "staging_pack_event",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("binding_id", sa.Integer, sa.ForeignKey("staging_binding.id"), nullable=False),
        sa.Column("allocation_id", sa.Integer, sa.ForeignKey("outbound_allocation.id"), nullable=False),
        sa.Column("packing_unit_id", sa.Integer, sa.ForeignKey("packing_unit.id"), nullable=False),
        sa.Column("command_id", sa.Integer, sa.ForeignKey("posting_command.id"), nullable=False, unique=True),
        sa.Column("from_identity_id", sa.Integer, sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("to_identity_id", sa.Integer, sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('load','unload')", name="ck_staging_pack_kind"),
        sa.CheckConstraint("qty > 0 AND from_identity_id <> to_identity_id",
                           name="ck_staging_pack_transition"),
    )
    for column in ("binding_id", "packing_unit_id"):
        op.create_index(f"ix_staging_pack_event_{column}", "staging_pack_event", [column])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM staging_pack_event)")):
        raise RuntimeError("已有装箱证据，禁止降级丢失追溯。请恢复升级前备份。")
    op.drop_table("staging_pack_event")
