"""P0004.1.1-R01.2: exact hold allocation.

Domain semantics decided before the schema (per R01.2's explicit requirement):

  * ``stock_hold.qty``        — the business intent: how much to freeze.
  * ``stock_hold_allocation`` — the materialised claim on one balance key.
  * ``stock_balance.held``    — cache of Σ allocations; membership is verifiable
    from the allocation rows at any time.

Invariants (enforced by CHECK constraints here, by the service layer at runtime):
    I1  Σ allocation.qty  ==  stock_hold.allocated_qty
    I2  Σ allocation.qty  ==  stock_balance.held            (per balance key)
    I3  allocation.qty > 0; one row per (hold, balance key)
    I4  allocation.uom equals the hold uom and the identity uom
        (quantities are never summed across UOMs)
    I5  reserved + held <= on_hand                          (per balance key)

Backfill policy (deliberately conservative):
  * Holds that are **pinned** to a balance key (``location_id`` and
    ``identity_id`` both set) were the only ones ever counted in
    ``stock_balance.held`` before this migration, so they are allocated exactly,
    capped by the ``held`` they already contributed.
  * **Range** holds (location/hu/batch) were never materialised; they kept
    ``allocated_qty`` at 0 and rely on the *scope gate* (which blocks allocation
    in their scope regardless of quantity). Backfilling them greedily here would
    silently change frozen quantities at upgrade time, so it is not done — the
    operator can call ``reallocate_hold()`` after review.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30

"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_hold_allocation",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "hold_id", sa.Integer(), sa.ForeignKey("stock_hold.id"), nullable=False
        ),
        sa.Column(
            "location_id", sa.Integer(), sa.ForeignKey("location.id"), nullable=False
        ),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("inventory_identity.id"),
            nullable=False,
        ),
        sa.Column("qty", sa.Numeric(20, 4), nullable=False),
        sa.Column("uom", sa.String(16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "hold_id", "location_id", "identity_id", name="uq_hold_allocation_key"
        ),
        sa.CheckConstraint("qty > 0", name="ck_hold_allocation_qty"),
    )
    op.create_index("ix_hold_allocation_hold_id", "stock_hold_allocation", ["hold_id"])
    op.create_index(
        "ix_hold_allocation_balance",
        "stock_hold_allocation",
        ["location_id", "identity_id"],
    )

    op.add_column(
        "stock_hold",
        sa.Column("allocated_qty", sa.Numeric(20, 4), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_hold_allocated_not_above_qty",
        "stock_hold",
        "allocated_qty >= 0 AND allocated_qty <= qty",
    )

    # Pinned holds: allocate exactly the quantity they already froze, capped by
    # the cached `held` on that balance key (it cannot exceed it by construction).
    op.execute(
        """
        INSERT INTO stock_hold_allocation (hold_id, location_id, identity_id, qty, uom)
        SELECT h.id,
               h.location_id,
               h.identity_id,
               LEAST(h.qty, b.held),
               h.uom
          FROM stock_hold h
          JOIN stock_balance b
            ON b.location_id = h.location_id
           AND b.identity_id = h.identity_id
         WHERE h.state = 'open'
           AND h.location_id IS NOT NULL
           AND h.identity_id IS NOT NULL
           AND b.held > 0
           AND LEAST(h.qty, b.held) > 0
        """
    )

    # Keep the cached allocated_qty equal to the allocation rows (I1).
    op.execute(
        """
        UPDATE stock_hold h
           SET allocated_qty = COALESCE(
                 (SELECT sum(a.qty) FROM stock_hold_allocation a WHERE a.hold_id = h.id),
                 0
               )
        """
    )

    # Post-condition: no hold may claim more than it allocated.
    op.execute(
        """
        DO $$
        DECLARE bad int;
        BEGIN
            SELECT count(*) INTO bad
              FROM stock_hold h
              JOIN (SELECT hold_id, sum(qty) AS s
                      FROM stock_hold_allocation GROUP BY hold_id) a
                ON a.hold_id = h.id
             WHERE a.s <> h.allocated_qty;
            IF bad > 0 THEN
                RAISE EXCEPTION 'hold allocation backfill inconsistent for % hold(s)', bad;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.drop_constraint("ck_hold_allocated_not_above_qty", "stock_hold", type_="check")
    op.drop_column("stock_hold", "allocated_qty")
    op.drop_index("ix_hold_allocation_balance", table_name="stock_hold_allocation")
    op.drop_index("ix_hold_allocation_hold_id", table_name="stock_hold_allocation")
    op.drop_table("stock_hold_allocation")
