"""Operations overview: real aggregates, computed in the database, inside the caller's scope.

The console needs counts ("how many receipts are waiting, how much is on the road, which tasks are
stuck"). Two rules decide whether those numbers can be trusted:

1. **Scope is a predicate, not a post-filter.** Every query is restricted by the caller's
   warehouse *and* owner authority, plus the warehouse/owner the user actually selected. A task is
   attributed through the stock its lines move (`TaskLine → InventoryIdentity → owner`), not through
   `WarehouseTask.warehouse_id` alone: a task can carry lines for several owners, and counting it
   for somebody who may only see one of them leaks the rest.
2. **Aggregates come from `SELECT`, samples come after filtering.** Loading every balance into Python
   to sum it would be both slow and a second source of truth; the sample rows are taken from the
   already-filtered query with a LIMIT, so "top 20" can never show something the caller may not see.

Nothing here writes, and nothing here caches: a refresh re-reads the facts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from factoryflow.domain.inbound import Receipt
from factoryflow.domain.masterdata import PositionMismatch
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
)
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.reservation import StockHold
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit
from factoryflow.errors import ValidationError

SAMPLE = 20

#: Task states that are still work in progress (as opposed to history).
OPEN_TASK_STATES = ("created", "assigned", "in_progress", "confirmed",
                    "partially_posted", "paused", "exception")

#: Receipt states where goods are expected or being received.
OPEN_RECEIPT_STATES = ("expected", "arrived", "receiving", "variance_pending")

#: Outbound states where an order is still being worked on.
OPEN_OUTBOUND_STATES = ("draft", "open", "allocated", "partially_allocated",
                        "reserved", "picking", "picked", "staged")


def _allowed(scope, requested: int | None, authorised) -> list[int]:
    """The concrete ids a query may use: the request may narrow, never widen.

    A global principal holds no explicit id list, so `requested` alone decides; a scoped
    principal must intersect with what it actually holds.
    """
    if scope.is_global:
        return [requested] if requested is not None else sorted(authorised)
    if requested is not None:
        if requested not in authorised:
            # Refuse, do not silently return an empty page: an empty page looks like a real
            # answer ("nothing here"), which would let a caller probe ids it may not see.
            raise ValidationError("所选仓库/货主不在你的授权范围内")
        return [requested]
    return sorted(authorised)


def _approval_visibility(session, *, principal: str, permissions: set[str], scope,
                         warehouses: list[int], owners: list[int]):
    """The SQL mirror of the approval API's `_may_view_approval`.

    Reusing the *rule* (not a second rule) is what keeps the dashboard and the approval centre
    from disagreeing: requester/decider/executor/delegator, or a platform admin with data
    authority, inside warehouse and owner scope.
    """
    from factoryflow.approvals import ApprovalRequest as ApprovalRow

    sees_all = "admin.identity" in permissions
    participant = or_(
        ApprovalRow.requested_by == principal,
        ApprovalRow.decided_by == principal,
        ApprovalRow.approved_for == principal,
        ApprovalRow.requester_delegator == principal,
    )
    predicates = [participant] if not sees_all else [or_(participant, ApprovalRow.id.is_not(None))]
    if not scope.is_global:
        predicates.append(ApprovalRow.warehouse_id.in_(warehouses or [-1]))
        predicates.append(ApprovalRow.owner_id.in_(owners or [-1]))
    elif warehouses:
        predicates.append(ApprovalRow.warehouse_id.in_(warehouses))
    if owners:
        predicates.append(ApprovalRow.owner_id.in_(owners))
    return ApprovalRow, and_(*predicates)


def overview(session: Session, *, scope, warehouse_id: int | None = None,
             owner_id: int | None = None, limit: int = SAMPLE,
             principal: str = "", permissions: set[str] | None = None) -> dict[str, Any]:
    """Counts and samples for the console's front page."""
    sample = max(1, min(int(limit), SAMPLE))
    permissions = set(permissions or ())
    warehouses = _allowed(scope, warehouse_id, scope.warehouse_ids)
    owners = _allowed(scope, owner_id, scope.owner_ids)
    # ---------------------------------------------------------------- stock
    stock_filters = [StockBalance.on_hand > 0]
    if warehouses:
        stock_filters.append(StockBalance.warehouse_id.in_(warehouses))
    if owners:
        stock_filters.append(InventoryIdentity.owner_id.in_(owners))
    stock_join = (select(StockBalance, Location, InventoryIdentity, Product)
                  .join(Location, Location.id == StockBalance.location_id)
                  .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
                  .join(Product, Product.id == StockBalance.product_id)
                  .where(*stock_filters))

    identities = session.scalar(
        select(func.count(func.distinct(StockBalance.identity_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)) or 0
    locations = session.scalar(
        select(func.count(func.distinct(StockBalance.location_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)) or 0
    by_uom_rows = session.execute(
        select(StockBalance.uom,
               func.count(func.distinct(StockBalance.identity_id)),
               func.sum(StockBalance.on_hand))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(*stock_filters)
        .group_by(StockBalance.uom)).all()
    stock_rows = session.execute(
        stock_join.order_by(StockBalance.updated_at.desc(), StockBalance.id.desc()).limit(sample)
    ).all()

    # ---------------------------------------------------------------- tasks
    task_filters = [WarehouseTask.state.in_(OPEN_TASK_STATES)]
    if warehouses:
        task_filters.append(WarehouseTask.warehouse_id.in_(warehouses))
    if owners:
        # The task is attributed through the owners of the stock it moves.
        task_filters.append(TaskLine.identity_id.in_(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))))
    task_join = (select(WarehouseTask)
                 .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
                 .where(*task_filters))
    open_tasks = session.scalar(
        select(func.count(func.distinct(WarehouseTask.id)))
        .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
        .where(*task_filters)) or 0
    kind_rows = session.execute(
        select(WarehouseTask.kind, func.count(func.distinct(WarehouseTask.id)))
        .select_from(WarehouseTask)
        .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
        .where(*task_filters)
        .group_by(WarehouseTask.kind)).all()
    by_kind = {kind: int(count) for kind, count in kind_rows}
    stalled = session.scalar(
        select(func.count(func.distinct(WarehouseTask.id)))
        .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
        .where(*task_filters, WarehouseTask.state.in_(("exception", "paused")))
    ) or 0
    task_rows = session.scalars(
        task_join.order_by(WarehouseTask.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- receipts
    receipt_filters = [Receipt.state.in_(OPEN_RECEIPT_STATES)]
    if warehouses:
        receipt_filters.append(Receipt.warehouse_id.in_(warehouses))
    if owners:
        receipt_filters.append(Receipt.owner_id.in_(owners))
    receipts_open = session.scalar(
        select(func.count()).select_from(Receipt).where(*receipt_filters)) or 0
    receipts = session.scalars(
        select(Receipt).where(*receipt_filters).order_by(Receipt.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- outbound
    outbound_filters = [OutboundOrder.state.in_(OPEN_OUTBOUND_STATES)]
    if warehouses:
        outbound_filters.append(OutboundOrder.warehouse_id.in_(warehouses))
    if owners:
        outbound_filters.append(OutboundOrder.owner_id.in_(owners))
    outbound_open = session.scalar(
        select(func.count()).select_from(OutboundOrder).where(*outbound_filters)) or 0
    outbound = session.scalars(
        select(OutboundOrder).where(*outbound_filters).order_by(
            OutboundOrder.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- in transit
    transit_filters = [TaskTransit.state.in_(("PENDING", "LOST"))]
    if warehouses:
        transit_filters.append(or_(
            TaskTransit.from_location_id.in_(
                select(Location.id).where(Location.warehouse_id.in_(warehouses))),
            TaskTransit.to_location_id.in_(
                select(Location.id).where(Location.warehouse_id.in_(warehouses))),
        ))
    if owners:
        transit_filters.append(TaskTransit.identity_id.in_(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))))
    transit_count = session.scalar(
        select(func.count()).select_from(TaskTransit).where(*transit_filters)) or 0
    transits = session.execute(
        select(TaskTransit, TaskLine, WarehouseTask)
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(*transit_filters).order_by(TaskTransit.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- discrepancies
    mismatch_filters = [PositionMismatch.state.in_(("open", "verified"))]
    if warehouses:
        mismatch_filters.append(PositionMismatch.warehouse_id.in_(warehouses))
    if owners:
        mismatch_filters.append(PositionMismatch.owner_id.in_(owners))
    mismatches_count = session.scalar(
        select(func.count()).select_from(PositionMismatch).where(*mismatch_filters)) or 0
    mismatches = session.scalars(
        select(PositionMismatch).where(*mismatch_filters).order_by(
            PositionMismatch.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- approvals
    approval_row, approval_predicate = _approval_visibility(
        session, principal=principal, permissions=permissions, scope=scope,
        warehouses=warehouses, owners=owners)
    pending_filters = [approval_row.status == "requested", approval_predicate]
    approvals_pending = session.scalar(
        select(func.count()).select_from(approval_row).where(*pending_filters)) or 0
    approvals = session.scalars(
        select(approval_row).where(*pending_filters).order_by(
            approval_row.id.desc()).limit(sample)).all()

    # ---------------------------------------------------------------- protected
    hold_filters = [StockHold.state != "released"]
    if owners:
        hold_filters.append(StockHold.identity_id.in_(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id.in_(owners))))
    if warehouses:
        hold_filters.append(StockHold.location_id.in_(
            select(Location.id).where(Location.warehouse_id.in_(warehouses))))
    # Holds are summed per unit of measure: adding 5 EA to 5 KG would be a number that means
    # nothing. The hold carries the unit it was created with, so no join (and no duplicated
    # row per ledger entry) is needed to group them.
    hold_rows = session.execute(
        select(StockHold.uom, func.sum(StockHold.qty))
        .where(*hold_filters)
        .group_by(StockHold.uom)).all()
    protected_by_uom = [{"uom": uom, "qty": str(qty or 0)} for uom, qty in hold_rows]

    return {
        "warehouse_id": warehouse_id, "owner_id": owner_id,
        "stock": {
            "identities": int(identities),
            "locations": int(locations),
            "units": sorted({row[0] for row in by_uom_rows}),
            "by_uom": [{"uom": uom, "identities": int(count), "on_hand": str(total or 0)}
                       for uom, count, total in by_uom_rows],
            "sample": [
                {"identity_id": identity.id, "product_id": product.id, "sku": product.sku,
                 "product_name": product.name, "location_id": location.id,
                 "location_code": location.code, "warehouse_id": location.warehouse_id,
                 "owner_id": identity.owner_id, "uom": balance.uom,
                 "on_hand": str(balance.on_hand), "reserved": str(balance.reserved),
                 "held": str(balance.held),
                 "quality_status": identity.quality_status}
                for balance, location, identity, product in stock_rows
            ],
        },
        "receipts": {
            "open": int(receipts_open),
            "sample": [{"receipt_id": row.id, "receipt_no": row.receipt_no,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "owner_id": row.owner_id} for row in receipts],
        },
        "tasks": {
            "open": int(open_tasks),
            "by_kind": by_kind,
            "putaway": by_kind.get("putaway", 0),
            "pick": by_kind.get("pick", 0),
            "transfer": by_kind.get("transfer", 0),
            "exception": int(stalled),
            "sample": [{"task_id": row.id, "task_no": row.task_no, "kind": row.kind,
                        "state": row.state, "warehouse_id": row.warehouse_id,
                        "assigned_to": row.assigned_to} for row in task_rows],
        },
        "outbound": {
            "open": int(outbound_open),
            "sample": [{"order_id": row.id, "order_no": row.order_no, "state": row.state,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in outbound],
        },
        "in_transit": {
            "open": int(transit_count),
            "sample": [{"transit_id": transit.id, "task_id": task.id,
                        "task_no": task.task_no, "qty": str(transit.qty),
                        "state": transit.state,
                        "from_location_id": transit.from_location_id,
                        "to_location_id": transit.to_location_id,
                        "started_at": None if transit.started_at is None
                        else transit.started_at.isoformat()}
                       for transit, line, task in transits],
        },
        "exceptions": {
            "position_mismatches": int(mismatches_count),
            "stalled_tasks": int(stalled),
            "sample": [{"id": row.id, "kind": row.kind, "state": row.state,
                        "hu_id": row.hu_id, "identity_id": row.identity_id,
                        "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
                       for row in mismatches],
        },
        "approvals": {
            "pending": int(approvals_pending),
            "sample": [{"approval_id": row.approval_id,
                        "capability_id": row.capability_id,
                        "requested_by": row.requested_by,
                        "requested_at": None if row.requested_at is None
                        else row.requested_at.isoformat()}
                       for row in approvals],
        },
        "protected": {
            "by_uom": protected_by_uom,
            "total": " | ".join(f"{item['qty']} {item['uom']}" for item in protected_by_uom),
        },
    }
