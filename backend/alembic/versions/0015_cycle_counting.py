"""P0004.2-E: cycle counting (plan / scope / result / variance / adjustment).

Freeze uses the existing `stock_hold`; posting uses the existing engine; the
concurrency guarantee for S-19 is a **partial unique index** on
`count_scope(location_id) WHERE state='active'`, so two sessions cannot open
overlapping plans for one location regardless of application timing.
"""
from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

PLAN_STATES = ("draft", "open", "counting", "reviewed", "approved", "posted", "closed", "cancelled")
PLAN_METHODS = ("full", "zone", "location", "identity")
SCOPE_STATES = ("active", "released")
RESULT_STATES = ("counted", "superseded")
VARIANCE_STATES = ("open", "reviewed", "approved", "rejected", "closed")
ADJUSTMENT_STATES = ("approved", "posted", "cancelled")


def _in(values):
    return "','".join(values)


def upgrade() -> None:
    op.create_table(
        "count_plan",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_no", sa.String(64), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouse.id"), nullable=False),
        sa.Column("zone_id", sa.Integer(), sa.ForeignKey("zone.id")),
        sa.Column("method", sa.String(16), nullable=False, server_default="location"),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("review_threshold", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("plan_no", name="uq_count_plan_no"),
        sa.CheckConstraint(f"state IN ('{_in(PLAN_STATES)}')", name="ck_count_plan_state"),
        sa.CheckConstraint(f"method IN ('{_in(PLAN_METHODS)}')", name="ck_count_plan_method"),
    )
    op.create_index("ix_count_plan_no", "count_plan", ["plan_no"])
    op.create_index("ix_count_plan_warehouse", "count_plan", ["warehouse_id"])
    op.create_index("ix_count_plan_state", "count_plan", ["state"])

    op.create_table(
        "count_scope",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("count_plan.id", ondelete="CASCADE"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id")),
        sa.Column("state", sa.String(16), nullable=False, server_default="active"),
        sa.Column("hold_id", sa.Integer(), sa.ForeignKey("stock_hold.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"state IN ('{_in(SCOPE_STATES)}')", name="ck_count_scope_state"),
    )
    op.create_index("ix_count_scope_plan", "count_scope", ["plan_id"])
    op.create_index("ix_count_scope_location", "count_scope", ["location_id"])
    op.create_index("ix_count_scope_identity", "count_scope", ["identity_id"])
    op.create_index("ix_count_scope_state", "count_scope", ["state"])
    # S-19: one active plan per location, enforced by PostgreSQL.
    op.create_index(
        "uq_count_scope_active_location",
        "count_scope",
        ["location_id"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )

    op.create_table(
        "count_result",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("count_plan.id"), nullable=False),
        sa.Column("scope_id", sa.Integer(), sa.ForeignKey("count_scope.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("book_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("counted_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("round", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("counted_by", sa.String(64), nullable=False, server_default="system"),
        sa.Column("evidence_ref", sa.String(200), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="counted"),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("command_ref", name="uq_count_result_cmd"),
        sa.CheckConstraint("counted_qty >= 0", name="ck_count_result_qty"),
        sa.CheckConstraint("book_qty >= 0", name="ck_count_result_book"),
        sa.CheckConstraint(f"state IN ('{_in(RESULT_STATES)}')", name="ck_count_result_state"),
    )
    op.create_index("ix_count_result_plan", "count_result", ["plan_id"])
    op.create_index("ix_count_result_scope", "count_result", ["scope_id"])
    op.create_index("ix_count_result_location", "count_result", ["location_id"])
    op.create_index("ix_count_result_identity", "count_result", ["identity_id"])

    op.create_table(
        "count_variance",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("count_plan.id"), nullable=False),
        sa.Column("count_result_id", sa.Integer(), sa.ForeignKey("count_result.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("book_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("counted_qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("delta", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="open"),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("reviewed_by", sa.String(64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_evidence", sa.String(200), nullable=True),
        sa.Column("approval_grant_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("count_result_id", name="uq_count_variance_result"),
        sa.CheckConstraint(f"state IN ('{_in(VARIANCE_STATES)}')", name="ck_count_variance_state"),
        # The delta is derived, never asserted independently.
        sa.CheckConstraint("delta = counted_qty - book_qty", name="ck_count_variance_delta"),
    )
    op.create_index("ix_count_variance_plan", "count_variance", ["plan_id"])
    op.create_index("ix_count_variance_result", "count_variance", ["count_result_id"])
    op.create_index("ix_count_variance_state", "count_variance", ["state"])

    op.create_table(
        "count_adjustment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("count_plan.id"), nullable=False),
        sa.Column("variance_id", sa.Integer(), sa.ForeignKey("count_variance.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False),
        sa.Column("identity_id", sa.Integer(), sa.ForeignKey("inventory_identity.id"), nullable=False),
        sa.Column("qty_delta", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="approved"),
        sa.Column("approval_grant_id", sa.String(64), nullable=False),
        sa.Column("approved_by", sa.String(64), nullable=False),
        sa.Column("command_ref", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("variance_id", name="uq_count_adjustment_variance"),
        sa.UniqueConstraint("command_ref", name="uq_count_adjustment_cmd"),
        sa.CheckConstraint("qty_delta <> 0", name="ck_count_adjustment_delta"),
        sa.CheckConstraint(f"state IN ('{_in(ADJUSTMENT_STATES)}')", name="ck_count_adjustment_state"),
    )
    op.create_index("ix_count_adjustment_plan", "count_adjustment", ["plan_id"])
    op.create_index("ix_count_adjustment_variance", "count_adjustment", ["variance_id"])
    op.create_index("ix_count_adjustment_state", "count_adjustment", ["state"])

    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", "kind IN ('putaway','transfer','pick','count')"
    )


def downgrade() -> None:
    bind = op.get_bind()
    posted = bind.execute(
        sa.text("SELECT count(*) FROM count_adjustment WHERE state = 'posted'")
    ).scalar_one()
    if posted:
        raise RuntimeError("downgrade blocked: posted count adjustments exist")
    op.drop_constraint("ck_warehouse_task_kind", "warehouse_task", type_="check")
    op.create_check_constraint(
        "ck_warehouse_task_kind", "warehouse_task", "kind IN ('putaway','transfer','pick')"
    )
    for table in ("count_adjustment", "count_variance", "count_result", "count_scope", "count_plan"):
        op.drop_table(table)
