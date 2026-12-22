"""统一供料测算。按物料基本单位分别计算，计划量不进入余额或当前齐套。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.inbound import ArrivalNotice, ArrivalPlanLine, InboundLine, InboundOrder
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import OUTBOUND_TERMINAL, OutboundLine, OutboundOrder
from factoryflow.domain.production import ProductionEvent, ProductionLine, ProductionOrder
from factoryflow.services import production_progress as progress
from factoryflow.errors import ConflictError
from factoryflow.services import document_review_service as review
from factoryflow.services import fulfilment_service, inventory_service, production_service, shelf_life
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services import production_reservation as reserved
from factoryflow.domain.reservation import ReservationAllocation as Piece
from factoryflow.domain.models import Location


def _supply(session, wh, owner, line, required_at, now, sources=None):
    orders = (select(InboundLine.id, InboundOrder.order_no, InboundLine.line_no, (InboundLine.expected_qty - InboundLine.received_qty).label("open"))
              .join(InboundOrder).where(
                  InboundOrder.warehouse_id == wh, InboundOrder.owner_id == owner,
                  InboundOrder.state.in_(("open", "partially_received")), InboundLine.state.in_(("open", "partial")),
                  InboundLine.product_id == line.product_id, InboundLine.uom == line.uom,
                  InboundLine.expected_qty > InboundLine.received_qty))
    details = {key: (number, index, qty) for key, number, index, qty in session.execute(orders)}
    remaining = {key: entry[2] for key, entry in details.items()}
    scheduled = D(0)
    expected = D(0)
    delayed = later = D(0)
    if remaining:
        plans = session.execute(select(ArrivalPlanLine.inbound_line_id, ArrivalNotice.state,
                                       ArrivalPlanLine.qty, ArrivalNotice.expected_at, ArrivalNotice.notice_no)
            .join(ArrivalNotice, ArrivalNotice.id == ArrivalPlanLine.notice_id)
            .join(InboundLine, InboundLine.id == ArrivalPlanLine.inbound_line_id)
            .where(InboundLine.order_id == ArrivalNotice.order_id, ArrivalPlanLine.inbound_line_id.in_(remaining),
                   ArrivalNotice.state.in_(("expected", "scheduled")))
            .order_by(ArrivalNotice.expected_at, ArrivalNotice.id))
        for key, state, qty, at, ref in plans:
            take = min(qty, remaining[key])
            if sources is not None and take:
                number, index, _ = details[key]
                sources.append(dict(kind="delayed" if at < now else state, number=number, line=index,
                                    notice=ref, at=at, qty=take))
            remaining[key] -= take
            if at < now:
                delayed += take
            elif at > required_at:
                later += take
            elif state == "scheduled":
                scheduled += take
            else:
                expected += take
    if sources is not None:
        for key, qty in remaining.items():
            if qty:
                number, index, _ = details[key]
                sources.append(dict(kind="unknown", number=number, line=index, at=None, qty=qty))
    return {"scheduled": str(scheduled), "expected": str(expected), "delayed": str(delayed),
            "later_or_unknown": str(sum(remaining.values(), later))}


def _demand(session, stmt, sources, kind):
    if sources is None:
        rows = stmt.subquery()
        return session.scalar(select(func.coalesce(func.sum(rows.c.needed), 0)))
    total = D(0)
    for number, index, at, priority, state, needed, held in session.execute(stmt):
        if needed or held:
            sources.append(dict(kind=kind, number=number, line=index, at=at,
                                priority=priority, state=state, qty=needed, held=held))
            total += needed
    return total


def _sales(session, wh, owner, line, sources=None):
    # 已预占部分已从可分配量扣除，只有剩余未占用部分参与争用。
    claims = fulfilment_service._claims().where(OutboundOrder.warehouse_id == wh,
        OutboundOrder.owner_id == owner, OutboundLine.product_id == line.product_id).subquery()
    booked = (select(claims.c.line_id, func.sum(claims.c.remaining).label("qty"))
              .group_by(claims.c.line_id).subquery())
    open_qty = OutboundLine.qty - OutboundLine.shipped_qty - OutboundLine.waived_qty
    held = func.coalesce(booked.c.qty, 0)
    stmt = (select(OutboundOrder.order_no, OutboundLine.line_no, OutboundOrder.promised_at,
                   OutboundOrder.priority, OutboundOrder.state,
                   func.greatest(0, open_qty - held).label("needed"), held)
        .select_from(OutboundLine).join(OutboundOrder, OutboundOrder.id == OutboundLine.order_id)
        .outerjoin(booked, booked.c.line_id == OutboundLine.id)
        .where(OutboundOrder.warehouse_id == wh, OutboundOrder.owner_id == owner,
               OutboundOrder.state.not_in(OUTBOUND_TERMINAL), OutboundLine.state != "cancelled",
               OutboundLine.product_id == line.product_id, OutboundLine.uom == line.uom))
    return _demand(session, stmt, sources, "sales")


def _production(session, wh, owner, line, current, sources=None):
    issued = (select(ProductionEvent.line_id, func.sum(ProductionEvent.issued_qty).label("qty"))
              .where(ProductionEvent.warehouse_id == wh, ProductionEvent.owner_id == owner)
              .group_by(ProductionEvent.line_id).subquery())
    pieces = reserved.claims(wh, owner).where(
        ProductionLine.product_id == line.product_id, InventoryIdentity.product_id == line.product_id,
        InventoryIdentity.owner_id == owner, InventoryIdentity.uom == line.uom, Location.warehouse_id == wh
    ).with_only_columns(ProductionLine.id.label("line_id"),
                        func.sum(Piece.qty - Piece.fulfilled_qty).label("held")).group_by(ProductionLine.id).subquery()
    held = func.coalesce(pieces.c.held, 0)
    stmt = (select(ProductionOrder.order_no, ProductionLine.line_no, ProductionOrder.required_at,
                   ProductionOrder.priority, ProductionOrder.state,
                   func.greatest(0, ProductionLine.qty - func.coalesce(issued.c.qty, 0) - held).label("needed"),
                   held)
            .select_from(ProductionLine).join(ProductionOrder, ProductionOrder.id == ProductionLine.order_id)
            .outerjoin(issued, issued.c.line_id == ProductionLine.id)
            .outerjoin(pieces, pieces.c.line_id == ProductionLine.id).where(ProductionOrder.warehouse_id == wh, ProductionOrder.owner_id == owner,
                ProductionOrder.state == "released", ~progress.stop_exists(ProductionOrder.id),
                ProductionLine.product_id == line.product_id,
                ProductionLine.uom == line.uom))
    if current is not None:
        stmt = stmt.where(ProductionOrder.id != current)
    return _demand(session, stmt, sources, "production")


def _analyse(session, scope, wh, owner, line, required_at, current, now, sources=None):
    product = production_service.product_for(session, owner, line.product_id)
    if line.uom != product.uom:
        raise ConflictError("物料单位已变化，请核实需求及库存。")
    candidates = inventory_service.candidates(session, warehouse_id=wh, owner_id=owner,
                                               product_id=line.product_id, qty=D("Infinity"))
    stock = D(0)
    expiring = D(0)
    for item in candidates:
        identity = session.get(InventoryIdentity, item.identity_id)
        if identity.uom != line.uom:
            continue
        stock += item.allocatable
        if shelf_life.for_identity(session, identity, wh, promised_at=required_at):
            expiring += item.allocatable
    sales = _sales(session, wh, owner, line, sources)
    production = _production(session, wh, owner, line, current, sources)
    need = sales + production
    valid = stock - expiring
    left = max(D(0), valid - need)
    valid_claim, invalid, positions = (reserved.inspect_line(session, scope, current, line, wh, owner)
                                       if current is not None else (D(0), D(0), []))
    issued = progress.issued(session, line) if current is not None else D(0)
    outstanding = line.qty - issued - valid_claim - invalid
    gap = max(D(0), outstanding - left) + invalid
    return {"sku": product.sku, "product_id": product.id, "uom": line.uom, "qty": str(line.qty),
            "issued": str(issued), "covered": str(valid_claim), "blocked_claim": str(invalid), "positions": positions,
            "available": str(stock), "expires_before_need": str(expiring), "sales": str(sales),
            "production": str(production), "remaining": str(left), "gap": str(gap),
            "prior_gap": str(max(D(0), need - valid)),
            "at_risk_if_prioritised": str(min(need, valid) - min(need, max(D(0), valid - outstanding))),
            **_supply(session, wh, owner, line, required_at, now, sources)}


def analyse(session, scope, data):
    current = data.get("order_id")
    if current is None:
        wh, owner = data["warehouse_id"], data["owner_id"]
        review._scope(scope, wh, owner)
    else:
        order = review._document(session, scope, "production", current)
        wh, owner = order.warehouse_id, order.owner_id
    acquire_scope_lock(session, wh)
    session.expire_all()
    if current is None:
        required_at = production_service.demand_time(data["required_at"])
        lines = list(production_service.check_lines(session, owner, data["lines"]))
    else:
        order = review._document(session, scope, "production", current)
        if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, data["version"]):
            raise ConflictError("工单版本发生变化，请重新查询。")
        if order.state not in ("draft", "released") or progress.stopped(session, order.id):
            raise ConflictError("该工单已停供或结束，请从结单明细核对。")
        required_at, lines = order.required_at, order.lines
    now = session.scalar(select(func.clock_timestamp()))
    rows = [_analyse(session, scope, wh, owner, line, required_at, current, now) for line in lines]
    return {"rows": rows, "as_of": now.isoformat(), "required_at": required_at.isoformat(),
            "ready": bool(rows) and all(D(row["gap"]) == 0 for row in rows)}
