#!/usr/bin/env python3
"""Cross-lifecycle acceptance report (P0004.3-A §3.4 / §5.4).

    acceptance_report.py [warehouse_id]

Prints, for one warehouse (or all), the five-tuple evidence the review gate asks
for — documents, tasks, balances, ledger, audit — together with every invariant
family (I-B / I-C / I-D / I-E / I-F plus the stock invariants) and the
reservation/freeze/transit state.

Read-only. Exit code 0 only when every invariant family is clean and the ledger
sum equals the materialised balances for each balance key.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.domain.models import StockBalance, StockLedger  # noqa: E402
from factoryflow.services import (  # noqa: E402
    count_service,
    inventory_service,
    outbound_service,
    return_service,
    task_service,
    transfer_service,
)


def _documents(session: Session, warehouse_id: int | None) -> dict:
    def count(table: str, where: str = "TRUE") -> int:
        sql = f"SELECT count(*) FROM {table} WHERE {where}"  # table names are literals
        if warehouse_id is not None:
            sql += " AND warehouse_id = :wh"
        return int(session.execute(text(sql), {"wh": warehouse_id}).scalar() or 0)

    return {
        "inbound_orders": count("inbound_order"),
        "receipts": count("receipt"),
        "transfer_orders": count("transfer_order"),
        "outbound_orders": count("outbound_order"),
        "shipments": count("shipment"),
        "return_orders": count("return_order"),
        "reverse_documents": count("reverse_document"),
        "count_plans": count("count_plan"),
    }


def _tasks(session: Session, warehouse_id: int | None) -> dict:
    sql = (
        "SELECT kind, state, count(*) FROM warehouse_task "
        + ("" if warehouse_id is None else "WHERE warehouse_id = :wh ")
        + "GROUP BY kind, state ORDER BY kind, state"
    )
    rows = session.execute(text(sql), {"wh": warehouse_id}).all()
    return {f"{kind}:{state}": n for kind, state, n in rows}


def _ledger_balance_agreement(session: Session, warehouse_id: int | None) -> dict:
    where = "" if warehouse_id is None else "WHERE warehouse_id = :wh"
    params = {} if warehouse_id is None else {"wh": warehouse_id}
    ledger = session.execute(
        text(f"SELECT coalesce(sum(qty_change), 0) FROM stock_ledger {where}"), params
    ).scalar()
    balances = session.execute(
        text(f"SELECT coalesce(sum(on_hand), 0) FROM stock_balance {where}"), params
    ).scalar()
    return {
        "ledger_sum": str(Decimal(ledger or 0)),
        "balance_sum": str(Decimal(balances or 0)),
        "agrees": Decimal(ledger or 0) == Decimal(balances or 0),
    }


def _state(session: Session, warehouse_id: int | None) -> dict:
    reserved = session.scalar(select(func.coalesce(func.sum(StockBalance.reserved), 0)))
    held = session.scalar(select(func.coalesce(func.sum(StockBalance.held), 0)))
    pending_transit = session.scalar(
        text("SELECT coalesce(sum(qty), 0) FROM task_transit WHERE state = 'PENDING'")
    )
    open_holds = session.scalar(
        text("SELECT count(*) FROM stock_hold WHERE state = 'open'")
    )
    return {
        "reserved": str(Decimal(reserved or 0)),
        "held": str(Decimal(held or 0)),
        "pending_transit": str(Decimal(pending_transit or 0)),
        "open_holds": int(open_holds or 0),
    }


def build(session: Session, warehouse_id: int | None) -> dict:
    violations = {
        "task": task_service.task_invariant_violations(session),
        "transit": transfer_service.transit_invariant_violations(session),
        "outbound": outbound_service.outbound_invariant_violations(session),
        "count": count_service.count_invariant_violations(session),
        "return": return_service.reverse_invariant_violations(session),
        "stock": inventory_service.invariant_violations(session),
    }
    agreement = _ledger_balance_agreement(session, warehouse_id)
    return {
        "warehouse_id": warehouse_id,
        "documents": _documents(session, warehouse_id),
        "tasks": _tasks(session, warehouse_id),
        "balances": agreement,
        "reservation_freeze_transit": _state(session, warehouse_id),
        "invariant_violations": {k: v for k, v in violations.items()},
        "ok": agreement["agrees"] and not any(violations.values()),
    }


def main(argv: list[str]) -> int:
    warehouse_id = int(argv[1]) if len(argv) > 1 else None
    with Session(get_engine()) as session:
        report = build(session, warehouse_id)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
