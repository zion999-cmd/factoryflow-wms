#!/usr/bin/env python3
"""Reconciliation gates for operators (read-only, exit code is the verdict).

    reconcile.py [warehouse_id]                     three-way stock reconciliation
    reconcile.py --check frozen-reverse [warehouse] frozen-balance reverse check
    reconcile.py --check inbound [warehouse]        receiving invariants (I-A1..I-A5)
    reconcile.py --check all [warehouse]            every gate above

Exit codes: 0 = every requested gate passed, 1 = at least one disagreement,
2 = usage error. Nothing is ever repaired by this tool: it reports, an operator
decides (P0004.2-A §2.3/D-4: the reverse check is production-migration evidence).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.services import inbound_service, inventory_service  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

CHECKS = ("stock", "frozen-reverse", "inbound", "all")


def _parse(argv: list[str]) -> tuple[str, int | None]:
    check = "stock"
    warehouse_id: int | None = None
    args = list(argv[1:])
    if args and args[0] == "--check":
        if len(args) < 2:
            raise SystemExit("usage: reconcile.py --check {stock,frozen-reverse,inbound,all} [warehouse_id]")
        check = args[1]
        args = args[2:]
        if check not in CHECKS:
            raise SystemExit(f"unknown check {check!r}; choose from {CHECKS}")
    if args:
        warehouse_id = int(args[0])
    return check, warehouse_id


def main(argv: list[str]) -> int:
    check, warehouse_id = _parse(argv)
    with Session(get_engine()) as session:
        if check == "stock":
            report = inventory_service.reconcile(session, warehouse_id=warehouse_id)
            print(json.dumps(report, indent=2, default=str))
            return 0 if report["ok"] else 1

        reports: dict[str, dict] = {}
        if check in ("frozen-reverse", "all"):
            reports["frozen-reverse"] = inventory_service.check_frozen_balance_reverse(
                session, warehouse_id=warehouse_id
            )
        if check in ("inbound", "all"):
            problems = inbound_service.inbound_invariant_violations(session)
            reports["inbound"] = {
                "check": "inbound",
                "violations": problems,
                "count": len(problems),
                "ok": not problems,
            }
        if check == "all":
            stock = inventory_service.reconcile(session, warehouse_id=warehouse_id)
            reports["stock"] = stock

    print(json.dumps(reports, indent=2, default=str))
    return 0 if all(report.get("ok") for report in reports.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
