"""Explicit receipt origin of a cross-dock allocation. Never infer historical matches."""

from alembic import op
import sqlalchemy as sa

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "outbound_allocation",
        sa.Column(
            "dock_demand_id",
            sa.Integer(),
            sa.ForeignKey("putaway_demand.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ux_dock_active",
        "outbound_allocation",
        ["dock_demand_id"],
        unique=True,
        postgresql_where=sa.text("dock_demand_id IS NOT NULL AND state <> 'released'"),
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT FROM outbound_allocation WHERE dock_demand_id IS NOT NULL)"
        )
    ):
        raise RuntimeError("已有越库关联，降级将丢失来源，请保留当前版本。")
    op.drop_index("ux_dock_active", table_name="outbound_allocation")
    op.drop_column("outbound_allocation", "dock_demand_id")
