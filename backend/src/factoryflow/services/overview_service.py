"""Operations overview: one read-only answer, computed from the business tables.

The web console needs counts ("how many receipts are waiting, how much is on the road,
which tasks are stuck"). There is no list API for most of these domains yet, and the browser
must never compute them itself: that would create a second source of truth that silently
disagrees with the core.

This module answers with `SELECT`s over the rows the core already writes, filtered to the
caller's warehouse and owner scope. It returns **counts plus a bounded sample of the actual
rows**, so a tile can be opened and inspected without inventing detail pages. Nothing here
writes, and nothing here caches: a refresh re-reads the facts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.inbound import Receipt, ReceiptLine
from factoryflow.domain.masterdata import PositionMismatch
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
)
from factoryflow.domain.reservation import StockHold
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit

SAMPLE = 20

#: Task states that are still work in progress (as opposed to history).
OPEN_TASK_STATES = ("created", "assigned", "in_progress", "confirmed",
                    "partially_posted", "paused", "exception")

#: Receipt states where goods are expected or being received.
OPEN_RECEIPT_STATES = ("expected", "arrived", "receiving", "variance_pending")

#: Outbound states where an order is still being worked on.
OPEN_OUTBOUND_STATES = ("draft", "open", "allocated", "partially_allocated",
                        "reserved", "picking", "picked", "staged")


def _scope_filter(stmt, model, scope):
    """Apply warehouse/owner predicates in SQL, not in Python.

    Filtering after the query would mean reading another warehouse's rows first; the
    principal's scope must be a predicate from the start.
    """
    if scope.is_global:
        return stmt
    warehouse_col = getattr(model, "warehouse_id", None)
    owner_col = getattr(model, "owner_id", None)
    if warehouse_col is not None:
        stmt = stmt.where(warehouse_col.in_(scope.warehouse_ids or {-1}))
    if owner_col is not None:
        stmt = stmt.where(owner_col.in_(scope.owner_ids or {-1}))
    return stmt


def overview(session: Session, *, scope, warehouse_id: int | None = None,
             owner_id: int | None = None, limit: int = SAMPLE) -> dict[str, Any]:
    """Counts and samples for the console's front page.

    `warehouse_id` / `owner_id` are an extra *filter* on top of the caller's scope, never a
    widening of it: an id outside the scope simply selects nothing.
    """
    sample = max(1, min(int(limit), SAMPLE))

    # ---- stock -------------------------------------------------------------
    stock_stmt = (select(StockBalance, Location, InventoryIdentity, Product)
                  .join(Location, Location.id == StockBalance.location_id)
                  .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
                  .join(Product, Product.id == StockBalance.product_id)
                  .where(StockBalance.on_hand > 0))
    stock_stmt = _scope_filter(stock_stmt, StockBalance, scope)
    if warehouse_id is not None:
        stock_stmt = stock_stmt.where(StockBalance.warehouse_id == warehouse_id)
    if owner_id is not None:
        stock_stmt = stock_stmt.where(StockLedgerOwner(owner_id))
    rows = session.execute(stock_stmt).all()

    # ---- tasks -------------------------------------------------------------
    task_stmt = _scope_filter(select(WarehouseTask).where(
        WarehouseTask.state.in_(OPEN_TASK_STATES)), WarehouseTask, scope)
    if warehouse_id is not None:
        task_stmt = task_stmt.where(WarehouseTask.warehouse_id == warehouse_id)
    tasks = session.scalars(task_stmt.order_by(WarehouseTask.id.desc())).all()

    by_kind: dict[str, int] = {}
    for task in tasks:
        by_kind[task.kind] = by_kind.get(task.kind, 0) + 1

    # ---- receipts ----------------------------------------------------------
    receipt_stmt = _scope_filter(select(Receipt).where(
        Receipt.state.in_(OPEN_RECEIPT_STATES)), Receipt, scope)
    receipts = session.scalars(receipt_stmt.order_by(Receipt.id.desc())).all()

    # ---- outbound ----------------------------------------------------------
    outbound_stmt = _scope_filter(select(OutboundOrder).where(
        OutboundOrder.state.in_(OPEN_OUTBOUND_STATES)), OutboundOrder, scope)
    outbound = session.scalars(outbound_stmt.order_by(OutboundOrder.id.desc())).all()

    # ---- in transit / discrepancies --------------------------------------
    transit_stmt = (select(TaskTransit, TaskLine, WarehouseTask)
                    .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
                    .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
                    .where(TaskTransit.state.in_(("PENDING", "LOST")))
                    .where(TaskLine.identity_id.in_(
                        select(InventoryIdentity.id).where(
                            *([] if scope.is_global
                              else [InventoryIdentity.owner_id.in_(scope.owner_ids or {-1})]))
                    )))
    if warehouse_id is not None or not scope.is_global:
        allowed_warehouses = ([warehouse_id] if warehouse_id is not None
                              else sorted(scope.warehouse_ids))
        transit_stmt = transit_stmt.where(WarehouseTask.warehouse_id.in_(allowed_warehouses))
    transits = session.execute(transit_stmt.order_by(TaskTransit.id.desc())).all()

    mismatch_stmt = _scope_filter(select(PositionMismatch).where(
        PositionMismatch.state.in_(("open", "verified"))), PositionMismatch, scope)
    mismatches = session.scalars(mismatch_stmt.order_by(PositionMismatch.id.desc())).all()

    # ---- approvals needing a decision (platform table, scoped the same way)
    from factoryflow.approvals import ApprovalRequest as ApprovalRow

    approval_stmt = select(ApprovalRow).where(ApprovalRow.status == "requested")
    if not scope.is_global:
        approval_stmt = approval_stmt.where(
            ApprovalRow.warehouse_id.in_(scope.warehouse_ids or {-1}),
            ApprovalRow.owner_id.in_(scope.owner_ids or {-1}),
        )
    pending_approvals = session.scalars(
        approval_stmt.order_by(ApprovalRow.id.desc())).all()

    # ---- holds (frozen / protected stock) --------------------------------
    hold_stmt = select(func.coalesce(func.sum(StockHold.allocated_qty), 0)).where(
        StockHold.state != "released")
    if not scope.is_global:
        hold_stmt = hold_stmt.where(StockHold.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id.in_(scope.owner_ids or {-1})))
        )
    held_total = session.scalar(hold_stmt) or 0

    # ---- assemble ---------------------------------------------------------
    stock_rows = [
        {"identity_id": identity.id, "product_id": product.id, "sku": product.sku,
         "product_name": product.name, "location_id": location.id,
         "location_code": location.code, "warehouse_id": location.warehouse_id,
         "owner_id": identity.owner_id, "uom": balance.uom,
         "on_hand": str(balance.on_hand), "reserved": str(balance.reserved),
         "held": str(balance.held),
         "quality_status": identity.quality_status}
        for balance, location, identity, product in rows
    ]
    by_uom: dict[str, Any] = {}
    for row in stock_rows:
        by_uom[row["uom"]] = by_uom.get(row["uom"], 0) + 1   # identity count per unit

    return {
        "warehouse_id": warehouse_id,
        "owner_id": owner_id,
        "stock": {
            "identities": len(stock_rows),
            "locations": len({row["location_id"] for row in stock_rows}),
            "units": sorted(by_uom),
            "sample": stock_rows[:sample],
        },
        "receipts": {
            "open": len(receipts),
            "sample": [{"receipt_id": row.id, "receipt_no": row.receipt_no,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "owner_id": row.owner_id} for row in receipts[:sample]],
        },
        "tasks": {
            "open": len(tasks),
            "by_kind": by_kind,
            "putaway": by_kind.get("putaway", 0),
            "pick": by_kind.get("pick", 0),
            "transfer": by_kind.get("transfer", 0),
            "exception": sum(1 for row in tasks if row.state in ("exception", "paused")),
            "sample": [{"task_id": row.id, "task_no": row.task_no, "kind": row.kind,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "assigned_to": row.assigned_to} for row in tasks[:sample]],
        },
        "outbound": {
            "open": len(outbound),
            "sample": [{"order_id": row.id, "order_no": row.order_no, "state": row.state,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in outbound[:sample]],
        },
        "in_transit": {
            "open": len(transits),
            "sample": [{"transit_id": transit.id, "task_id": task.id,
                        "task_no": task.task_no, "qty": str(transit.qty),
                        "state": transit.state,
                        "from_location_id": transit.from_location_id,
                        "to_location_id": transit.to_location_id,
                        "started_at": None if transit.started_at is None
                        else transit.started_at.isoformat()}
                       for transit, line, task in transits[:sample]],
        },
        "exceptions": {
            "position_mismatches": len(mismatches),
            "stalled_tasks": sum(1 for row in tasks
                                 if row.state in ("exception", "paused")),
            "sample": [{"id": row.id, "kind": row.kind, "state": row.state,
                        "hu_id": row.hu_id, "identity_id": row.identity_id,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in mismatches[:sample]],
        },
        "approvals": {
            "pending": len(pending_approvals),
            "sample": [{"approval_id": row.approval_id,
                        "capability_id": row.capability_id,
                        "requested_by": row.requested_by,
                        "requested_at": None if row.requested_at is None
                        else row.requested_at.isoformat()}
                       for row in pending_approvals[:sample]],
        },
        "protected": {"held_total": str(held_total)},
    }


def StockLedgerOwner(owner_id: int):  # noqa: N802 - keeps the query readable above
    """Predicate helper: this balance row's identity belongs to `owner_id`."""
    return InventoryIdentity.owner_id == owner_id
