#!/usr/bin/env python3
"""Idempotent identity backfill for legacy rows (M2 helper).

Safe to re-run: it only fills NULL `identity_id` columns, never rewrites an
existing value, and it reports what it did. The append-only trigger on
`stock_ledger` is suspended for the duration of the update, inside a single
transaction (same documented exception as migration 0005).

    backend/.venv/bin/python tools/wms-ops/backfill_identity.py [--apply]

Without `--apply` it runs in dry-run mode and prints the counts only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import text  # noqa: E402

from factoryflow.db import get_engine  # noqa: E402

STEPS = {
    "ensure_default_owner": (
        "INSERT INTO owner (code, name) VALUES ('DEFAULT','Default owner') "
        "ON CONFLICT (code) DO NOTHING"
    ),
    "create_missing_identities": """
        INSERT INTO inventory_identity
               (owner_id, product_id, uom, lot_id, serial_id, quality_status, hu_id)
        SELECT o.id, s.product_id, s.uom, NULL, NULL, 'AVAILABLE', NULL
          FROM (SELECT DISTINCT product_id, uom FROM stock_ledger
                 WHERE identity_id IS NULL) s
          CROSS JOIN (SELECT id FROM owner WHERE code='DEFAULT') o
        ON CONFLICT DO NOTHING
    """,
    "link_ledger": """
        UPDATE stock_ledger l SET identity_id = i.id, owner_id = i.owner_id
          FROM inventory_identity i
         WHERE l.identity_id IS NULL AND i.product_id = l.product_id AND i.uom = l.uom
    """,
    "link_balance": """
        UPDATE stock_balance b SET identity_id = i.id
          FROM inventory_identity i
         WHERE b.identity_id IS NULL AND i.product_id = b.product_id AND i.uom = b.uom
    """,
}


def counts(conn) -> dict:
    return {
        "ledger_without_identity": conn.execute(
            text("SELECT count(*) FROM stock_ledger WHERE identity_id IS NULL")
        ).scalar(),
        "balance_without_identity": conn.execute(
            text("SELECT count(*) FROM stock_balance WHERE identity_id IS NULL")
        ).scalar(),
        "identities": conn.execute(text("SELECT count(*) FROM inventory_identity")).scalar(),
    }


def main(argv: list[str]) -> int:
    apply = "--apply" in argv
    engine = get_engine()
    with engine.connect() as conn:
        before = counts(conn)

    if not apply:
        print(json.dumps({"mode": "dry_run", "before": before}, indent=2))
        print("\nrun with --apply to perform the backfill")
        return 0

    with engine.begin() as conn:
        conn.execute(text(STEPS["ensure_default_owner"]))
        conn.execute(text(STEPS["create_missing_identities"]))
        conn.execute(text("ALTER TABLE stock_ledger DISABLE TRIGGER stock_ledger_append_only"))
        try:
            conn.execute(text(STEPS["link_ledger"]))
        finally:
            conn.execute(text("ALTER TABLE stock_ledger ENABLE TRIGGER stock_ledger_append_only"))
        conn.execute(text(STEPS["link_balance"]))

    with engine.connect() as conn:
        after = counts(conn)

    print(json.dumps({"mode": "apply", "before": before, "after": after}, indent=2))
    ok = after["ledger_without_identity"] == 0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
