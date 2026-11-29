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

Backfill policy (R01.2 patch F01 — verify, never clamp):
  * Holds that are **pinned** to a balance key (``location_id`` and
    ``identity_id`` both set) were the only ones ever counted in
    ``stock_balance.held`` before this migration. They are allocated with their
    **full** ``qty`` — no ``LEAST`` truncation. Before writing anything the
    migration verifies I4 (UOM), I2 (Σ per key == ``held``) and that each pinned
    hold has a balance row; any disagreement **aborts** with a diff report. An
    operator must reconcile the data and re-run; the migration never silently
    repairs frozen quantities.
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

    # ------------------------------------------------------------------
    # Pinned holds: allocate their FULL qty, never a truncated amount.
    #
    # The cached `stock_balance.held` is the only pre-existing evidence of how
    # much was really frozen, so the migration *verifies* against it instead of
    # guessing:
    #
    #   1. UOM must agree (hold / balance / identity)           — I4
    #   2. per balance key: Σ(open pinned hold qty) == held     — I2
    #   3. every pinned hold must have a balance row
    #
    # Any disagreement aborts the migration with a diff report. Auto-clamping
    # (the previous LEAST(h.qty, b.held)) would silently change frozen
    # quantities, which is exactly what must not happen on an upgrade.
    # ------------------------------------------------------------------

    # (1) UOM consistency before anything is written.
    op.execute(
        """
        DO $$
        DECLARE bad text;
        BEGIN
            SELECT string_agg(format('hold %s: hold_uom=%s balance_uom=%s', h.id, h.uom, b.uom), '; ')
              INTO bad
              FROM stock_hold h
              JOIN stock_balance b
                ON b.location_id = h.location_id
               AND b.identity_id = h.identity_id
             WHERE h.state = 'open'
               AND h.location_id IS NOT NULL
               AND h.identity_id IS NOT NULL
               AND h.uom <> b.uom;
            IF bad IS NOT NULL THEN
                RAISE EXCEPTION 'hold backfill aborted (UOM mismatch, I4): %', bad;
            END IF;
        END $$;
        """
    )

    # (3) Pinned holds with no balance row can never be reconciled.
    op.execute(
        """
        DO $$
        DECLARE bad text;
        BEGIN
            SELECT string_agg(format('hold %s (loc %s, identity %s)', h.id, h.location_id, h.identity_id), '; ')
              INTO bad
              FROM stock_hold h
              LEFT JOIN stock_balance b
                ON b.location_id = h.location_id
               AND b.identity_id = h.identity_id
             WHERE h.state = 'open'
               AND h.location_id IS NOT NULL
               AND h.identity_id IS NOT NULL
               AND b.id IS NULL;
            IF bad IS NOT NULL THEN
                RAISE EXCEPTION
                    'hold backfill aborted: pinned hold(s) without a balance row: %', bad;
            END IF;
        END $$;
        """
    )

    # (2) Per balance key: the sum of the open pinned holds must equal `held`.
    #     A mismatch means the cached column and the hold rows already disagree;
    #     the migration stops and reports the difference rather than repairing it.
    op.execute(
        """
        DO $$
        DECLARE diff text;
        BEGIN
            SELECT string_agg(
                       format('key (location=%s, identity=%s): holds=%s cached_held=%s',
                              loc, ident, hold_sum, held),
                       '; ')
              INTO diff
              FROM (
                SELECT h.location_id AS loc,
                       h.identity_id AS ident,
                       sum(h.qty)    AS hold_sum,
                       max(b.held)   AS held
                  FROM stock_hold h
                  JOIN stock_balance b
                    ON b.location_id = h.location_id
                   AND b.identity_id = h.identity_id
                 WHERE h.state = 'open'
                   AND h.location_id IS NOT NULL
                   AND h.identity_id IS NOT NULL
                 GROUP BY h.location_id, h.identity_id
                HAVING sum(h.qty) <> max(b.held)
              ) d;
            IF diff IS NOT NULL THEN
                RAISE EXCEPTION
                    'hold backfill aborted (I2): pinned holds disagree with stock_balance.held: %',
                    diff;
            END IF;
        END $$;
        """
    )

    # Only now write the allocations — with the full qty, no truncation.
    op.execute(
        """
        INSERT INTO stock_hold_allocation (hold_id, location_id, identity_id, qty, uom)
        SELECT h.id, h.location_id, h.identity_id, h.qty, h.uom
          FROM stock_hold h
          JOIN stock_balance b
            ON b.location_id = h.location_id
           AND b.identity_id = h.identity_id
         WHERE h.state = 'open'
           AND h.location_id IS NOT NULL
           AND h.identity_id IS NOT NULL
           AND h.qty > 0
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

    # Post-condition I1: allocated_qty must equal the allocation rows.
    op.execute(
        """
        DO $$
        DECLARE diff text;
        BEGIN
            SELECT string_agg(
                       format('hold %s: allocated_qty=%s allocations=%s',
                              h.id, h.allocated_qty, COALESCE(a.s, 0)), '; ')
              INTO diff
              FROM stock_hold h
              LEFT JOIN (SELECT hold_id, sum(qty) AS s
                           FROM stock_hold_allocation GROUP BY hold_id) a
                ON a.hold_id = h.id
             WHERE h.allocated_qty <> COALESCE(a.s, 0);
            IF diff IS NOT NULL THEN
                RAISE EXCEPTION 'hold backfill inconsistent (I1): %', diff;
            END IF;
        END $$;
        """
    )

    # Post-condition I2: per balance key, allocations must equal the cached held.
    op.execute(
        """
        DO $$
        DECLARE diff text;
        BEGIN
            SELECT string_agg(
                       format('key (location=%s, identity=%s): allocations=%s held=%s',
                              loc, ident, alloc_sum, held), '; ')
              INTO diff
              FROM (
                SELECT a.location_id AS loc,
                       a.identity_id AS ident,
                       sum(a.qty)    AS alloc_sum,
                       max(b.held)   AS held
                  FROM stock_hold_allocation a
                  JOIN stock_balance b
                    ON b.location_id = a.location_id
                   AND b.identity_id = a.identity_id
                 GROUP BY a.location_id, a.identity_id
                HAVING sum(a.qty) <> max(b.held)
              ) d;
            IF diff IS NOT NULL THEN
                RAISE EXCEPTION 'hold backfill inconsistent (I2): %', diff;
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
