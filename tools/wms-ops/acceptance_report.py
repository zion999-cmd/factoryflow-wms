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


def _scope_clause(warehouse_id: int | None, column: str = "warehouse_id") -> tuple[str, dict]:
    """One place that decides what "this warehouse" means for a query."""
    if warehouse_id is None:
        return "", {}
    return f" AND {column} = :wh", {"wh": warehouse_id}


def _ledger_balance_agreement(session: Session, warehouse_id: int | None) -> dict:
    """Per-balance-key reconciliation, not just a global total (B0-1).

    A global sum hides exactly the failures that matter: one location +10 and
    another -10 cancel out, two identities can swap quantities, and a balance row
    can exist with no ledger behind it. The comparison is therefore per
    (location_id, identity_id), and the report names the offending keys.
    """
    scope, params = _scope_clause(warehouse_id)
    ledger_rows = session.execute(
        text(
            "SELECT location_id, identity_id, coalesce(sum(qty_change), 0) AS qty"
            " FROM stock_ledger WHERE TRUE" + scope +
            " GROUP BY location_id, identity_id"
        ),
        params,
    ).all()
    balance_rows = session.execute(
        text(
            "SELECT location_id, identity_id, on_hand FROM stock_balance WHERE TRUE" + scope
        ),
        params,
    ).all()

    ledger_by_key = {
        (loc, ident): Decimal(qty or 0) for loc, ident, qty in ledger_rows
    }
    balance_by_key = {
        (loc, ident): Decimal(qty or 0) for loc, ident, qty in balance_rows
    }

    drift: list[dict] = []
    for key in sorted(set(ledger_by_key) | set(balance_by_key)):
        ledger_qty = ledger_by_key.get(key, Decimal(0))
        balance_qty = balance_by_key.get(key, Decimal(0))
        if key not in balance_by_key:
            # Ledger without a balance row: the stock moved but nothing is held.
            drift.append({
                "location_id": key[0], "identity_id": key[1],
                "ledger_qty": str(ledger_qty), "balance_qty": None,
                "kind": "ledger_without_balance",
            })
        elif key not in ledger_by_key and balance_qty != 0:
            # Balance without any ledger: the stock exists with no provenance.
            drift.append({
                "location_id": key[0], "identity_id": key[1],
                "ledger_qty": None, "balance_qty": str(balance_qty),
                "kind": "balance_without_ledger",
            })
        elif ledger_qty != balance_qty:
            drift.append({
                "location_id": key[0], "identity_id": key[1],
                "ledger_qty": str(ledger_qty), "balance_qty": str(balance_qty),
                "kind": "per_key_drift",
            })

    ledger_total = sum(ledger_by_key.values(), Decimal(0))
    balance_total = sum(balance_by_key.values(), Decimal(0))
    return {
        "ledger_sum": str(ledger_total),
        "balance_sum": str(balance_total),
        # Kept for continuity, but deliberately NOT what decides `ok`.
        "totals_agree": ledger_total == balance_total,
        "keys_compared": len(set(ledger_by_key) | set(balance_by_key)),
        "drift": drift[:50],
        "drift_count": len(drift),
        "agrees": not drift,
    }


def _state(session: Session, warehouse_id: int | None) -> dict:
    """Reservation / freeze / transit state, in the same scope as the rest.

    `stock_balance` carries `warehouse_id`, so it can be filtered directly. Holds
    and transits are located through their location (they have no warehouse column
    of their own) — filtering them by "has a warehouse_id field" would silently
    ignore them (B0-2). Cross-warehouse stock in the in_transit bucket is counted
    where the bucket is, which is the warehouse that still owns it.
    """
    balance_scope, params = _scope_clause(warehouse_id)
    reserved, held = session.execute(
        text(
            "SELECT coalesce(sum(reserved), 0), coalesce(sum(held), 0) "
            "FROM stock_balance WHERE TRUE" + balance_scope
        ),
        params,
    ).one()

    location_scope = (
        ""
        if warehouse_id is None
        else " AND l.warehouse_id = :wh"
    )
    pending_transit = session.execute(
        text(
            "SELECT coalesce(sum(t.qty), 0) FROM task_transit t "
            "JOIN location l ON l.id = t.from_location_id "
            "WHERE t.state = 'PENDING'" + location_scope
        ),
        params,
    ).scalar()
    open_holds = session.execute(
        text(
            "SELECT count(*) FROM stock_hold h "
            "JOIN location l ON l.id = h.location_id "
            "WHERE h.state = 'open'" + location_scope
        ),
        params,
    ).scalar()
    return {
        "warehouse_scope": warehouse_id if warehouse_id is not None else "all",
        "reserved": str(Decimal(reserved or 0)),
        "held": str(Decimal(held or 0)),
        "pending_transit": str(Decimal(pending_transit or 0)),
        "open_holds": int(open_holds or 0),
    }


def build(session: Session, warehouse_id: int | None) -> dict:
    # These checkers scan the whole database; the report must say so rather than
    # implying a single-warehouse result (B0-2).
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
        "invariant_scope": "global",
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
