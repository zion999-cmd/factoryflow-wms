"""P0004.1.1: persisted reservation quantities + rebuild approval binding.

Addresses P0004.1.1 §一 and §二:

  * `reservation_group` gains `allocated_qty` and `shortfall_qty`, so a partial
    allocation is a *persisted fact* rather than a transient Python attribute.
    INV-18 becomes:  total_qty = allocated_qty + shortfall_qty  AND
                     allocated_qty = Σ(allocation.qty)
  * `reservation_rebuild_run` gains `snapshot_digest` and `approved_run_id`, so
    an apply can only be authorised against the exact dry-run snapshot a human
    reviewed.
  * `stock_hold.scope` is constrained to the known vocabulary.

Backfill is derived from the existing allocations, so it is idempotent and
consistent with what the service already wrote.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30

"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- reservation_group: persisted quantities (INV-18) -------------------
    op.add_column(
        "reservation_group",
        sa.Column("allocated_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
    )
    op.add_column(
        "reservation_group",
        sa.Column("shortfall_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
    )

    # Backfill from the authoritative allocations.
    op.execute(
        """
        UPDATE reservation_group g
           SET allocated_qty = COALESCE((
                 SELECT sum(a.qty) FROM reservation_allocation a WHERE a.group_id = g.id
               ), 0)
        """
    )
    op.execute(
        """
        UPDATE reservation_group g
           SET shortfall_qty = GREATEST(g.total_qty - g.allocated_qty, 0)
        """
    )

    op.create_check_constraint(
        "ck_reservation_quantities",
        "reservation_group",
        "allocated_qty >= 0 AND shortfall_qty >= 0 AND total_qty = allocated_qty + shortfall_qty",
    )

    # --- rebuild run: approval is bound to a reviewed snapshot --------------
    op.add_column("reservation_rebuild_run", sa.Column("snapshot_digest", sa.String(64)))
    op.add_column("reservation_rebuild_run", sa.Column("approved_run_id", sa.String(36)))
    op.create_index(
        "ix_rebuild_run_snapshot_digest", "reservation_rebuild_run", ["snapshot_digest"]
    )

    # --- hold scope vocabulary ---------------------------------------------
    op.create_check_constraint(
        "ck_hold_scope",
        "stock_hold",
        "scope IN ('location','identity','hu','batch')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_hold_scope", "stock_hold", type_="check")
    op.drop_index("ix_rebuild_run_snapshot_digest", table_name="reservation_rebuild_run")
    op.drop_column("reservation_rebuild_run", "approved_run_id")
    op.drop_column("reservation_rebuild_run", "snapshot_digest")
    op.drop_constraint("ck_reservation_quantities", "reservation_group", type_="check")
    op.drop_column("reservation_group", "shortfall_qty")
    op.drop_column("reservation_group", "allocated_qty")
