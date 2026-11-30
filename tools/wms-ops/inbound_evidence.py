#!/usr/bin/env python3
"""Five-part business evidence for one receipt: document / task / balance /
ledger / audit (P0004.2-A review deliverable).

    inbound_evidence.py <receipt_id>

Prints a JSON object with the five tuples the review asks for:

  document  the receipt, its lines, arrivals, acceptances, variances
  task      pending putaway demand produced by receiving (package B consumes it)
  balance   stock balances the receipt touched, per location × identity
  ledger    the rows this receipt produced, with movement types
  audit     the audit trail for this receipt's lines

Read-only. Exit code 0 when the quantities agree, 1 when they do not.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.domain.inbound import (  # noqa: E402
    PutawayDemand,
    ReceiptHuAllocation,
    ReceiptLine,
    ReceiptVariance,
)
from factoryflow.domain.models import StockBalance, StockLedger  # noqa: E402
from factoryflow.domain.task import TaskLine, WarehouseTask  # noqa: E402
from factoryflow.services import inbound_service, task_service  # noqa: E402


def collect(session: Session, receipt_id: int) -> dict:
    """Build the five-part evidence bundle. Raises if the receipt is unknown."""
    document = inbound_service.receipt_view(session, receipt_id)
    lines = session.scalars(
        select(ReceiptLine).where(ReceiptLine.receipt_id == receipt_id)
    ).all()
    line_ids = [ln.id for ln in lines]

    demand = session.scalars(
        select(PutawayDemand).where(PutawayDemand.receipt_id == receipt_id)
    ).all()
    variance_rows = session.scalars(
        select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt_id)
    ).all()
    allocations = (
        session.scalars(
            select(ReceiptHuAllocation).where(
                ReceiptHuAllocation.receipt_line_id.in_(line_ids)
            )
        ).all()
        if line_ids
        else []
    )

    identity_ids = sorted({a.identity_id for a in allocations})
    balances = (
        session.scalars(
            select(StockBalance).where(StockBalance.identity_id.in_(identity_ids))
        ).all()
        if identity_ids
        else []
    )
    ledger = (
        session.scalars(
            select(StockLedger)
            .where(StockLedger.identity_id.in_(identity_ids))
            .order_by(StockLedger.id)
        ).all()
        if identity_ids
        else []
    )
    # Audit rows are keyed by entity id, and variance decisions are recorded
    # against the variance — including them is what makes the audit view usable
    # as evidence for an over-receipt, not just for the plain receipt.
    # `entity_id` is a string column shared by every entity type, so numeric ids
    # collide across tables: the type must be part of the filter or the bundle
    # would mix in another document's history.
    audit = session.execute(
        text(
            "SELECT action, entity_type, entity_id, reason_code, occurred_at "
            "FROM audit_event "
            "WHERE (entity_type = 'receipt_line' AND entity_id = ANY(:lines)) "
            "   OR (entity_type = 'receipt_variance' AND entity_id = ANY(:vars)) "
            "   OR (entity_type = 'receipt' AND entity_id = ANY(:receipts)) "
            "ORDER BY id"
        ),
        {
            "lines": [str(i) for i in line_ids],
            "vars": [str(v.id) for v in variance_rows],
            "receipts": [str(receipt_id)],
        },
    ).all()

    accepted = sum((ln.accepted_qty for ln in lines), Decimal(0))
    ledger_net = sum((row.qty_change for row in ledger), Decimal(0))
    allocation_total = sum((a.qty for a in allocations), Decimal(0))
    putaway_total = sum((d.qty for d in demand), Decimal(0))

    # Task view: the receiving demand may have become putaway work, and the work
    # is what connects "the pallet is on the rack" to "the ledger moved".
    tasks = session.scalars(
        select(WarehouseTask).where(
            WarehouseTask.source_type == "receipt",
            WarehouseTask.source_id == str(receipt_id),
        )
    ).all()
    task_docs = [task_service.task_view(session, task.id) for task in tasks]

    return {
        "receipt_id": receipt_id,
        "tasks": task_docs,
        "document": document,
        "task": [
            {
                "id": d.id,
                "hu_id": d.hu_id,
                "qty": str(d.qty),
                "state": d.state,
                "identity_id": d.identity_id,
            }
            for d in demand
        ],
        "balance": [
            {
                "location_id": b.location_id,
                "identity_id": b.identity_id,
                "on_hand": str(b.on_hand),
                "held": str(b.held),
                "reserved": str(b.reserved),
            }
            for b in balances
        ],
        "ledger": [
            {
                "id": row.id,
                "movement_type": row.movement_type,
                "qty_change": str(row.qty_change),
                "identity_id": row.identity_id,
                "hu_id": row.hu_id,
                "batch": row.batch,
            }
            for row in ledger
        ],
        "audit": [
            {
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "reason_code": reason_code,
                "occurred_at": str(occurred_at),
            }
            for action, entity_type, entity_id, reason_code, occurred_at in audit
        ],
        "variances": [
            {
                "id": v.id,
                "kind": v.kind,
                "qty": str(v.qty),
                "state": v.state,
                "hu_id": v.hu_id,
                "identity_id": v.identity_id,
                "lot_code": v.lot_code,
                "quality_status": v.quality_status,
            }
            for v in variance_rows
        ],
        "agrees": {
            "accepted": str(accepted),
            "ledger_net": str(ledger_net),
            "allocation_total": str(allocation_total),
            "putaway_total": str(putaway_total),
            "tasks_posted": sum(1 for t in task_docs if t["state"] == "posted"),
            "accepted_equals_ledger_net": accepted == ledger_net,
            "allocations_equal_accepted": allocation_total == accepted,
        },
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit("usage: inbound_evidence.py <receipt_id>")
    receipt_id = int(argv[1])
    with Session(get_engine()) as session:
        report = collect(session, receipt_id)
    print(json.dumps(report, indent=2, default=str))
    ok = report["agrees"]["accepted_equals_ledger_net"] and report["agrees"][
        "allocations_equal_accepted"
    ]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
