"""分时供需测算。沿用工单齐套服务，分开在手、承诺、计划和临时需求。"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal as D

from sqlalchemy import func, or_, select

from factoryflow.domain.inbound import ArrivalNotice, InboundOrder, Receipt, ReceiptLine
from factoryflow.domain.masterdata import Zone
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
from factoryflow.domain.production import ProductionEvent, ProductionLine
from factoryflow.domain.task import TaskLine
from factoryflow.domain.transfer import TransferLine, TransferOrder
from factoryflow.errors import ValidationError
from factoryflow.services import material_coverage, production_service
from factoryflow.services.locks import acquire_scope_lock


def _ratio(n, d):
    return str(round(D(n) / D(d), 2)) if d else None


def _history(db, wh, owner, line, now, free):
    e, l = ProductionEvent, ProductionLine
    used, events = db.execute(select(func.sum(e.qty), func.count(e.id)).join(l, l.id == e.line_id)
        .where(e.owner_id == owner, e.warehouse_id == wh, e.action == "consume",
               l.product_id == line.product_id, l.uom == line.uom, e.at >= now - timedelta(days=30),
               e.at < now)).one()
    r, n, order = Receipt, ArrivalNotice, InboundOrder
    cycle = func.extract("epoch", r.arrived_at - order.created_at)
    deviation = func.extract("epoch", r.arrived_at - n.initial_expected_at)
    days, count, delay, linked = db.execute(select(func.avg(cycle), func.count(r.id),
        func.avg(deviation), func.count(n.id)).select_from(r)
        .join(order, order.id == r.inbound_order_id)
        .outerjoin(n, (n.receipt_id == r.id) & (n.order_id == order.id))
        .where(r.warehouse_id == wh, r.owner_id == owner, order.warehouse_id == wh, order.owner_id == owner,
               r.kind == "supplier", order.kind == "supplier", r.arrived_at >= order.created_at,
               r.arrived_at < now, r.arrived_at >= now - timedelta(days=90),
               r.id.in_(select(ReceiptLine.receipt_id).where(ReceiptLine.product_id == line.product_id,
                       ReceiptLine.uom == line.uom, ReceiptLine.arrived_qty > 0)))).one()
    return dict(consumed=str(used) if events else None, consumption_events=events,
                coverage_days=_ratio(free * 30, used), receipts=count, notices=linked,
                lead_days=_ratio(days, 86400) if count else None,
                deviation_hours=_ratio(delay, 3600) if linked else None)


def _stock(db, wh, owner, line):
    b, i = StockBalance, InventoryIdentity
    travelling = func.coalesce(or_(Zone.kind == "in_transit", Location.kind == "in_transit"), False)
    physical, transit, reserved, frozen, inspection = db.execute(select(
        func.sum(b.on_hand).filter(~travelling), func.sum(b.on_hand).filter(travelling),
        func.sum(b.reserved), func.sum(b.held),
        func.sum(b.on_hand).filter(i.quality_status == "QUARANTINE"))
        .select_from(b).join(i, b.identity_id == i.id).join(Location, Location.id == b.location_id)
        .outerjoin(Zone, (Zone.id == Location.zone_id) & (Zone.warehouse_id == wh))
        .where(b.warehouse_id == wh, Location.warehouse_id == wh, b.product_id == line.product_id,
               i.product_id == line.product_id, i.uom == line.uom, b.uom == line.uom, i.owner_id == owner)).one()
    return dict(physical=str(physical or 0), transit=str(transit or 0), reserved=str(reserved or 0),
                frozen=str(frozen or 0), inspection=str(inspection or 0))


def _transfers(db, scope, wh, owner, line):
    # 不从在途量再次扣减，未起运的搬运需求可能携有原单占用，也不作为额外承诺。
    order, item, i = TransferOrder, TransferLine, InventoryIdentity
    visible = select(order.id).where(order.kind == "cross_warehouse",
        order.state.in_(("open", "in_progress")),
        or_(order.warehouse_id == wh, order.to_warehouse_id == wh))
    if not scope.is_global:
        visible = visible.where(*scope.predicates(order))
    posted = select(func.sum(TaskLine.posted_qty)).where(TaskLine.transfer_line_id == item.id).scalar_subquery()
    stmt = (select(order.order_no, item.line_no, order.warehouse_id, item.qty, func.coalesce(posted, 0))
        .select_from(order).join(item, item.order_id == order.id).join(i, item.identity_id == i.id)
        .where(order.id.in_(visible), item.state.in_(("open", "in_progress")), i.owner_id == owner,
               i.product_id == line.product_id, item.product_id == line.product_id,
               item.uom == line.uom, i.uom == line.uom))
    return [dict(kind="transfer_out" if source == wh else "transfer_in", number=number, line=index,
                 qty=qty - done, at=None) for number, index, source, qty, done in db.execute(stmt) if qty > done]


def _curve(row, sources, now, due, safety):
    # 计划视图仅在需用时刻内推演。无日期或过期的需求保守前置，过期供应不兑现。
    points = defaultdict(lambda: defaultdict(D))
    points[now]
    points[due]["scenario"] = D(row["qty"])
    for source in sources:
        at, kind = source["at"], source["kind"]
        if kind in ("sales", "production", "scheduled", "expected") and (not at or at <= due):
            points[max(now, at or now)][kind] += source["qty"]
    base = D(row["available"]) - D(row["expires_before_need"])
    scenario = base
    first_gap = first_low = None
    forecast = D(0)
    curve = []
    for at, event in sorted(points.items()):
        change = event["scheduled"] - event["sales"] - event["production"]
        base += change
        scenario += change - event["scenario"]
        forecast += event["expected"]
        stamp = at.isoformat()
        if scenario < 0 and first_gap is None:
            first_gap = stamp
        if safety is not None and scenario <= safety and first_low is None:
            first_low = stamp
        curve.append(dict(at=stamp, original=str(base), projected=str(scenario),
                          with_forecast=str(scenario + forecast), **{k: str(v) for k, v in event.items()}))
    need = D(row["gap"]) + D(row["prior_gap"])
    gap = max(D(0), need - D(row["scheduled"]))
    sufficient = None
    for at, event in sorted(points.items()):
        need -= event["scheduled"]
        if need <= 0:
            sufficient = at.isoformat()
            break
    return dict(curve=curve, sufficient_at=sufficient, shortage_at=first_gap, safety_at=first_low,
                safety=str(safety) if safety is not None else None, protected_gap=str(min(gap, D(row["qty"]))))


def _source(source):
    return {key: (value.isoformat() if key == "at" and value else
                  str(value) if isinstance(value, D) else value) for key, value in source.items()}


def simulate(db, scope, data):
    wh, owner = data["warehouse_id"], data["owner_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    due = production_service.demand_time(data["required_at"])
    acquire_scope_lock(db, wh)
    db.expire_all()
    now = db.scalar(select(func.clock_timestamp()))
    if due <= now:
        raise ValidationError("请指定将来的需求时刻。")
    items = data["lines"]
    if data["kind"] == "customer":
        items = [data["finished"], *items]
    rows = []
    for index, line in enumerate(production_service.check_lines(db, owner, items)):
        sources = []
        row = material_coverage._analyse(db, scope, wh, owner, line, due, None, now, sources)
        row.update(_stock(db, wh, owner, line))
        row.update(_history(db, wh, owner, line, now, D(row["remaining"])))
        threshold = items[index].get("safety")
        row.update(_curve(row, sources, now, due, None if threshold is None else D(threshold)))
        sources.extend(_transfers(db, scope, wh, owner, line))
        sources.sort(key=lambda s: (s["at"] or now, s["kind"], s["number"], s["line"]))
        row["sources"] = [_source(source) for source in sources]
        rows.append(row)
    materials = rows[1:] if data["kind"] == "customer" else rows
    ready_dates = [r["sufficient_at"] for r in materials]
    return dict(estimated_material_at=max(ready_dates) if ready_dates and all(ready_dates) else None,
                as_of=now.isoformat(), required_at=due.isoformat(), rows=rows, kind=data["kind"],
                materials_ready=all(D(r["gap"]) == 0 for r in materials) if materials else None,
                delivery_at=None)
