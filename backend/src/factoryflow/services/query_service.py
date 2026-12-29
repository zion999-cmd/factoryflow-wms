"""Product query surfaces (P0006.3).

The standard capabilities are mostly **single-object** reads: "give me receipt 42", "give me
outbound order 7". A warehouse console needs the other half - "show me today's open receipts in
this warehouse, paged, filtered, with their progress" - and building that out of single-object
reads would mean paging the whole table in the browser.

This module is that missing half. It is deliberately narrow:

* every function is **read-only**; nothing here writes stock, tasks or documents;
* authorisation is a **SQL predicate list from `DataScope`**, applied before paging, counting and
  grouping - never a trim of an already-fetched result;
* quantities are returned **per unit of measure** and never summed across units;
* derived numbers (allocatable, reserved, held, protected) come from the existing services, so the
  console cannot disagree with the engine that actually allocates stock;
* a page is bounded, and a response says how many rows the *range* holds so the UI can page.

The contracts that expose these functions are `CAP-WEB-*`: product surfaces counted separately
from the 75 standard business capabilities.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable, Sequence

from sqlalchemy import and_, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from factoryflow.domain.counting import (
    CountAdjustment,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
)
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import (
    ArrivalNotice,
    ArrivalPlanLine,
    InboundLine,
    InboundOrder,
    PutawayDemand,
    Receipt,
    ReceiptLine,
    ReceiptVariance,
)
from factoryflow.domain.masterdata import Lot, Owner, Serial, Uom, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Product,
    Location,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import (
    OutboundAllocation,
    OutboundLine,
    OutboundOrder,
    PackingUnit,
    Shipment,
    ShipmentLine,
    ShipmentCheck,
    StagingBinding,
)
from factoryflow.domain.returns import ReturnLine, ReturnOrder, ReverseDocument, ReverseLine
from factoryflow.domain.task import TASK_OPEN, TaskLine, WarehouseTask
from factoryflow.domain.transfer import (
    TaskTransit,
    TransferLine,
    TransferOrder,
    TransferVariance,
)
from factoryflow.errors import ValidationError
from factoryflow.services import inventory_service

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
ZERO = Decimal(0)

#: Task states that mean "still being worked on". Taken from `task_service._TRANSITIONS` and the
#: pause/exception helpers, not from a guess: `created` and `in_progress` are the real names.
OPEN_TASK_STATES = TASK_OPEN


def _qty(value: Any) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _page(offset: Any, limit: Any) -> tuple[int, int]:
    try:
        start = max(0, int(offset or 0))
    except (TypeError, ValueError) as exc:
        raise ValidationError("offset must be a non-negative integer") from exc
    try:
        size = int(limit or DEFAULT_LIMIT)
    except (TypeError, ValueError) as exc:
        raise ValidationError("limit must be an integer") from exc
    return start, max(1, min(size, MAX_LIMIT))


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _by_uom(pairs: Iterable[tuple[str, Decimal]]) -> list[dict[str, str]]:
    """Quantities grouped by unit of measure; never summed across units."""
    totals: dict[str, Decimal] = {}
    for uom, qty in pairs:
        totals[uom] = totals.get(uom, ZERO) + _qty(qty)
    return [{"uom": uom, "qty": str(qty)} for uom, qty in sorted(totals.items())]


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _scope_warehouse(scope, warehouse_id: int | None) -> None:
    if warehouse_id is None:
        return
    scope.assert_warehouse(int(warehouse_id))


def _owner_identities(scope, owner_id: int | None):
    """`select(InventoryIdentity.id)` restricted to the caller's owners and the filter."""
    stmt = select(InventoryIdentity.id)
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        stmt = stmt.where(InventoryIdentity.owner_id == int(owner_id))
    elif not scope.is_global:
        stmt = stmt.where(InventoryIdentity.owner_id.in_(list(scope.owner_ids)))
    return stmt


# --------------------------------------------------------------------------- inbound
def _order_by(model, mode):
    if mode == "latest":
        return model.created_at.desc(), model.id.desc()
    if mode == "oldest":
        return model.created_at.asc(), model.id.asc()
    if mode == "number":
        return model.order_no.asc(), model.id.asc()
    if mode == "reverse_number":
        return model.order_no.desc(), model.id.desc()
    raise ValidationError("请使用单据列表支持的排序方式。")


def _inbound_filters(scope, warehouse_id, owner_id, search, inbound_order_id=None, receipt_id=None,
                     order_status=None, receipt_status=None):
    order_stmt = select(InboundOrder)
    receipt_stmt = select(Receipt).join(InboundOrder, and_(
        Receipt.inbound_order_id == InboundOrder.id, Receipt.warehouse_id == InboundOrder.warehouse_id,
        Receipt.owner_id == InboundOrder.owner_id))
    if inbound_order_id is not None:
        order_stmt = order_stmt.where(InboundOrder.id == inbound_order_id)
        receipt_stmt = receipt_stmt.where(InboundOrder.id == inbound_order_id)
    if receipt_id is not None:
        receipt_stmt = receipt_stmt.where(Receipt.id == receipt_id)
        order_stmt = order_stmt.where(InboundOrder.id.in_(select(Receipt.inbound_order_id).where(
            Receipt.id == receipt_id, Receipt.owner_id == InboundOrder.owner_id,
            Receipt.warehouse_id == InboundOrder.warehouse_id)))
    if not scope.is_global:
        order_stmt = order_stmt.where(*scope.predicates(InboundOrder))
        receipt_stmt = receipt_stmt.where(*scope.predicates(Receipt))
    if warehouse_id is not None:
        order_stmt = order_stmt.where(InboundOrder.warehouse_id == int(warehouse_id))
        receipt_stmt = receipt_stmt.where(Receipt.warehouse_id == int(warehouse_id))
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        order_stmt = order_stmt.where(InboundOrder.owner_id == int(owner_id))
        receipt_stmt = receipt_stmt.where(Receipt.owner_id == int(owner_id))
    if order_status:
        order_stmt = order_stmt.where(InboundOrder.state.in_(list(order_status)))
    if receipt_status:
        receipt_stmt = receipt_stmt.where(Receipt.state.in_(list(receipt_status)))
    if search:
        pattern = _like(search)
        order_stmt = order_stmt.where(or_(InboundOrder.order_no.ilike(pattern, escape="\\"),
            InboundOrder.supplier_ref.ilike(pattern, escape="\\")))
        receipt_stmt = receipt_stmt.where(or_(
            InboundOrder.order_no.ilike(pattern, escape="\\"),
            Receipt.receipt_no.ilike(pattern, escape="\\"),
            InboundOrder.supplier_ref.ilike(pattern, escape="\\"),
            Receipt.supplier_ref.ilike(pattern, escape="\\")))
    return order_stmt, receipt_stmt


def _outbound_filters(scope, warehouse_id, owner_id, search, order_id=None, status=None):
    stmt = select(OutboundOrder)
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(OutboundOrder))
    if order_id is not None:
        stmt = stmt.where(OutboundOrder.id == order_id)
    if warehouse_id is not None:
        stmt = stmt.where(OutboundOrder.warehouse_id == int(warehouse_id))
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        stmt = stmt.where(OutboundOrder.owner_id == int(owner_id))
    if status:
        stmt = stmt.where(OutboundOrder.state.in_(list(status)))
    if search:
        pattern = _like(search)
        stmt = stmt.where(or_(OutboundOrder.order_no.ilike(pattern, escape="\\"),
                              OutboundOrder.customer_ref.ilike(pattern, escape="\\")))
    return stmt


def inbound_documents(
    session: Session,
    *,
    scope,
    order_sort: str = "latest",
    partner_id: int | None = None,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    order_status: Sequence[str] | None = None,
    receipt_status: Sequence[str] | None = None,
    receipt_id: int | None = None,
    inbound_order_id: int | None = None,
    queue_search: str | None = None,
    queue_offset: int = 0,
    queue_limit: int = 200,
    demand_id: int | None = None,
    search: str | None = None,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Inbound orders and receipts with their real progress, paged after filtering.

    Order and receipt states are **different state machines** (`draft → open → received` versus
    `expected → arrived → receiving`), so they are filtered separately: one shared `status` list
    would silently match nothing on one of the two tables.
    """
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    order_stmt, receipt_stmt = _inbound_filters(scope, warehouse_id, owner_id, search, inbound_order_id,
                                                receipt_id, order_status, receipt_status)
    if partner_id is not None:
        order_stmt = order_stmt.where(InboundOrder.partner_id == partner_id)
        receipt_stmt = receipt_stmt.where(InboundOrder.partner_id == partner_id)
    order_total = session.scalar(
        select(func.count()).select_from(order_stmt.subquery())) or 0
    orders = session.scalars(
        order_stmt.order_by(*_order_by(InboundOrder, order_sort))
        .offset(start).limit(size)).all()
    receipt_total = session.scalar(
        select(func.count()).select_from(receipt_stmt.subquery())) or 0
    receipts = session.scalars(
        receipt_stmt.order_by(Receipt.created_at.desc(), Receipt.id.desc())
        .offset(start).limit(size)).all()

    order_lines: dict[int, list[InboundLine]] = {}
    if orders:
        for line in session.scalars(select(InboundLine).where(
                InboundLine.order_id.in_([row.id for row in orders])).order_by(InboundLine.line_no)).all():
            order_lines.setdefault(line.order_id, []).append(line)
    receipt_lines: dict[int, list[ReceiptLine]] = {}
    if receipts:
        ids = [row.id for row in receipts]
        order_ids = {row.inbound_order_id for row in receipts}
        sources = {row.id: row for row in session.scalars(
            select(InboundOrder).where(InboundOrder.id.in_(order_ids)))}
        from factoryflow.domain.production import ProductionNotice
        returns = set(session.scalars(select(ProductionNotice.inbound_id).where(
            ProductionNotice.inbound_id.in_(order_ids), ProductionNotice.kind.in_(("unused", "defect")))))
        demands = {line.id: line for line in session.scalars(
            select(InboundLine).where(InboundLine.order_id.in_(order_ids)))}
        outcomes = {(line, kind, state): str(qty) for line, kind, state, qty in session.execute(
            select(ReceiptVariance.receipt_line_id, ReceiptVariance.kind, ReceiptVariance.state,
                   func.sum(ReceiptVariance.qty)).where(ReceiptVariance.receipt_id.in_(ids))
            .group_by(ReceiptVariance.receipt_line_id, ReceiptVariance.kind, ReceiptVariance.state))}

        for line in session.scalars(select(ReceiptLine).where(
                ReceiptLine.receipt_id.in_(ids)).order_by(ReceiptLine.line_no)).all():
            receipt_lines.setdefault(line.receipt_id, []).append(line)
        variance_counts = dict(session.execute(
            select(ReceiptVariance.receipt_id, func.count())
            .where(ReceiptVariance.receipt_id.in_(ids), ReceiptVariance.state == "open")
            .group_by(ReceiptVariance.receipt_id)).all())
        demand_counts = dict(session.execute(
            _visible_demands(scope).with_only_columns(PutawayDemand.receipt_id, func.count())
            .where(PutawayDemand.receipt_id.in_(ids), PutawayDemand.state == "pending")
            .group_by(PutawayDemand.receipt_id)).all())

    product_ids = {line.product_id for rows in (*order_lines.values(), *receipt_lines.values())
                   for line in rows}
    products = {row.id: row for row in session.scalars(
        select(Product).where(Product.id.in_(product_ids))).all()} if product_ids else {}
    owners = {row.id: row for row in session.scalars(select(Owner).where(Owner.id.in_(
        {row.owner_id for row in (*orders, *receipts)}))).all()} if (orders or receipts) else {}

    order_rows = []
    for order in orders:
        lines = order_lines.get(order.id, [])
        order_rows.append({
            "id": order.id,
            "order_no": order.order_no,
            "warehouse_id": order.warehouse_id,
            "owner_id": order.owner_id,
            "owner_code": owners.get(order.owner_id).code if owners.get(order.owner_id) else None,
            "kind": order.kind,
            "state": order.state,
            "supplier_ref": order.supplier_ref,
            "partner": order.partner_snapshot,
            "note": order.note,
            "created_at": _time(order.created_at),
            "dispatched_at": _time(order.dispatched_at),
            "closed_at": _time(order.closed_at),
            "line_count": len(lines),
            "expected_by_uom": _by_uom((line.uom, line.expected_qty) for line in lines),
            "received_by_uom": _by_uom((line.uom, line.received_qty) for line in lines),
            "open_lines": sum(1 for line in lines if line.state not in ("closed", "cancelled")),
            "lines": [{
                "line_no": line.line_no,
                "product_id": line.product_id,
                "sku": products[line.product_id].sku if line.product_id in products else None,
                "name": products[line.product_id].name if line.product_id in products else None,
                "min_remaining_days": line.min_remaining_days,
                "lot_code": line.lot_code,
                "uom": line.uom,
                "expected_qty": str(line.expected_qty),
                "received_qty": str(line.received_qty),
                "state": line.state,
            } for line in lines],
        })

    progress = _putaway_progress(session, scope, ids) if receipts else {}
    scheduled = {}
    if receipts:
        plans = (select(ReceiptLine.id, ArrivalNotice.notice_no, ArrivalPlanLine.qty)
                 .join(Receipt, Receipt.id == ReceiptLine.receipt_id)
                 .join(ArrivalNotice, and_(ArrivalNotice.receipt_id == Receipt.id,
                                           ArrivalNotice.order_id == Receipt.inbound_order_id))
                 .outerjoin(ArrivalPlanLine, and_(ArrivalPlanLine.notice_id == ArrivalNotice.id,
                                                 ArrivalPlanLine.inbound_line_id == ReceiptLine.inbound_line_id))
                 .where(Receipt.id.in_(ids)))
        if not scope.is_global:
            plans = plans.where(*scope.predicates(Receipt))
        scheduled = {key: (code, qty or Decimal(0)) for key, code, qty in session.execute(plans)}

    def arrival_quantities(line):
        if line.id not in scheduled:
            return {}
        number, qty = scheduled[line.id]
        source = demands[line.inbound_line_id]
        available = source.expected_qty - source.received_qty if source.state in ("open", "partial") else 0
        return {"notice_no": number, "planned_qty": str(qty),
                "suggested_receipt": str(max(0, min(qty - line.arrived_qty, available)))}

    receipt_rows = []
    for receipt in receipts:
        lines = receipt_lines.get(receipt.id, [])
        for line in lines:
            source = demands.get(line.inbound_line_id)
            if not source or source.order_id != receipt.inbound_order_id or source.product_id != line.product_id:
                from factoryflow.security import ScopeViolation

                raise ScopeViolation("原单与收货行不一致。")
        receipt_rows.append({
            "order_no": sources[receipt.inbound_order_id].order_no,
            "id": receipt.id,
            "receipt_no": receipt.receipt_no,
            "inbound_order_id": receipt.inbound_order_id,
            "warehouse_id": receipt.warehouse_id,
            "owner_id": receipt.owner_id,
            "owner_code": owners.get(receipt.owner_id).code if owners.get(receipt.owner_id) else None,
            "kind": receipt.kind,
            "state": receipt.state,
            "supplier_ref": receipt.supplier_ref,
            "dock_location_id": receipt.dock_location_id,
            "note": receipt.note,
            "created_at": _time(receipt.created_at),
            "arrived_at": _time(receipt.arrived_at),
            "received_at": _time(receipt.received_at),
            "closed_at": _time(receipt.closed_at),
            "expected_by_uom": _by_uom((line.uom, line.expected_qty) for line in lines),
            "arrived_by_uom": _by_uom((line.uom, line.arrived_qty) for line in lines),
            "accepted_by_uom": _by_uom((line.uom, line.accepted_qty) for line in lines),
            "open_variances": int(variance_counts.get(receipt.id, 0)),
            "pending_putaway": int(demand_counts.get(receipt.id, 0)),
            "lines": [{
                "line_no": line.line_no,
                "product_id": line.product_id,
                "sku": products[line.product_id].sku if line.product_id in products else None,
                "name": products[line.product_id].name if line.product_id in products else None,
                "min_remaining_days": demands[line.inbound_line_id].min_remaining_days,
                "lot_code": line.lot_code,
                "uom": line.uom,
                "expected_qty": str(line.expected_qty),
                "arrived_qty": str(line.arrived_qty),
                "accepted_qty": str(line.accepted_qty),
                "putaway": _progress(line, progress),
                **arrival_quantities(line),
                "serial_controlled": products[line.product_id].serial_controlled,
                "inspection_required": (receipt.inbound_order_id in returns
                                        or products[line.product_id].inspection_required),
                "batch_tracked": products[line.product_id].batch_tracked,
                "cumulative_qty": str(demands[line.inbound_line_id].received_qty),
                "remaining_qty": str(max(Decimal(0), demands[line.inbound_line_id].expected_qty
                                         - demands[line.inbound_line_id].received_qty))
                if demands[line.inbound_line_id].state not in ("closed", "cancelled") else "0",
                "short_qty": outcomes.get((line.id, "short_receipt", "closed"), "0"),
                "rejected_qty": outcomes.get((line.id, "over_receipt", "rejected"), "0"),
                "undecided_qty": outcomes.get((line.id, "over_receipt", "open"), "0"),
                "unstocked_qty": str(_qty(line.arrived_qty) - _qty(line.accepted_qty)),
                "state": line.state,
            } for line in lines],
        })

    return {
        "orders": {"total": int(order_total), "offset": start, "limit": size,
                   "rows": order_rows},
        "receipts": {"total": int(receipt_total), "offset": start, "limit": size,
                     "rows": receipt_rows},
        # The putaway queue the receiving work created. It is the same read surface because
        # "what arrived but is not on a shelf yet" is the inbound screen's own question.
        "demand_queue": putaway_queue(session, scope=scope, warehouse_id=warehouse_id,
                                      owner_id=owner_id, limit=queue_limit, offset=queue_offset,
                                      search=queue_search, demand_id=demand_id, partner_id=partner_id),
    }


def _visible_demands(scope):
    """仓库、货主、来源及实物一致才允许进入计数、分页或汇总。"""
    stmt = (select(PutawayDemand)
            .join(Receipt, and_(Receipt.id == PutawayDemand.receipt_id,
                                Receipt.warehouse_id == PutawayDemand.warehouse_id))
            .join(ReceiptLine, and_(ReceiptLine.id == PutawayDemand.receipt_line_id,
                                    ReceiptLine.receipt_id == Receipt.id))
            .join(InventoryIdentity, and_(InventoryIdentity.id == PutawayDemand.identity_id,
                                          InventoryIdentity.owner_id == Receipt.owner_id,
                                          InventoryIdentity.product_id == ReceiptLine.product_id,
                                          InventoryIdentity.hu_id.is_not_distinct_from(PutawayDemand.hu_id)))
            .join(Location, and_(Location.id == PutawayDemand.location_id,
                                 Location.warehouse_id == Receipt.warehouse_id)))
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(PutawayDemand), *scope.predicates(Receipt))
    return stmt


def _putaway_progress(session, scope, ids):
    totals = {}
    stmt = _visible_demands(scope).where(PutawayDemand.receipt_id.in_(ids))
    posted = (select(TaskLine.putaway_demand_id.label("source"), func.sum(TaskLine.posted_qty).label("qty"))
              .where(TaskLine.state == "posted", TaskLine.putaway_demand_id.in_(
                  stmt.with_only_columns(PutawayDemand.id))).group_by(TaskLine.putaway_demand_id).subquery())
    # Only the current allocation or an irrevocably shipped remainder contributes.
    from sqlalchemy import case
    a = OutboundAllocation
    moved = case((a.state == "released", a.shipped_qty), else_=a.picked_qty)
    dock = (select(a.dock_demand_id.label("source"), func.sum(moved).label("qty"))
            .join(OutboundLine, a.order_line_id == OutboundLine.id)
            .join(OutboundOrder, OutboundOrder.id == OutboundLine.order_id)
            .where(a.dock_demand_id.in_(stmt.with_only_columns(PutawayDemand.id)),
                   or_(a.state != "released", a.shipped_qty > 0)))
    if not scope.is_global:
        dock = dock.where(*scope.predicates(OutboundOrder))
    dock = dock.group_by(a.dock_demand_id).subquery()
    rows = (stmt.add_columns(posted.c.qty, dock.c.qty)
            .outerjoin(posted, posted.c.source == PutawayDemand.id)
            .outerjoin(dock, dock.c.source == PutawayDemand.id))
    for demand, qty, routed in session.execute(rows):
        values = totals.setdefault(demand.receipt_line_id, dict(pending=0, claimed=0, done=0))
        if routed is not None:
            if qty is not None or not 0 <= routed <= demand.qty or demand.state != (
                    "done" if routed == demand.qty else "claimed"):
                values["unknown"] = True
                continue
            values["crossdocked"] = values.get("crossdocked", 0) + routed
            values["claimed"] += demand.qty - routed
        elif demand.state == "done" and qty != demand.qty:
            values["unknown"] = True
        elif demand.state in ("pending", "claimed", "done"):
            values[demand.state] += demand.qty
    return totals


def _progress(line, totals):
    values = totals.get(line.id, dict(pending=0, claimed=0, done=0))
    if values.get("unknown") or sum(values.values()) != line.accepted_qty:
        return None
    return {key: str(value) for key, value in values.items()}


def putaway_queue(
    session: Session,
    *,
    scope,
    partner_id: int | None = None,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    limit: int = 200,
    offset: int = 0,
    search: str | None = None,
    demand_id: int | None = None,
) -> dict[str, Any]:
    from factoryflow.services.task_service import suggest_placement

    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)
    stmt = (_visible_demands(scope)
            .join(Owner, Owner.id == Receipt.owner_id)
            .join(Product, Product.id == InventoryIdentity.product_id)
            .outerjoin(HandlingUnit, HandlingUnit.id == PutawayDemand.hu_id)
            .outerjoin(Lot, and_(Lot.id == InventoryIdentity.lot_id, Lot.product_id == Product.id))
            .outerjoin(Serial, and_(Serial.id == InventoryIdentity.serial_id, Serial.product_id == Product.id))
            .where(PutawayDemand.state == "pending", or_(PutawayDemand.hu_id.is_(None), and_(
                HandlingUnit.warehouse_id == Receipt.warehouse_id, HandlingUnit.owner_id == Receipt.owner_id))))
    if partner_id is not None:
        stmt = stmt.where(select(InboundOrder.id).where(
            InboundOrder.id == Receipt.inbound_order_id, InboundOrder.partner_id == partner_id,
            InboundOrder.owner_id == Receipt.owner_id, InboundOrder.warehouse_id == Receipt.warehouse_id
        ).exists())
    if warehouse_id is not None:
        stmt = stmt.where(PutawayDemand.warehouse_id == int(warehouse_id))
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        stmt = stmt.where(Receipt.owner_id == int(owner_id))
    if demand_id is not None:
        stmt = stmt.where(PutawayDemand.id == demand_id)
    if search:
        stmt = stmt.where(or_(*(column.ilike(_like(search), escape="\\") for column in (
            Receipt.receipt_no, Product.sku, Product.name, HandlingUnit.code, Lot.code, Serial.serial_no))))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = []
    page = stmt.add_columns(Receipt, ReceiptLine, InventoryIdentity, Owner, Product, Location,
                            HandlingUnit.code, Lot.code, Serial.serial_no)
    for demand, receipt, line, identity, owner, product, location, hu, lot, serial in session.execute(
            page.order_by(PutawayDemand.created_at, PutawayDemand.id).offset(start).limit(size)):
        suggestion = None
        if demand_id is not None:
            suggestion = suggest_placement(session, warehouse_id=demand.warehouse_id, identity=identity,
                                           qty=demand.qty, exclude_location_ids={demand.location_id})
        rows.append({
            "id": demand.id, "warehouse_id": demand.warehouse_id,
            "receipt_id": receipt.id, "receipt_no": receipt.receipt_no,
            "receipt_line_id": line.id, "line_no": line.line_no,
            "location_id": location.id, "location_code": location.code,
            "identity_id": identity.id, "product_id": product.id, "sku": product.sku, "name": product.name,
            "owner_id": owner.id, "owner_code": owner.code, "quality_status": identity.quality_status,
            "hu_id": demand.hu_id, "hu_code": hu, "lot_code": lot, "serial_no": serial,
            "qty": str(demand.qty), "uom": demand.uom, "state": demand.state,
            "created_at": _time(demand.created_at),
            "suggested_code": suggestion.code if suggestion else None,
            "suggested_reason": ("按上架策略及容量、混放条件筛选" if suggestion.reason.startswith("strategy:")
                                 else "按可用容量、占用及库位顺序筛选") if suggestion else None,
        })
    from factoryflow.services.flow_receipts import attach
    attach(session, rows)
    return {"total": int(total), "offset": start, "limit": size, "rows": rows}


# --------------------------------------------------------------------------- outbound
def outbound_documents(
    session: Session,
    *,
    scope,
    order_sort: str = "latest",
    partner_id: int | None = None,
    order_id: int | None = None,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    status: Sequence[str] | None = None,
    search: str | None = None,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Outbound orders with allocation/pick/ship progress, plus their shipments."""
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    stmt = _outbound_filters(scope, warehouse_id, owner_id, search, order_id, status)
    if partner_id is not None:
        stmt = stmt.where(OutboundOrder.partner_id == partner_id)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    orders = session.scalars(
        stmt.order_by(*_order_by(OutboundOrder, order_sort))
        .offset(start).limit(size)).all()
    ids = [row.id for row in orders]
    lines: dict[int, list[OutboundLine]] = {}
    allocations: dict[int, list[OutboundAllocation]] = {}
    staging: dict[int, list[StagingBinding]] = {}
    shipments: dict[int, list[Shipment]] = {}
    packing: dict[int, int] = {}
    assigned: set[int] = set()
    if ids:
        for line in session.scalars(select(OutboundLine).where(
                OutboundLine.order_id.in_(ids))).all():
            lines.setdefault(line.order_id, []).append(line)
        line_ids = [line.id for rows in lines.values() for line in rows]
        if line_ids:
            for alloc in session.scalars(select(OutboundAllocation).where(
                    OutboundAllocation.order_line_id.in_(line_ids))).all():
                allocations.setdefault(alloc.order_line_id, []).append(alloc)
            assigned = set(session.scalars(
                select(TaskLine.outbound_allocation_id).join(WarehouseTask)
                .join(OutboundAllocation, OutboundAllocation.id == TaskLine.outbound_allocation_id)
                .where(OutboundAllocation.order_line_id.in_(line_ids), WarehouseTask.kind == "pick",
                       WarehouseTask.state.in_(TASK_OPEN), TaskLine.state.not_in(("posted", "cancelled")))))
            for row in session.scalars(select(StagingBinding).where(
                    StagingBinding.outbound_line_id.in_(line_ids))).all():
                staging.setdefault(row.outbound_line_id, []).append(row)
            packing = dict(session.execute(
                select(StagingBinding.outbound_line_id, func.count(func.distinct(PackingUnit.id)))
                .join(PackingUnit, PackingUnit.id == StagingBinding.packing_unit_id)
                .where(StagingBinding.outbound_line_id.in_(line_ids))
                .group_by(StagingBinding.outbound_line_id)).all())
        for shipment in session.scalars(select(Shipment).where(
                Shipment.outbound_order_id.in_(ids))).all():
            shipments.setdefault(shipment.outbound_order_id, []).append(shipment)

    product_ids = {line.product_id for rows in lines.values() for line in rows}
    products = {row.id: row for row in session.scalars(
        select(Product).where(Product.id.in_(product_ids))).all()} if product_ids else {}
    owners = {row.id: row for row in session.scalars(select(Owner).where(Owner.id.in_(
        {row.owner_id for row in orders}))).all()} if orders else {}
    locations = {row.id: row for row in session.scalars(select(Location).where(Location.id.in_(
        {row.staging_location_id for row in orders if row.staging_location_id}))).all()} \
        if any(row.staging_location_id for row in orders) else {}

    rows = []
    # 用本页已授权订单的暂存行精确取业务编码，不改变订单的计数和分页。
    stage_ids = [b.id for items in staging.values() for b in items]
    stage_info = {}
    draft_for = {}
    if stage_ids:
        details = (select(StagingBinding.id, Location.code, HandlingUnit.code,
                          PackingUnit.code, PackingUnit.state, Lot.code, Serial.serial_no)
                   .select_from(StagingBinding)
                   .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
                   .join(OutboundOrder, OutboundOrder.id == OutboundLine.order_id)
                   .join(Location, (Location.id == StagingBinding.staging_location_id)
                         & (Location.warehouse_id == OutboundOrder.warehouse_id))
                   .join(InventoryIdentity, (InventoryIdentity.id == StagingBinding.identity_id)
                         & (InventoryIdentity.owner_id == OutboundOrder.owner_id))
                   .outerjoin(HandlingUnit, (HandlingUnit.id == StagingBinding.hu_id)
                              & (HandlingUnit.owner_id == OutboundOrder.owner_id)
                              & (HandlingUnit.warehouse_id == OutboundOrder.warehouse_id))
                   .outerjoin(PackingUnit, (PackingUnit.id == StagingBinding.packing_unit_id)
                              & (PackingUnit.hu_id == HandlingUnit.id))
                   .outerjoin(Lot, Lot.id == InventoryIdentity.lot_id)
                   .outerjoin(Serial, Serial.id == InventoryIdentity.serial_id)
                   .where(StagingBinding.id.in_(stage_ids)))
        for key, loc, hu, pack, state, lot, serial in session.execute(details):
            stage_info[key] = dict(staging_code=loc, hu_code=hu, packing_code=pack,
                                   packing_state=state, lot_code=lot, serial_no=serial)
        draft_for = dict(session.execute(select(ShipmentLine.binding_id, Shipment.shipment_no)
                         .join(Shipment).where(ShipmentLine.binding_id.in_(stage_ids),
                         Shipment.outbound_order_id.in_(ids), Shipment.state == "draft")).all())
    from factoryflow.domain.outbound import OutboundDisposition

    checks = {}
    shipment_ids = [s.id for group in shipments.values() for s in group]
    if shipment_ids:
        for event in session.scalars(select(ShipmentCheck).where(
                ShipmentCheck.shipment_id.in_(shipment_ids)).order_by(ShipmentCheck.revision)):
            checks.setdefault(event.shipment_id, []).append({
                "action": event.action, "revision": event.revision, "actor": event.actor, "at": _time(event.at),
                "transport_ref": event.transport_ref, "note": event.note, "observed": event.observed,
            })
    from factoryflow.services.putback_service import public_item

    dispositions = {}
    for event in session.scalars(select(OutboundDisposition).where(
            OutboundDisposition.order_id.in_(ids)).order_by(OutboundDisposition.id.desc())):
        dispositions.setdefault(event.order_id, []).append({
            "action": event.action, "reason": event.reason, "actor": event.actor, "at": _time(event.created_at),
            "returns": [public_item(row) for row in event.snapshot.get("returns", [])],
            "previous_close": event.snapshot.get("previous_close"), "lines": event.snapshot["lines"]})
    for order in orders:
        order_lines = lines.get(order.id, [])
        row_lines = []
        for line in order_lines:
            line_allocations = allocations.get(line.id, [])
            line_staging = staging.get(line.id, [])
            outstanding = sum((_qty(a.qty) - _qty(a.picked_qty) for a in line_allocations
                               if a.state == "reserved"), ZERO)
            ready = sum((_qty(a.qty) - _qty(a.picked_qty) for a in line_allocations
                         if a.state == "reserved" and a.id not in assigned), ZERO)
            row_lines.append({
                "line_no": line.line_no,
                "product_id": line.product_id,
                "sku": products[line.product_id].sku if line.product_id in products else None,
                "name": products[line.product_id].name if line.product_id in products else None,
                "min_remaining_days": line.min_remaining_days,
                "lot_code": line.lot_code,
                "uom": line.uom,
                "qty": str(line.qty),
                "allocated_qty": str(line.allocated_qty),
                "picked_qty": str(line.picked_qty),
                "shipped_qty": str(line.shipped_qty),
                "short_qty": str(line.short_qty),
                "waived_qty": str(line.waived_qty),
                "unallocated_qty": str(max(ZERO, line.qty - line.allocated_qty - line.waived_qty)),
                "unpicked_reserved_qty": str(outstanding),
                "ready_to_pick_qty": str(ready),
                "remaining_qty": str(max(ZERO, line.qty - line.shipped_qty - line.waived_qty)),
                "state": line.state,
                "allocations": [{
                    "id": alloc.id,
                    "crossdock": alloc.dock_demand_id is not None,
                    "identity_id": alloc.identity_id,
                    "location_id": alloc.location_id,
                    "hu_id": alloc.hu_id,
                    "qty": str(alloc.qty),
                    "picked_qty": str(alloc.picked_qty),
                    "shipped_qty": str(alloc.shipped_qty),
                    "state": alloc.state,
                } for alloc in line_allocations],
                "staged": [{
                    "id": bind.id,
                    "staging_location_id": bind.staging_location_id,
                    "identity_id": bind.identity_id,
                    "hu_id": bind.hu_id,
                    "packing_unit_id": bind.packing_unit_id,
                    **stage_info.get(bind.id, {}),
                    "draft_no": draft_for.get(bind.id),
                    "qty": str(_qty(bind.qty) - _qty(bind.shipped_qty)),
                    "shipped_qty": str(bind.shipped_qty),
                    "state": bind.state,
                } for bind in line_staging],
                "packing_units": int(packing.get(line.id, 0)),
            })
        rows.append({
            "id": order.id,
            "order_no": order.order_no,
            "warehouse_id": order.warehouse_id,
            "owner_id": order.owner_id,
            "owner_code": owners.get(order.owner_id).code if owners.get(order.owner_id) else None,
            "customer_ref": order.customer_ref,
            "partner": order.partner_snapshot,
            "promised_at": order.promised_at.isoformat() if order.promised_at else None,
            "dispatch_mode": order.dispatch_mode,
            "priority": order.priority,
            "dispositions": dispositions.get(order.id, []),
            "state": order.state,
            "staging_location_id": order.staging_location_id,
            "staging_code": (locations[order.staging_location_id].code
                             if order.staging_location_id in locations else None),
            "note": order.note,
            "created_at": _time(order.created_at),
            "closed_at": _time(order.closed_at),
            "demand_by_uom": _by_uom((line.uom, line.qty) for line in order_lines),
            "allocated_by_uom": _by_uom((line.uom, line.allocated_qty) for line in order_lines),
            "picked_by_uom": _by_uom((line.uom, line.picked_qty) for line in order_lines),
            "shipped_by_uom": _by_uom((line.uom, line.shipped_qty) for line in order_lines),
            "short_by_uom": _by_uom((line.uom, ZERO if line.waived_qty else line.short_qty)
                                     for line in order_lines),
            "lines": row_lines,
            "shipments": [{
                "id": shipment.id,
                "shipment_no": shipment.shipment_no,
                "checks": checks.get(shipment.id, []),
                "state": shipment.state,
                "carrier_ref": shipment.carrier_ref,
                "created_at": _time(shipment.created_at),
                "shipped_at": _time(shipment.shipped_at),
                "lines": [{
                    "line_no": line.line_no,
                    "binding_id": line.binding_id,
                    "identity_id": line.identity_id,
                    "hu_id": line.hu_id,
                    "qty": str(line.qty),
                    "state": line.state,
                } for line in session.scalars(select(ShipmentLine).where(
                    ShipmentLine.shipment_id == shipment.id)
                    .order_by(ShipmentLine.line_no)).all()],
            } for shipment in shipments.get(order.id, [])],
        })
    return {"total": int(total), "offset": start, "limit": size, "rows": rows}


# --------------------------------------------------------------------------- stock
def stock_query(
    session: Session,
    *,
    scope,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    zone_id: int | None = None,
    location_id: int | None = None,
    product_id: int | None = None,
    identity_id: int | None = None,
    lot_code: str | None = None,
    serial_no: str | None = None,
    hu_code: str | None = None,
    quality_status: Sequence[str] | None = None,
    uom: str | None = None,
    include_empty: bool = False,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """The stock workbench: real balances with the engine's own availability numbers.

    Availability is **not** recomputed here. Each row asks `inventory_service.available`, the
    same function the allocator uses, so the console cannot show stock the allocator would refuse.
    """
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    stmt = select(StockBalance)
    stmt = stmt.where(*scope.predicates(StockBalance)) if not scope.is_global else stmt
    if warehouse_id is not None:
        stmt = stmt.where(StockBalance.warehouse_id == int(warehouse_id))
    if location_id is not None:
        stmt = stmt.where(StockBalance.location_id == int(location_id))
    if product_id is not None:
        stmt = stmt.where(StockBalance.product_id == int(product_id))
    if uom:
        stmt = stmt.where(StockBalance.uom == uom)
    if not include_empty:
        stmt = stmt.where(StockBalance.on_hand > 0)

    identity_filters = []
    if identity_id is not None:
        stmt = stmt.where(StockBalance.identity_id == int(identity_id))
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        identity_filters.append(InventoryIdentity.owner_id == int(owner_id))
    if quality_status:
        identity_filters.append(InventoryIdentity.quality_status.in_(list(quality_status)))
    if lot_code:
        identity_filters.append(InventoryIdentity.lot_id.in_(
            select(Lot.id).where(Lot.code == lot_code)))
    if serial_no:
        identity_filters.append(InventoryIdentity.serial_id.in_(
            select(Serial.id).where(Serial.serial_no == serial_no)))
    if hu_code:
        identity_filters.append(InventoryIdentity.hu_id.in_(
            select(HandlingUnit.id).where(HandlingUnit.code == hu_code)))
    if identity_filters:
        stmt = stmt.where(StockBalance.identity_id.in_(
            select(InventoryIdentity.id).where(*identity_filters)))
    if zone_id is not None:
        stmt = stmt.where(StockBalance.location_id.in_(
            select(Location.id).where(Location.zone_id == int(zone_id))))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    balances = session.scalars(
        stmt.order_by(StockBalance.location_id, StockBalance.identity_id)
        .offset(start).limit(size)).all()

    identities = {row.id: row for row in session.scalars(select(InventoryIdentity).where(
        InventoryIdentity.id.in_({b.identity_id for b in balances}))).all()} if balances else {}
    locations = {row.id: row for row in session.scalars(select(Location).where(
        Location.id.in_({b.location_id for b in balances}))).all()} if balances else {}
    zones = {row.id: row for row in session.scalars(select(Zone).where(Zone.id.in_(
        {loc.zone_id for loc in locations.values() if loc.zone_id}))).all()} \
        if any(loc.zone_id for loc in locations.values()) else {}
    products = {row.id: row for row in session.scalars(select(Product).where(Product.id.in_(
        {b.product_id for b in balances}))).all()} if balances else {}
    owners = {row.id: row for row in session.scalars(select(Owner).where(Owner.id.in_(
        {i.owner_id for i in identities.values()}))).all()} if identities else {}
    lots = {row.id: row for row in session.scalars(select(Lot).where(Lot.id.in_(
        {i.lot_id for i in identities.values() if i.lot_id}))).all()} \
        if any(i.lot_id for i in identities.values()) else {}
    serials = {row.id: row for row in session.scalars(select(Serial).where(Serial.id.in_(
        {i.serial_id for i in identities.values() if i.serial_id}))).all()} \
        if any(i.serial_id for i in identities.values()) else {}
    hus = {row.id: row for row in session.scalars(select(HandlingUnit).where(
        HandlingUnit.id.in_({i.hu_id for i in identities.values() if i.hu_id}))).all()} \
        if any(i.hu_id for i in identities.values()) else {}
    from factoryflow.services import shelf_life
    counts = {(wh, ident): count for wh, ident, count in session.execute(
        select(StockBalance.warehouse_id, StockBalance.identity_id, func.count())
        .where(*scope.predicates(StockBalance),
               StockBalance.warehouse_id.in_({b.warehouse_id for b in balances}),
               StockBalance.identity_id.in_(list(identities)), StockBalance.on_hand > 0)
        .group_by(StockBalance.warehouse_id, StockBalance.identity_id))} if identities else {}
    filtered = stmt.subquery()
    totals = session.execute(select(filtered.c.uom, func.sum(filtered.c.on_hand))
                             .group_by(filtered.c.uom)).all()
    age = inventory_service.continuous_entry(select(StockBalance).where(
        *scope.predicates(StockBalance), StockBalance.id.in_([b.id for b in balances])))
    entries = dict(session.execute(select(age.c.key, age.c.entered_at)).all()) if balances else {}
    days = {key: shelf_life.business_day(session, key) for key in {b.warehouse_id for b in balances}}
    rows = []
    for balance in balances:
        identity = identities.get(balance.identity_id)
        location = locations.get(balance.location_id)
        product = products.get(balance.product_id)
        available = inventory_service.available(
            session, location_id=balance.location_id, identity_id=balance.identity_id)
        lot = lots.get(identity.lot_id) if identity else None
        day = days[balance.warehouse_id]
        rows.append({
            "entered_at": _time(entries.get(balance.id)),
            "business_date": day.isoformat(),
            "supplier_lot": lot.supplier_lot if lot else None,
            "manufactured_on": _time(lot.manufactured_on) if lot else None,
            "expiry_date": _time(lot.expiry_date) if lot else None,
            "remaining_days": (lot.expiry_date - day).days if lot and lot.expiry_date else None,
            "lot_reason": shelf_life.reason(lot, day),
            "identity_id": balance.identity_id,
            "location_id": balance.location_id,
            "location_code": location.code if location else None,
            "location_kind": location.kind if location else None,
            "zone_id": location.zone_id if location else None,
            "zone_code": (zones[location.zone_id].code
                          if location and location.zone_id in zones else None),
            "warehouse_id": balance.warehouse_id,
            "product_id": balance.product_id,
            "product_version": product.version if product else None,
            "sku": product.sku if product else None,
            "product_name": product.name if product else None,
            "owner_id": identity.owner_id if identity else None,
            "owner_code": (owners[identity.owner_id].code
                           if identity and identity.owner_id in owners else None),
            "quality_status": identity.quality_status if identity else None,
            "hu_id": identity.hu_id if identity else None,
            "hu_code": (hus[identity.hu_id].code
                        if identity and identity.hu_id in hus else None),
            "lot_code": (lots[identity.lot_id].code
                         if identity and identity.lot_id in lots else None),
            "serial_no": (serials[identity.serial_id].serial_no
                          if identity and identity.serial_id in serials else None),
            "uom": balance.uom,
            "on_hand": str(balance.on_hand),
            "reserved": str(balance.reserved),
            "held": str(balance.held),
            "protected_free": str(available.protected_free),
            "allocatable": str(available.allocatable),
            "allocatable_reason": available.reason,
            "other_locations": max(0, int(counts.get((balance.warehouse_id, balance.identity_id), 0)) - int(balance.on_hand > 0)),
            "updated_at": _time(balance.updated_at),
            "allocatable_override": bool(location.allocatable_override) if location else False,
        })
    return {
        "total": int(total), "offset": start, "limit": size,
        "rows": rows,
        # Totals per unit of measure, from the *range*, not from the page.
        "range_on_hand_by_uom": _by_uom(totals),
    }


# --------------------------------------------------------------------------- tasks
def task_centre(
    session: Session,
    *,
    scope,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    kind: Sequence[str] | None = None,
    status: Sequence[str] | None = None,
    assigned_to: str | None = None,
    source_type: str | None = None,
    search: str | None = None,
    open_only: bool = False,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """The task centre: every task the caller may see, with its lines and progress."""
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    stmt = select(WarehouseTask)
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(WarehouseTask))
    if warehouse_id is not None:
        stmt = stmt.where(WarehouseTask.warehouse_id == int(warehouse_id))
    if owner_id is not None:
        scope.assert_owner(owner_id)
        task_lines = select(TaskLine.id).where(TaskLine.task_id == WarehouseTask.id)
        stmt = stmt.where(task_lines.exists(), ~task_lines.where(or_(
            TaskLine.identity_id.is_(None), TaskLine.identity_id.not_in(
                select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner_id)))).exists())
    if kind:
        stmt = stmt.where(WarehouseTask.kind.in_(list(kind)))
    if status:
        stmt = stmt.where(WarehouseTask.state.in_(list(status)))
    if open_only:
        stmt = stmt.where(WarehouseTask.state.in_(OPEN_TASK_STATES))
    if assigned_to:
        stmt = stmt.where(WarehouseTask.assigned_to == assigned_to)
    if source_type:
        stmt = stmt.where(WarehouseTask.source_type == source_type)
    if search:
        stmt = stmt.where(WarehouseTask.task_no.ilike(_like(search), escape="\\"))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    tasks = session.scalars(
        stmt.order_by(WarehouseTask.priority.desc(), WarehouseTask.id.desc())
        .offset(start).limit(size)).all()
    ids = [row.id for row in tasks]
    lines: dict[int, list[TaskLine]] = {}
    transit: dict[int, list[TaskTransit]] = {}
    if ids:
        for line in session.scalars(select(TaskLine).where(
                TaskLine.task_id.in_(ids)).order_by(TaskLine.line_no)).all():
            lines.setdefault(line.task_id, []).append(line)
        line_ids = [line.id for rows in lines.values() for line in rows]
        if line_ids:
            for row in session.scalars(select(TaskTransit).where(
                    TaskTransit.task_line_id.in_(line_ids))).all():
                transit.setdefault(row.task_line_id, []).append(row)
    products = {row.id: row for row in session.scalars(select(Product).where(Product.id.in_(
        {line.product_id for rows in lines.values() for line in rows}))).all()} \
        if lines else {}
    location_ids = {line.from_location_id for rows in lines.values() for line in rows} | \
        {line.suggested_location_id for rows in lines.values() for line in rows} | \
        {line.actual_to_location_id for rows in lines.values() for line in rows}
    locations = {row.id: row for row in session.scalars(select(Location).where(
        Location.id.in_(location_ids - {None}))).all()} if location_ids - {None} else {}

    from factoryflow.domain.task import TaskExecution

    receipt_numbers = dict(session.execute(
        select(Receipt.id, Receipt.receipt_no).where(Receipt.id.in_(
            _visible_demands(scope).with_only_columns(PutawayDemand.receipt_id)
            .where(PutawayDemand.id.in_(select(TaskLine.putaway_demand_id)
                                        .where(TaskLine.task_id.in_(ids))))))).all())
    putaway_items = {}
    putaway_ids = [line.identity_id for task in tasks if task.kind == "putaway" for line in lines.get(task.id, [])]
    if putaway_ids:
        for identity, lot, serial, hu in session.execute(
                select(InventoryIdentity, Lot.code, Serial.serial_no, HandlingUnit.code)
                .outerjoin(Lot, and_(Lot.id == InventoryIdentity.lot_id,
                                     Lot.product_id == InventoryIdentity.product_id))
                .outerjoin(Serial, and_(Serial.id == InventoryIdentity.serial_id,
                                        Serial.product_id == InventoryIdentity.product_id))
                .outerjoin(HandlingUnit, and_(HandlingUnit.id == InventoryIdentity.hu_id,
                                              HandlingUnit.owner_id == InventoryIdentity.owner_id,
                                              HandlingUnit.warehouse_id.in_({task.warehouse_id for task in tasks})))
                .where(InventoryIdentity.id.in_(putaway_ids))):
            putaway_items[identity.id] = dict(quality_status=identity.quality_status, lot_code=lot,
                                              serial_no=serial, hu_code=hu)
    picked = {}
    picks = [line.id for task in tasks if task.kind in ("pick", "putaway") for line in lines.get(task.id, [])]
    if picks:
        for item in session.scalars(select(TaskExecution).where(
                TaskExecution.task_line_id.in_(picks), TaskExecution.kind == "confirm"
        ).order_by(TaskExecution.id)):
            picked[item.task_line_id] = item
    from factoryflow.services.transfer_service import _written_off_facts

    rows = []
    for task in tasks:
        actions = []
        states = {item.state for line in lines.get(task.id, []) for item in transit.get(line.id, [])}
        if task.kind != "transfer":
            states.clear()
        if states & {"PENDING", "SHORT"} and task.state in ("exception", "paused", "in_progress", "partially_posted"):
            actions.append("mark_lost")
        if states & {"LOST", "SHORT"}:
            actions.append("write_off_loss")
        if "LOST_WRITTEN_OFF" in states and any(
                Decimal(f["open_qty"]) > 0 and f["loss_command_ref"] for f in _written_off_facts(session, task)):
            actions.append("restore_loss")
        row_lines = []
        for line in lines.get(task.id, []):
            execution = picked.get(line.id)
            difference = line.qty - line.confirmed_qty if task.kind == "pick" and line.confirmed_at else None
            row_lines.append({
                **(putaway_items.get(line.identity_id, {}) if task.kind == "putaway" else {}),
                "pick_difference": str(difference) if difference is not None else None,
                "short_reason": ((execution.short_reason if execution else None) or "unknown") if difference else None,
                "confirmed_by": execution.actor if execution and execution.actor != "system" else None,
                "confirmation_note": execution.note if execution else None,
                "serial_required": bool(task.kind == "pick" and products.get(line.product_id)
                                        and products[line.product_id].serial_controlled),
                "line_no": line.line_no,
                "product_id": line.product_id,
                "sku": products[line.product_id].sku if line.product_id in products else None,
                "name": products[line.product_id].name if line.product_id in products else None,
                "identity_id": line.identity_id,
                "hu_id": line.hu_id,
                "uom": line.uom,
                "qty": str(line.qty),
                "confirmed_qty": str(line.confirmed_qty),
                "posted_qty": str(line.posted_qty),
                "from_location_id": line.from_location_id,
                "from_code": (locations[line.from_location_id].code
                              if line.from_location_id in locations else None),
                "suggested_location_id": line.suggested_location_id,
                "suggested_code": (locations[line.suggested_location_id].code
                                   if line.suggested_location_id in locations else None),
                "actual_to_location_id": line.actual_to_location_id,
                "actual_code": (locations[line.actual_to_location_id].code
                                if line.actual_to_location_id in locations else None),
                "state": line.state,
                "confirmed_at": _time(line.confirmed_at),
                "posted_at": _time(line.posted_at),
                "transit": [{
                    "qty": str(row.qty),
                    "state": row.state,
                    "started_at": _time(row.started_at),
                    "confirmed_at": _time(row.confirmed_at),
                    "close_reason": row.close_reason,
                } for row in transit.get(line.id, [])],
            })
        rows.append({
            "id": task.id,
            "task_no": task.task_no,
            "kind": task.kind,
            "warehouse_id": task.warehouse_id,
            "state": task.state,
            "priority": task.priority,
            "receipt_no": receipt_numbers.get(int(task.source_id))
            if task.kind == "putaway" and (task.source_id or "").isdigit() else None,
            "source_type": task.source_type,
            "source_id": task.source_id,
            "assigned_to": task.assigned_to,
            "device": task.device,
            "note": task.note,
            "created_at": _time(task.created_at),
            "assigned_at": _time(task.assigned_at),
            "started_at": _time(task.started_at),
            "confirmed_at": _time(task.confirmed_at),
            "posted_at": _time(task.posted_at),
            "closed_at": _time(task.closed_at),
            "cancelled_at": _time(task.cancelled_at),
            "cancel_reason": task.cancel_reason,
            "line_count": len(row_lines),
            "confirmed_lines": sum(1 for line in row_lines if line["confirmed_at"]),
            "posted_lines": sum(1 for line in row_lines if line["posted_at"]),
            "loss_actions": actions,
            "lines": row_lines,
        })
    return {"total": int(total), "offset": start, "limit": size, "rows": rows,
            "open_states": list(OPEN_TASK_STATES)}


# --------------------------------------------------------------------------- counting
def count_documents(
    session: Session,
    *,
    scope,
    warehouse_id: int | None = None,
    status: Sequence[str] | None = None,
    search: str | None = None,
    plan_id: int | None = None,
    summary_only: bool = False,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Count plans with their scopes, results, variances and adjustments."""
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    stmt = select(CountPlan)
    if not scope.is_global:
        # A plan is visible only when its **whole** frozen area is: every scope row must resolve an
        # identity in the caller's owners. A partially visible count would misreport what was
        # counted, so it is refused rather than trimmed.
        stmt = stmt.where(*scope.predicates(CountPlan))
    if warehouse_id is not None:
        stmt = stmt.where(CountPlan.warehouse_id == int(warehouse_id))
    if status:
        stmt = stmt.where(CountPlan.state.in_(list(status)))
    if plan_id is not None:
        stmt = stmt.where(CountPlan.id == int(plan_id))
    if search:
        stmt = stmt.where(CountPlan.plan_no.ilike(_like(search), escape="\\"))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    plans = session.scalars(
        stmt.order_by(CountPlan.created_at.desc(), CountPlan.id.desc())
        .offset(start).limit(size)).all()
    ids = [row.id for row in plans]
    scopes: dict[int, list[CountScope]] = {}
    results: dict[int, list[CountResult]] = {}
    variances: dict[int, list[CountVariance]] = {}
    adjustments: dict[int, list[CountAdjustment]] = {}
    items: dict[int, list[object]] = {}
    from factoryflow.domain.counting import CountItem as _CountItem

    totals = {}
    if ids and summary_only:
        # The authorized plan page bounds all aggregates. Never truncate the evidence for
        # a selected plan or derive open counts from a page of variances.
        for model, fields in (
            (CountScope, {"scope_count": None, "open_scope_count": CountScope.state != "released"}),
            (_CountItem, {"item_count": None, "counted_item_count": _CountItem.state == "counted",
                          "pending_item_count": _CountItem.state == "pending"}),
            (CountResult, {"result_count": None}),
            (CountVariance, {"open_variance_count": CountVariance.state.not_in(
                ("closed", "rejected", "superseded"))}),
        ):
            counts = [func.count().filter(cond) if cond is not None else func.count()
                      for cond in fields.values()]
            for key, *values in session.execute(select(model.plan_id, *counts)
                    .where(model.plan_id.in_(ids)).group_by(model.plan_id)):
                totals.setdefault(key, {}).update(zip(fields, values))
    elif ids:

        for row in session.scalars(select(_CountItem).order_by(_CountItem.id).where(
                _CountItem.plan_id.in_(ids))).all():
            items.setdefault(row.plan_id, []).append(row)
        for row in session.scalars(select(CountScope).order_by(CountScope.id).where(
                CountScope.plan_id.in_(ids))).all():
            scopes.setdefault(row.plan_id, []).append(row)
        for row in session.scalars(select(CountResult).order_by(CountResult.id).where(
                CountResult.plan_id.in_(ids))).all():
            results.setdefault(row.plan_id, []).append(row)
        for row in session.scalars(select(CountVariance).order_by(CountVariance.id).where(
                CountVariance.plan_id.in_(ids))).all():
            variances.setdefault(row.plan_id, []).append(row)
        variance_ids = [row.id for rows in variances.values() for row in rows]
        if variance_ids:
            for row in session.scalars(select(CountAdjustment).order_by(CountAdjustment.id).where(
                    CountAdjustment.variance_id.in_(variance_ids))).all():
                adjustments.setdefault(row.variance_id, []).append(row)
    location_ids = {row.location_id for rows in scopes.values() for row in rows}
    locations = {row.id: row for row in session.scalars(select(Location).where(
        Location.id.in_(location_ids))).all()} if location_ids else {}
    owners = {row.id: row for row in session.scalars(select(Owner).where(Owner.id.in_(
        list(scope.owner_ids) if not scope.is_global else [-1]))).all()} \
        if not scope.is_global else {}
    identity_ids = {row.identity_id for collection in (items, scopes, results, variances)
                    for group in collection.values() for row in group if row.identity_id is not None}
    identities, labels = {}, {}
    if identity_ids:
        i = InventoryIdentity
        facts = (select(i, Product.sku, Owner.code, Lot.code, Serial.serial_no, HandlingUnit.code)
                 .join(Product, Product.id == i.product_id).join(Owner, Owner.id == i.owner_id)
                 .outerjoin(Lot, Lot.id == i.lot_id).outerjoin(Serial, Serial.id == i.serial_id)
                 .outerjoin(HandlingUnit, HandlingUnit.id == i.hu_id).where(i.id.in_(identity_ids)))
        if not scope.is_global:
            facts = facts.where(i.owner_id.in_(scope.owner_ids))
        for identity, sku, owner, lot, serial, hu in session.execute(facts):
            identities[identity.id] = identity
            labels[identity.id] = dict(sku=sku, owner=owner, lot=lot, serial=serial, hu=hu,
                                       quality=identity.quality_status)
    visible_owners = None if scope.is_global else set(scope.owner_ids)

    def _visible(identity_id: int | None) -> bool:
        if visible_owners is None:
            return True
        if identity_id is None:
            # an empty-location check carries no owner fact
            return True
        identity = identities.get(identity_id)
        return identity is not None and identity.owner_id in visible_owners

    rows = []
    for plan in plans:
        plan_variances = [row for row in variances.get(plan.id, [])
                          if _visible(row.identity_id)]
        rows.append({
            "id": plan.id,
            "plan_no": plan.plan_no,
            "warehouse_id": plan.warehouse_id,
            "zone_id": plan.zone_id,
            "method": plan.method,
            "state": plan.state,
            "review_threshold": str(plan.review_threshold),
            "note": plan.note,
            "created_at": _time(plan.created_at),
            "closed_at": _time(plan.closed_at),
            "scope_kind": plan.scope_kind,
            "policy": plan.policy,
            "product_id": plan.product_id,
            "sample_size": plan.sample_size,
            "assigned_to": plan.assigned_to,
            "assigned_at": _time(plan.assigned_at),
            "claimed_at": _time(plan.claimed_at),
            "scope_count": len(scopes.get(plan.id, [])),
            "open_scope_count": sum(1 for row in scopes.get(plan.id, [])
                                    if row.state != "released"),
            "result_count": sum(1 for row in results.get(plan.id, [])
                                if _visible(row.identity_id)),
            "item_count": len(items.get(plan.id, [])),
            "counted_item_count": sum(1 for row in items.get(plan.id, [])
                                      if row.state == "counted"),
            "pending_item_count": sum(1 for row in items.get(plan.id, [])
                                      if row.state == "pending"),
            "open_variance_count": sum(row.state not in ("closed", "rejected", "superseded")
                                       for row in plan_variances),
            **totals.get(plan.id, {}),
            "items": [{
                "id": row.id,
                "location_id": row.location_id,
                "location_code": (locations[row.location_id].code
                                  if row.location_id in locations else None),
                "identity_id": row.identity_id,
                "identity": labels.get(row.identity_id),
                "product_id": row.product_id,
                "uom": row.uom,
                "state": row.state,
                "empty_location_check": row.identity_id is None,
            } for row in items.get(plan.id, [])],
            "scopes": [{
                "id": row.id,
                "location_id": row.location_id,
                "location_code": (locations[row.location_id].code
                                  if row.location_id in locations else None),
                "identity_id": row.identity_id,
                "identity": labels.get(row.identity_id),
                "state": row.state,
                "frozen": row.hold_id is not None,
                "released_at": _time(row.released_at),
            } for row in scopes.get(plan.id, [])],
            "results": [{
                "id": row.id,
                "scope_id": row.scope_id,
                "location_id": row.location_id,
                "location_code": (locations[row.location_id].code
                                  if row.location_id in locations else None),
                "identity_id": row.identity_id,
                "identity": labels.get(row.identity_id),
                "round": row.round,
                "book_qty": str(row.book_qty),
                "counted_qty": str(row.counted_qty),
                "uom": row.uom,
                "counted_by": row.counted_by,
                "evidence_ref": row.evidence_ref,
                "state": row.state,
                "created_at": _time(row.created_at),
            } for row in results.get(plan.id, []) if _visible(row.identity_id)],
            "variances": [{
                "id": row.id,
                "location_id": row.location_id,
                "location_code": (locations[row.location_id].code
                                  if row.location_id in locations else None),
                "identity_id": row.identity_id,
                "identity": labels.get(row.identity_id),
                "book_qty": str(row.book_qty),
                "counted_qty": str(row.counted_qty),
                "delta": str(row.delta),
                "uom": row.uom,
                "state": row.state,
                "reason_code": row.reason_code,
                "reviewed_by": row.reviewed_by,
                "reviewed_at": _time(row.reviewed_at),
                "adjustments": [{
                    "id": adj.id,
                    "state": adj.state,
                    "qty_delta": str(adj.qty_delta),
                    "approved_by": adj.approved_by,
                    "command_ref": adj.command_ref,
                    "created_at": _time(adj.created_at),
                    "posted_at": _time(adj.posted_at),
                } for adj in adjustments.get(row.id, [])],
            } for row in plan_variances],
            "owners": sorted({identities[row.identity_id].owner_id
                              for row in plan_variances
                              if row.identity_id in identities
                              and identities[row.identity_id].owner_id in owners}),
        })
    return {"total": int(total), "offset": start, "limit": size, "rows": rows}


# --------------------------------------------------------------------------- returns
def return_documents(
    session: Session,
    *,
    scope,
    warehouse_id: int | None = None,
    status: Sequence[str] | None = None,
    kind: str | None = None,
    search: str | None = None,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Customer returns and reverse documents (supplier return / scrap), paged after scoping."""
    from factoryflow.domain.outbound import Shipment
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    return_stmt = select(ReturnOrder)
    reverse_stmt = select(ReverseDocument)
    if not scope.is_global:
        return_stmt = return_stmt.where(*scope.predicates(ReturnOrder))
        reverse_stmt = reverse_stmt.where(*scope.predicates(ReverseDocument))
    if warehouse_id is not None:
        return_stmt = return_stmt.where(ReturnOrder.warehouse_id == int(warehouse_id))
        reverse_stmt = reverse_stmt.where(
            ReverseDocument.warehouse_id == int(warehouse_id))
    if status:
        return_stmt = return_stmt.where(ReturnOrder.state.in_(list(status)))
        reverse_stmt = reverse_stmt.where(ReverseDocument.state.in_(list(status)))
    if kind:
        reverse_stmt = reverse_stmt.where(ReverseDocument.kind == kind)
    if search:
        pattern = _like(search)
        return_stmt = return_stmt.where(or_(
            ReturnOrder.order_no.ilike(pattern, escape="\\"),
            ReturnOrder.customer_ref.ilike(pattern, escape="\\")))
        reverse_stmt = reverse_stmt.where(ReverseDocument.doc_no.ilike(
            pattern, escape="\\"))

    return_total = session.scalar(
        select(func.count()).select_from(return_stmt.subquery())) or 0
    returns = session.scalars(
        return_stmt.order_by(ReturnOrder.created_at.desc(), ReturnOrder.id.desc())
        .offset(start).limit(size)).all()
    reverse_total = session.scalar(
        select(func.count()).select_from(reverse_stmt.subquery())) or 0
    reverses = session.scalars(
        reverse_stmt.order_by(ReverseDocument.created_at.desc(), ReverseDocument.id.desc())
        .offset(start).limit(size)).all()

    line_map: dict[int, list[ReturnLine]] = {}
    if returns:
        for line in session.scalars(select(ReturnLine).where(
                ReturnLine.order_id.in_([row.id for row in returns]))).all():
            line_map.setdefault(line.order_id, []).append(line)
    reverse_lines: dict[int, list[ReverseLine]] = {}
    if reverses:
        for line in session.scalars(select(ReverseLine).where(
                ReverseLine.document_id.in_([row.id for row in reverses]))).all():
            reverse_lines.setdefault(line.document_id, []).append(line)
    products = {row.id: row for row in session.scalars(select(Product).where(Product.id.in_(
        {line.product_id for rows in line_map.values() for line in rows}))).all()} \
        if line_map else {}

    return {
        "returns": {
            "total": int(return_total), "offset": start, "limit": size,
            "rows": [{
                "id": order.id,
                "order_no": order.order_no,
                "warehouse_id": order.warehouse_id,
                "owner_id": order.owner_id,
                "shipment_no": (session.scalar(select(Shipment.shipment_no).join(
                    OutboundOrder, Shipment.outbound_order_id == OutboundOrder.id).where(
                        Shipment.id == order.shipment_id, Shipment.warehouse_id == order.warehouse_id,
                        OutboundOrder.warehouse_id == order.warehouse_id, OutboundOrder.owner_id == order.owner_id))
                        if order.shipment_id else None),
                "shipment_id": order.shipment_id,
                "customer_ref": order.customer_ref,
                "state": order.state,
                "note": order.note,
                "created_at": _time(order.created_at),
                "closed_at": _time(order.closed_at),
                "expected_by_uom": _by_uom((line.uom, line.expected_qty)
                                           for line in line_map.get(order.id, [])),
                "received_by_uom": _by_uom((line.uom, line.received_qty)
                                           for line in line_map.get(order.id, [])),
                "lines": [{
                    "line_no": line.line_no,
                    "product_id": line.product_id,
                    "sku": products[line.product_id].sku if line.product_id in products else None,
                    "name": products[line.product_id].name
                    if line.product_id in products else None,
                    "shipment_line_id": line.shipment_line_id,
                    "expected_qty": str(line.expected_qty),
                    "received_qty": str(line.received_qty),
                    "uom": line.uom,
                    "state": line.state,
                } for line in line_map.get(order.id, [])],
            } for order in returns],
        },
        "reverse_documents": {
            "total": int(reverse_total), "offset": start, "limit": size,
            "rows": [{
                "id": doc.id,
                "doc_no": doc.doc_no,
                "kind": doc.kind,
                "warehouse_id": doc.warehouse_id,
                "receipt_id": doc.receipt_id,
                "source_ref": doc.source_ref,
                "state": doc.state,
                "reason": doc.reason,
                "approval_grant_id": doc.approval_grant_id,
                "approved_by": doc.approved_by,
                "created_at": _time(doc.created_at),
                "posted_at": _time(doc.posted_at),
                "qty_by_uom": _by_uom((line.uom, line.qty)
                                      for line in reverse_lines.get(doc.id, [])),
                "lines": [{
                    "line_no": line.line_no,
                    "identity_id": line.identity_id,
                    "location_id": line.location_id,
                    "hu_id": line.hu_id,
                    "qty": str(line.qty),
                    "uom": line.uom,
                    "state": line.state,
                } for line in reverse_lines.get(doc.id, [])],
            } for doc in reverses],
        },
    }


# --------------------------------------------------------------------------- movements
def movement_documents(
    session: Session,
    *,
    scope,
    warehouse_id: int | None = None,
    status: Sequence[str] | None = None,
    kind: str | None = None,
    search: str | None = None,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Warehouse movements: transfer orders (including cross-warehouse) and in-transit lines."""
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    stmt = select(TransferOrder)
    if not scope.is_global:
        # `scope.predicates(TransferOrder)` is the same rule `authorize_transfer_order` applies:
        # both warehouses, every line's identity/owner, every location and every handling unit.
        # A movement is one fact, so a caller that can see only one end does not see it at all.
        stmt = stmt.where(*scope.predicates(TransferOrder))
    if warehouse_id is not None:
        stmt = stmt.where(or_(TransferOrder.warehouse_id == int(warehouse_id),
                              TransferOrder.to_warehouse_id == int(warehouse_id)))
    if status:
        stmt = stmt.where(TransferOrder.state.in_(list(status)))
    if kind:
        stmt = stmt.where(TransferOrder.kind == kind)
    if search:
        stmt = stmt.where(TransferOrder.order_no.ilike(_like(search), escape="\\"))

    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    orders = session.scalars(
        stmt.order_by(TransferOrder.created_at.desc(), TransferOrder.id.desc())
        .offset(start).limit(size)).all()
    ids = [row.id for row in orders]
    lines: dict[int, list[TransferLine]] = {}
    variances: dict[int, list[TransferVariance]] = {}
    if ids:
        for line in session.scalars(select(TransferLine).where(
                TransferLine.order_id.in_(ids))).all():
            lines.setdefault(line.order_id, []).append(line)
        for row in session.scalars(select(TransferVariance).where(
                TransferVariance.order_id.in_(ids))).all():
            variances.setdefault(row.order_id, []).append(row)
    products = {row.id: row for row in session.scalars(select(Product).where(Product.id.in_(
        {line.product_id for rows in lines.values() for line in rows}))).all()} \
        if lines else {}
    location_ids = {line.from_location_id for rows in lines.values() for line in rows} | \
        {line.to_location_id for rows in lines.values() for line in rows}
    locations = {row.id: row for row in session.scalars(select(Location).where(
        Location.id.in_(location_ids - {None}))).all()} if location_ids - {None} else {}
    warehouses = {row.id: row for row in session.scalars(select(Warehouse).where(Warehouse.id.in_(
        {row.warehouse_id for row in orders} | {row.to_warehouse_id for row in orders}))).all()} \
        if orders else {}
    task_rows = {}
    if ids:
        for task in session.scalars(select(WarehouseTask).where(
                WarehouseTask.source_type == "transfer_order",
                # `source_id` is a varchar column: comparing it to integers would fail in SQL.
                WarehouseTask.source_id.in_([str(item) for item in ids]))).all():
            from factoryflow.security.authorization import authorize_task
            authorize_task(session, scope, task)
            task_rows.setdefault(int(task.source_id), []).append(task)
    journeys = {}
    if task_rows:
        for transit in session.scalars(select(TaskTransit).join(TaskLine).where(
                TaskTransit.quantity_source == "IN_TRANSIT",
                TaskLine.task_id.in_([t.id for group in task_rows.values() for t in group]))):
            journeys[transit.task_line_id] = transit

    def route(line):
        transit = journeys.get(line.id)
        if not transit:
            return None
        origin = locations.get(line.from_location_id)
        return dict(line_no=line.line_no, sku=products[line.product_id].sku,
            source_code=origin.code if origin else None, uom=line.uom,
            state=transit.state, dispatched=str(line.qty), confirmed=str(line.confirmed_qty),
            posted=str(line.posted_qty), returned=str(transit.qty if transit.state == "RETURNED" else 0),
            remaining=str(transit.qty if transit.state in ("PENDING", "SHORT") else 0),
            evidence=transit.close_reason)

    return {
        "total": int(total), "offset": start, "limit": size,
        "rows": [{
            "id": order.id,
            "order_no": order.order_no,
            "warehouse_id": order.warehouse_id,
            "warehouse_code": (warehouses[order.warehouse_id].code
                               if order.warehouse_id in warehouses else None),
            "to_warehouse_id": order.to_warehouse_id,
            "to_warehouse_code": (warehouses[order.to_warehouse_id].code
                                  if order.to_warehouse_id in warehouses else None),
            "kind": order.kind,
            "state": order.state,
            "reason": order.reason,
            "note": order.note,
            "created_at": _time(order.created_at),
            "closed_at": _time(order.closed_at),
            "qty_by_uom": _by_uom((line.uom, line.qty)
                                  for line in lines.get(order.id, [])),
            "lines": [{
                "line_no": line.line_no,
                "product_id": line.product_id,
                "sku": products[line.product_id].sku if line.product_id in products else None,
                "name": products[line.product_id].name if line.product_id in products else None,
                "identity_id": line.identity_id,
                "hu_id": line.hu_id,
                "qty": str(line.qty),
                "uom": line.uom,
                "from_location_id": line.from_location_id,
                "from_code": (locations[line.from_location_id].code
                              if line.from_location_id in locations else None),
                "to_location_id": line.to_location_id,
                "to_code": (locations[line.to_location_id].code
                            if line.to_location_id in locations else None),
                "state": line.state,
            } for line in lines.get(order.id, [])],
            "variances": [{
                "id": row.id,
                "kind": row.kind,
                "state": row.state,
                "expected_qty": str(row.expected_qty),
                "arrived_qty": str(row.arrived_qty),
                "short_qty": str(row.short_qty),
                "uom": row.uom,
                "reason": row.reason,
                "recorded_at": _time(row.recorded_at),
                "resolved_at": _time(row.resolved_at),
            } for row in variances.get(order.id, [])],
            "tasks": [{
                "id": task.id,
                "task_no": task.task_no,
                "kind": task.kind,
                "state": task.state,
                "assigned_to": task.assigned_to,
                "routes": [row for ln in task.lines if (row := route(ln))],
            } for task in task_rows.get(order.id, [])],
        } for order in orders],
    }


# --------------------------------------------------------------------------- pickers
PICKER_KINDS = ("receiving_dock", "product", "owner", "uom", "lot", "serial", "location", "hu", "document",
                "outbound", "zone")
# Owners, locations, HUs and documents are all scoped before paging: a picker must never become a
# way to enumerate objects outside the caller's authorisation.


def picker_options(
    session: Session,
    *,
    scope,
    kind: str,
    search: str | None = None,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    limit: Any = 20,
    offset: int = 0,
    object_id: int | None = None,
    scan: str | None = None,
) -> dict[str, Any]:
    """Bounded, scope-correct option lists for the business object pickers.

    Pickers must read real server facts: a disabled product, a location in another warehouse or a
    HU belonging to another owner is not an option, and typing a database id is not an interaction.
    """
    if kind not in PICKER_KINDS:
        raise ValidationError(f"unknown picker kind {kind!r}")
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)

    if scan is not None:
        if (kind not in ("location", "product") or not warehouse_id or search or start
                or object_id is not None or not scan or scan != scan.strip()):
            raise ValidationError("请选择仓库，并单独提交库位或物料的完整扫描值。")
        wh = session.get(Warehouse, warehouse_id)
        if not wh or not wh.active:
            raise ValidationError("作业仓库不可用，请重新选择。")
        if owner_id is not None:
            scope.assert_owner(owner_id)

    def candidates(stmt, model, sort):
        if object_id is not None:
            stmt = stmt.where(model.id == object_id)
        return session.scalars(stmt.order_by(sort, model.id).offset(start).limit(size)).all()

    pattern = _like(search) if search else None

    if kind == "product":
        stmt = select(Product).where(Product.active.is_(True))
        if owner_id is not None:
            scope.assert_owner(int(owner_id))
            stmt = stmt.where(Product.owner_id == int(owner_id))
        elif not scope.is_global:
            stmt = stmt.where(Product.owner_id.in_(list(scope.owner_ids)))
        if scan is not None:
            stmt = stmt.where(Product.sku == scan)
        if pattern:
            stmt = stmt.where(or_(Product.sku.ilike(pattern, escape="\\"),
                                  Product.name.ilike(pattern, escape="\\")))
        rows = [{"id": row.id, "code": row.sku, "label": row.name, "uom": row.uom,
                 "owner_id": row.owner_id, "batch_tracked": row.batch_tracked,
                 "product_version": row.version, "serial_policy": row.serial_policy,
                 "inspection_required": row.inspection_required}
                for row in candidates(stmt, Product, Product.sku)]
        return {"kind": kind, "rows": rows}

    if kind == "owner":
        stmt = select(Owner).where(Owner.active.is_(True))
        if not scope.is_global:
            stmt = stmt.where(Owner.id.in_(list(scope.owner_ids)))
        if pattern:
            stmt = stmt.where(or_(Owner.code.ilike(pattern, escape="\\"),
                                  Owner.name.ilike(pattern, escape="\\")))
        rows = [{"id": row.id, "code": row.code, "label": row.name}
                for row in candidates(stmt, Owner, Owner.code)]
        return {"kind": kind, "rows": rows}

    if kind == "zone":
        stmt = select(Zone).where(Zone.active.is_(True))
        if warehouse_id is not None:
            stmt = stmt.where(Zone.warehouse_id == int(warehouse_id))
        elif not scope.is_global:
            stmt = stmt.where(Zone.warehouse_id.in_(list(scope.warehouse_ids)))
        if pattern:
            stmt = stmt.where(or_(Zone.code.ilike(pattern, escape="\\"),
                                  Zone.name.ilike(pattern, escape="\\")))
        rows = [{"id": row.id, "code": row.code, "label": row.name, "warehouse_id": row.warehouse_id}
                for row in candidates(stmt, Zone, Zone.code)]
        return {"kind": kind, "rows": rows}

    if kind == "uom":
        stmt = select(Uom).where(Uom.active.is_(True))
        if pattern:
            stmt = stmt.where(or_(Uom.code.ilike(pattern, escape="\\"),
                                  Uom.name.ilike(pattern, escape="\\")))
        rows = [{"id": row.id, "code": row.code, "label": row.name,
                 "decimals_allowed": row.decimals_allowed}
                for row in candidates(stmt, Uom, Uom.code)]
        return {"kind": kind, "rows": rows}

    if kind == "lot":
        stmt = select(Lot).where(Lot.active.is_(True))
        if owner_id is not None:
            scope.assert_owner(int(owner_id))
            stmt = stmt.where(Lot.product_id.in_(
                select(Product.id).where(Product.owner_id == int(owner_id))))
        elif not scope.is_global:
            # A lot is owned through its product: without this a lot code would leak another
            # owner's production facts.
            stmt = stmt.where(Lot.product_id.in_(
                select(Product.id).where(Product.owner_id.in_(list(scope.owner_ids)))))
        if pattern:
            stmt = stmt.where(Lot.code.ilike(pattern, escape="\\"))
        rows = [{"id": row.id, "code": row.code, "label": row.code,
                 "product_id": row.product_id, "expiry_date": _time(row.expiry_date),
                 "blocked": row.batch_blocked}
                for row in candidates(stmt, Lot, Lot.code)]
        return {"kind": kind, "rows": rows}

    if kind == "serial":
        stmt = select(Serial).where(Serial.active.is_(True))
        if owner_id is not None:
            scope.assert_owner(int(owner_id))
            stmt = stmt.where(Serial.product_id.in_(
                select(Product.id).where(Product.owner_id == int(owner_id))))
        elif not scope.is_global:
            stmt = stmt.where(Serial.product_id.in_(
                select(Product.id).where(Product.owner_id.in_(list(scope.owner_ids)))))
        if pattern:
            stmt = stmt.where(Serial.serial_no.ilike(pattern, escape="\\"))
        rows = [{"id": row.id, "code": row.serial_no, "label": row.serial_no,
                 "product_id": row.product_id}
                for row in candidates(stmt, Serial, Serial.serial_no)]
        return {"kind": kind, "rows": rows}

    if kind in ("location", "receiving_dock"):
        stmt = select(Location).where(Location.active.is_(True))
        if kind == "receiving_dock":
            from factoryflow.services.inbound_service import DOCK_KINDS
            stmt = stmt.where(Location.kind.in_(DOCK_KINDS))
        if not scope.is_global:
            stmt = stmt.where(*scope.predicates(Location))
        if warehouse_id is not None:
            stmt = stmt.where(Location.warehouse_id == int(warehouse_id))
        if pattern:
            stmt = stmt.where(or_(Location.code.ilike(pattern, escape="\\"),
                                  Location.name.ilike(pattern, escape="\\")))
        if scan is not None:
            from factoryflow.services.printing import decode_label
            qualified = scan.startswith("FF1:")
            code = decode_label(wh.code, "location", scan) if qualified else scan
            # Check for ambiguous aliases and return the target from the same snapshot.
            matches = session.scalars(stmt.where(or_(
                Location.code.in_([code, scan]), Location.barcode == scan)).limit(2)).all()
            if len(matches) > 1 or (qualified and matches and matches[0].code != code):
                raise ValidationError("标签与本仓其他库位标识冲突，请核实后再扫。")
        else:
            matches = candidates(stmt, Location, Location.code)
        rows = [{"id": row.id, "code": row.code, "label": row.name,
                 "warehouse_id": row.warehouse_id, "kind": row.kind,
                 "zone_id": row.zone_id, "capacity": None if row.capacity is None
                 else str(row.capacity), "capacity_uom": row.capacity_uom}
                for row in matches]
        return {"kind": kind, "rows": rows}

    if kind == "hu":
        stmt = select(HandlingUnit)
        if not scope.is_global:
            stmt = stmt.where(*scope.predicates(HandlingUnit))
        if warehouse_id is not None:
            stmt = stmt.where(HandlingUnit.warehouse_id == int(warehouse_id))
        if owner_id is not None:
            scope.assert_owner(int(owner_id))
            stmt = stmt.where(HandlingUnit.owner_id == int(owner_id))
        if pattern:
            stmt = stmt.where(HandlingUnit.code.ilike(pattern, escape="\\"))
        rows = [{"id": row.id, "code": row.code, "label": row.code,
                 "hu_type_code": row.hu_type_code, "owner_id": row.owner_id,
                 "warehouse_id": row.warehouse_id, "location_id": row.location_id,
                 "status": row.status, "parent_hu_id": row.parent_hu_id}
                for row in candidates(stmt, HandlingUnit, HandlingUnit.code)]
        return {"kind": kind, "rows": rows}

    # Preserve the two existing picker kinds, always intersecting the current context.
    model = OutboundOrder if kind == "outbound" else InboundOrder
    stmt = select(model)
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(model))
    if warehouse_id is not None:
        stmt = stmt.where(model.warehouse_id == warehouse_id)
    if owner_id is not None:
        scope.assert_owner(owner_id)
        stmt = stmt.where(model.owner_id == owner_id)
    if pattern:
        stmt = stmt.where(model.order_no.ilike(pattern, escape="\\"))
    rows = [{"kind": "outbound_order" if kind == "outbound" else "inbound_order",
             "id": row.id, "code": row.order_no, "label": row.order_no, "state": row.state,
             "warehouse_id": row.warehouse_id, "owner_id": row.owner_id}
            for row in candidates(stmt, model, model.id.desc())]
    return {"kind": kind, "rows": rows}


# --------------------------------------------------------------------------- reports
REPORT_KINDS = ("balance", "ledger", "documents", "tasks", "commands", "approvals", "quality")


def report(
    session: Session,
    *,
    scope,
    kind: str,
    viewer: tuple[str, set[str]] | None = None,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    product_id: int | None = None,
    location_id: int | None = None,
    movement_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    offset: Any = 0,
    limit: Any = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Operational reports over authoritative facts, filtered before paging and aggregation."""
    if kind not in REPORT_KINDS:
        raise ValidationError(f"unknown report kind {kind!r}")
    _scope_warehouse(scope, warehouse_id)
    start, size = _page(offset, limit)
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
    if date_from or date_to:
        try:
            if date_from:
                datetime.fromisoformat(date_from)
            if date_to:
                datetime.fromisoformat(date_to)
        except ValueError as exc:
            raise ValidationError("date_from/date_to must be ISO-8601 datetimes") from exc

    if kind == "balance":
        data = stock_query(
            session, scope=scope, warehouse_id=warehouse_id, owner_id=owner_id,
            location_id=location_id, product_id=product_id, include_empty=True,
            offset=start, limit=size)
        return {"kind": kind, **data}

    if kind == "ledger":
        stmt = select(StockLedger)
        if not scope.is_global:
            stmt = stmt.where(*scope.predicates(StockLedger))
        if warehouse_id is not None:
            stmt = stmt.where(StockLedger.warehouse_id == int(warehouse_id))
        if owner_id is not None:
            scope.assert_owner(int(owner_id))
            stmt = stmt.where(StockLedger.owner_id == int(owner_id))
        if product_id is not None:
            stmt = stmt.where(StockLedger.product_id == int(product_id))
        if location_id is not None:
            stmt = stmt.where(StockLedger.location_id == int(location_id))
        if movement_type:
            stmt = stmt.where(StockLedger.movement_type == movement_type)
        if date_from:
            stmt = stmt.where(StockLedger.at >= datetime.fromisoformat(date_from))
        if date_to:
            stmt = stmt.where(StockLedger.at <= datetime.fromisoformat(date_to))
        total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        page = (stmt.order_by(StockLedger.at.desc(), StockLedger.id.desc())
                .offset(start).limit(size).subquery())
        x = page.c
        named = (select(page, Product.sku, Location.code.label("location_code"), Owner.code.label("owner_code"))
                 .select_from(page).outerjoin(Product, Product.id == x.product_id)
                 .outerjoin(Location, and_(Location.id == x.location_id, Location.warehouse_id == x.warehouse_id))
                 .outerjoin(Owner, Owner.id == x.owner_id).order_by(x.at.desc(), x.id.desc()))
        rows = [{
            "id": row.id,
            "sku": row.sku, "owner_code": row.owner_code, "location_code": row.location_code,
            "at": _time(row.at),
            "warehouse_id": row.warehouse_id,
            "location_id": row.location_id,
            "product_id": row.product_id,
            "identity_id": row.identity_id,
            "hu_id": row.hu_id,
            "owner_id": row.owner_id,
            "qty_change": str(row.qty_change),
            "uom": row.uom,
            "movement_type": row.movement_type,
            "task_ref": row.task_ref,
            "actor": row.actor,
            "note": row.note,
            "command_id": row.command_id,
        } for row in session.execute(named)]
        return {"kind": kind, "total": int(total), "offset": start, "limit": size, "rows": rows}

    if kind == "tasks":
        data = task_centre(session, scope=scope, warehouse_id=warehouse_id,
                           owner_id=owner_id, status=None, search=search, offset=start, limit=size)
        return {"kind": kind, **data}

    if kind == "documents":
        inbound = inbound_documents(session, scope=scope, warehouse_id=warehouse_id,
                                    owner_id=owner_id, search=search,
                                    offset=start, limit=size)
        outbound = outbound_documents(session, scope=scope, warehouse_id=warehouse_id,
                                      owner_id=owner_id, search=search,
                                      offset=start, limit=size)
        orders, receipts = _inbound_filters(scope, warehouse_id, owner_id, search)
        shipments = _outbound_filters(scope, warehouse_id, owner_id, search)

        def headers(stmt, model, category, number):
            return stmt.with_only_columns(literal(category).label("kind"), number.label("order_no"),
                model.id.label("document_id"), model.state, model.warehouse_id, model.owner_id,
                model.created_at, maintain_column_froms=True)

        combined = union_all(headers(orders, InboundOrder, "inbound_order", InboundOrder.order_no),
                             headers(receipts, Receipt, "receipt", Receipt.receipt_no),
                             headers(shipments, OutboundOrder, "outbound_order", OutboundOrder.order_no)).cte()
        c = combined.c
        total = session.scalar(select(func.count()).select_from(combined))
        page = (select(combined, Owner.code.label("owner_code")).join(Owner, Owner.id == c.owner_id)
                .order_by(c.created_at.desc(), c.kind, c.document_id.desc()).offset(start).limit(size))
        rows = [dict(row, created_at=_time(row.created_at)) for row in session.execute(page).mappings()]
        return {"kind": kind, **inbound, "outbound": outbound,
                "total": total, "offset": start, "limit": size, "rows": rows}

    if kind == "commands":
        from factoryflow.domain.posting import PostingCommand

        stmt = select(PostingCommand)
        # A command is visible only when **every** ledger row it produced is visible: `IN (visible
        # rows)` would expose a command that also wrote stock the caller may not see, which is a
        # partial view of one business fact. A command with no ledger rows proves nothing and is
        # therefore not listed.
        # Count instead of negating predicates: "every ledger row is visible" is expressed as
        # "rows the caller may see == rows the command wrote", reusing exactly the predicates the
        # ledger report uses.
        visible = [] if scope.is_global else scope.predicates(StockLedger)
        if warehouse_id is not None:
            visible.append(StockLedger.warehouse_id == int(warehouse_id))
        if owner_id is not None:
            visible.append(StockLedger.owner_id == int(owner_id))
        all_rows = (select(func.count(StockLedger.id))
                    .where(StockLedger.command_id == PostingCommand.id)
                    .correlate(PostingCommand).scalar_subquery())
        seen_rows = (select(func.count(StockLedger.id))
                     .where(StockLedger.command_id == PostingCommand.id, *visible)
                     .correlate(PostingCommand).scalar_subquery())
        stmt = stmt.where(all_rows > 0, all_rows == seen_rows)
        total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = [{
            "id": row.id,
            "command_ref": row.command_ref,
            "compensates_command_id": row.compensates_command_id,
            "approval_ref": row.approval_ref,
            "created_at": _time(row.created_at),
        } for row in session.scalars(
            stmt.order_by(PostingCommand.id.desc()).offset(start).limit(size)).all()]
        return {"kind": kind, "total": int(total), "offset": start, "limit": size, "rows": rows}

    if kind == "approvals":
        from factoryflow.approvals import ApprovalRequest

        from factoryflow.approvals import IDENTITY_REVIEW
        stmt = select(ApprovalRequest).where(ApprovalRequest.capability_id != IDENTITY_REVIEW)
        from sqlalchemy.dialects.postgresql import JSONB

        if viewer is not None:
            principal, grants = viewer
            participant = or_(ApprovalRequest.requested_by == principal, ApprovalRequest.decided_by == principal,
                              ApprovalRequest.approved_for == principal, ApprovalRequest.requester_delegator == principal)
            if "admin.identity" not in grants:
                if {"approval.read", "approval.decide"} <= grants:
                    participant = or_(participant, and_(
                        ApprovalRequest.status.in_(("requested", "approved")),
                        ApprovalRequest.requested_by != principal,
                        ApprovalRequest.requester_delegator.is_distinct_from(principal)))
                stmt = stmt.where(participant)
        for proof, single, allowed, requested in (
            (ApprovalRequest.warehouse_ids, ApprovalRequest.warehouse_id, scope.warehouse_ids, warehouse_id),
            (ApprovalRequest.owner_ids, ApprovalRequest.owner_id, scope.owner_ids, owner_id),
        ):
            if not scope.is_global or requested is not None:
                ids = [int(requested)] if requested is not None else sorted(allowed)
                proven = proof.cast(JSONB)
                verified = and_(func.jsonb_typeof(proven) == "array", proven != [], proven.contained_by(ids))
                # 旧内部范围查询的单值证明。能力网关始终传入调用人，要求完整的资源数组。
                if viewer is None:
                    verified = or_(verified, and_(or_(proof.is_(None), func.jsonb_typeof(proven) == "null"),
                                                   single.in_(ids)))
                stmt = stmt.where(verified)
        from factoryflow.approvals.authorization import task_visibility

        stmt = stmt.where(task_visibility(ApprovalRequest, scope, warehouse_id))
        now = session.scalar(select(func.clock_timestamp()))
        total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = [{
            "id": row.id,
            "approval_id": row.approval_id,
            "capability_id": row.capability_id,
            "status": "expired" if row.status == "approved" and row.expires_at and row.expires_at <= now else row.status,
            "requested_by": row.requested_by,
            "requested_at": _time(row.requested_at),
            "decided_by": row.decided_by,
            "decided_at": _time(row.decided_at),
            "consumed_at": _time(row.consumed_at),
            "warehouse_id": row.warehouse_id,
            "owner_id": row.owner_id,
        } for row in session.scalars(
            stmt.order_by(ApprovalRequest.id.desc()).offset(start).limit(size)).all()]
        return {"kind": kind, "total": int(total), "offset": start, "limit": size, "rows": rows}

    # quality: the quality-status transitions that actually happened
    from factoryflow.domain.masterdata import QualityTransition

    stmt = (select(QualityTransition, Product.sku, Owner.code, Location.code,
                   Lot.code, Serial.serial_no, HandlingUnit.code)
            .join(InventoryIdentity, and_(InventoryIdentity.id == QualityTransition.from_identity_id,
                                          InventoryIdentity.owner_id == QualityTransition.owner_id,
                                          InventoryIdentity.product_id == QualityTransition.product_id))
            .outerjoin(Lot, and_(Lot.id == InventoryIdentity.lot_id, Lot.product_id == InventoryIdentity.product_id))
            .outerjoin(Serial, and_(Serial.id == InventoryIdentity.serial_id,
                                    Serial.product_id == InventoryIdentity.product_id))
            .outerjoin(HandlingUnit, and_(HandlingUnit.id == InventoryIdentity.hu_id,
                                         HandlingUnit.owner_id == QualityTransition.owner_id,
                                         HandlingUnit.warehouse_id == QualityTransition.warehouse_id))
            .join(Product, Product.id == QualityTransition.product_id)
            .join(Owner, Owner.id == QualityTransition.owner_id)
            .join(Location, and_(Location.id == QualityTransition.location_id,
                                 Location.warehouse_id == QualityTransition.warehouse_id)))
    if location_id is not None:
        stmt = stmt.where(QualityTransition.location_id == int(location_id))
    if not scope.is_global:
        stmt = stmt.where(QualityTransition.warehouse_id.in_(list(scope.warehouse_ids)),
                          QualityTransition.owner_id.in_(list(scope.owner_ids)))
    if warehouse_id is not None:
        stmt = stmt.where(QualityTransition.warehouse_id == int(warehouse_id))
    if owner_id is not None:
        scope.assert_owner(int(owner_id))
        stmt = stmt.where(QualityTransition.owner_id == int(owner_id))
    if product_id is not None:
        stmt = stmt.where(QualityTransition.product_id == int(product_id))
    if date_from:
        stmt = stmt.where(QualityTransition.created_at >= datetime.fromisoformat(date_from))
    if date_to:
        stmt = stmt.where(QualityTransition.created_at <= datetime.fromisoformat(date_to))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = [{
        "id": row.id,
        "warehouse_id": row.warehouse_id,
        "owner_id": row.owner_id,
        "product_id": row.product_id,
        "location_id": row.location_id,
        "sku": sku, "owner_code": owner_code, "location_code": location_code,
        "lot_code": lot, "serial_no": serial, "hu_code": hu,
        "inspection": row.inspection,
        "from_status": row.from_status,
        "to_status": row.to_status,
        "qty": str(row.qty),
        "uom": row.uom,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "approval_id": row.approval_id,
        "reason": row.reason,
        "actor": row.actor,
        "created_at": _time(row.created_at),
    } for row, sku, owner_code, location_code, lot, serial, hu in session.execute(
        stmt.order_by(QualityTransition.id.desc()).offset(start).limit(size)).all()]
    return {"kind": kind, "total": int(total), "offset": start, "limit": size, "rows": rows}
