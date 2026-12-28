"""Allow warehouse value-added tasks. Existing task rows are unchanged."""

from alembic import op
import sqlalchemy as sa

revision = "0074"
down_revision = "0073"
branch_labels = depends_on = None
ORIGINAL = "'putaway','transfer','pick','count','repack','removal','replenish','relocation','production'"


def set_kinds(kinds):
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", f"kind IN ({kinds})"
    )


def upgrade():
    set_kinds(ORIGINAL + ",'vas'")


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS(SELECT 1 FROM warehouse_task WHERE kind='vas')")
    ):
        raise RuntimeError("已有增值作业证据，不可降级。")
    set_kinds(ORIGINAL)
