#!/usr/bin/env python3
"""Three-way reconciliation: ledger↔balance, reservation↔balance, HU↔content.

Read-only. Prints a JSON report and exits 1 when anything disagrees.
    backend/.venv/bin/python tools/wms-ops/reconcile.py [warehouse_id]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.services import inventory_service  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


def main(argv: list[str]) -> int:
    warehouse_id = int(argv[1]) if len(argv) > 1 else None
    with Session(get_engine()) as session:
        report = inventory_service.reconcile(session, warehouse_id=warehouse_id)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
