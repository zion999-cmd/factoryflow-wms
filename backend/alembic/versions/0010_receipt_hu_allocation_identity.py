"""P0004.2-B §1: the receipt↔HU allocation key must include the identity.

**The bug.** `receipt_hu_allocation` was unique on `(receipt_line_id, hu_id)`.
One pallet carrying LOT-A 30 and LOT-B 20 produced a single row: the second
confirmation was *merged* into the first, so the allocation claimed 50 units of
one identity while the ledger held 30 + 20 of two. Stock identity (D0007) is
per lot/quality/HU, so this silently rewrote what the pallet contained.

**The fix.** Uniqueness moves to `(receipt_line_id, hu_id, identity_id)`. Widening
a unique key cannot invalidate existing rows, so no data is rewritten.

**Compatibility check (no silent correction).** Merged historical rows cannot be
un-merged — the information was destroyed at write time. What can be checked is
whether the rows that *do* exist are supported by the ledger: for every
allocation, the ledger must contain a posting with the same `hu_id` **and**
`identity_id`. If any allocation names an identity that never posted to that HU,
the migration aborts with a report instead of quietly rewriting stock identity.

Dev/test databases migrated so far only ever produced identity-consistent rows,
so the check is expected to pass; if a real deployment fails it, an operator must
reconcile the allocation table against the ledger and re-run.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    # --- compatibility check: allocations must be supported by the ledger ---
    unsupported = bind.execute(
        sa.text(
            """
            SELECT a.id, a.receipt_line_id, a.hu_id, a.identity_id, a.qty,
                   (
                       SELECT count(*) FROM stock_ledger l
                       WHERE l.hu_id = a.hu_id AND l.identity_id = a.identity_id
                   ) AS ledger_rows
            FROM receipt_hu_allocation a
            WHERE a.hu_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM stock_ledger l
                  WHERE l.hu_id = a.hu_id AND l.identity_id = a.identity_id
              )
            ORDER BY a.id
            """
        )
    ).all()
    if unsupported:
        detail = "\n".join(
            f"  allocation {row[0]}: line={row[1]} hu={row[2]} identity={row[3]} "
            f"qty={row[4]} (no ledger row for this HU+identity)"
            for row in unsupported[:20]
        )
        raise RuntimeError(
            "0009 -> 0010 blocked: receipt_hu_allocation rows name a HU/identity "
            "combination that never posted to stock, so the allocation and the "
            "ledger disagree. Reconcile before migrating; this migration never "
            f"rewrites historical stock identity.\n{detail}"
        )

    # --- widen the key -----------------------------------------------------
    op.drop_constraint("uq_receipt_hu_allocation", "receipt_hu_allocation", type_="unique")
    op.execute(
        "ALTER TABLE receipt_hu_allocation "
        "ADD CONSTRAINT uq_receipt_hu_allocation "
        "UNIQUE NULLS NOT DISTINCT (receipt_line_id, hu_id, identity_id)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    # Narrowing the key would merge rows, i.e. destroy the lot/quality split
    # this migration exists to protect.
    duplicates = bind.execute(
        sa.text(
            """
            SELECT count(*) FROM (
                SELECT receipt_line_id, hu_id FROM receipt_hu_allocation
                GROUP BY receipt_line_id, hu_id HAVING count(*) > 1
            ) AS g
            """
        )
    ).scalar_one()
    if duplicates:
        raise RuntimeError(
            "downgrade blocked: one HU carries several identities on the same "
            "receipt line; narrowing the key would merge them"
        )
    op.drop_constraint("uq_receipt_hu_allocation", "receipt_hu_allocation", type_="unique")
    op.create_unique_constraint(
        "uq_receipt_hu_allocation",
        "receipt_hu_allocation",
        ["receipt_line_id", "hu_id"],
        postgresql_nulls_not_distinct=True,
    )
