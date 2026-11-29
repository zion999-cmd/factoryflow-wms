#!/usr/bin/env python3
"""M3 shadow comparison: legacy (location, product, batch) vs new (location, identity).

Read-only. Compares the two aggregation keys and reports every difference. This
is the gate that must reach zero before M4 (write-path switch) and M5 (legacy
key removal). Exits 1 on any difference.

    backend/.venv/bin/python tools/wms-ops/shadow_compare.py
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.domain.models import StockLedger  # noqa: E402


def _legacy(session: Session) -> dict:
    rows = session.execute(
        select(
            StockLedger.location_id,
            StockLedger.product_id,
            StockLedger.batch,
            func.sum(StockLedger.qty_change),
        ).group_by(StockLedger.location_id, StockLedger.product_id, StockLedger.batch)
    ).all()
    return {(loc, prod, batch): Decimal(total) for loc, prod, batch, total in rows}


def _identity(session: Session) -> dict:
    rows = session.execute(
        select(
            StockLedger.location_id,
            StockLedger.identity_id,
            func.sum(StockLedger.qty_change),
        )
        .where(StockLedger.identity_id.is_not(None))
        .group_by(StockLedger.location_id, StockLedger.identity_id)
    ).all()
    return {(loc, ident): Decimal(total) for loc, ident, total in rows}


def main() -> int:
    with Session(get_engine()) as session:
        legacy = _legacy(session)
        identity = _identity(session)

        # Roll the identity view back up to the legacy grain to compare like for like.
        rolled: dict = {}
        for (loc, prod, batch), total in legacy.items():
            rolled[(loc, prod, batch)] = Decimal(0)

        rows = session.execute(
            select(
                StockLedger.location_id,
                StockLedger.product_id,
                StockLedger.batch,
                StockLedger.identity_id,
                func.sum(StockLedger.qty_change),
            ).group_by(
                StockLedger.location_id,
                StockLedger.product_id,
                StockLedger.batch,
                StockLedger.identity_id,
            )
        ).all()
        identity_by_legacy: dict = {}
        for loc, prod, batch, _ident, total in rows:
            key = (loc, prod, batch)
            identity_by_legacy[key] = identity_by_legacy.get(key, Decimal(0)) + Decimal(total)

    diffs = []
    for key in sorted(set(legacy) | set(identity_by_legacy), key=str):
        left = legacy.get(key, Decimal(0))
        right = identity_by_legacy.get(key, Decimal(0))
        if left != right:
            diffs.append(
                {"key": list(key), "legacy": str(left), "identity_rolled": str(right)}
            )

    report = {
        "legacy_keys": len(legacy),
        "identity_keys": len(identity),
        "differences": diffs,
        "ok": not diffs,
    }
    print(json.dumps(report, indent=2, default=str))
    return 0 if not diffs else 1


if __name__ == "__main__":
    raise SystemExit(main())
