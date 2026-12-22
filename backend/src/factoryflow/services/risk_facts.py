"""工作台、预警创建和复查共用的触发条件，不以客户端计数作依据。"""
from datetime import timedelta
from decimal import Decimal as D

from sqlalchemy import func, select, text

from factoryflow.domain.inbound import ArrivalNotice, InboundOrder
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.production import ProductionOrder
from factoryflow.errors import ConflictError
from factoryflow.security.authorization import DataScope
from factoryflow.services import (
    designer_service, fulfilment_service, inventory_service, material_coverage, metric_facts,
    overview_service, production_progress, production_service, shelf_life, stock_health,
)

STOCK = ("stock.read",)
PRODUCT = {"short", "surplus"}
# 来源读权、建议阈值和阈值单位。数量比较必须指定单物料。
CATALOG = {
    "expiry": (STOCK, 30, "天"), "quarantine": (STOCK, 24, "小时"), "idle": (STOCK, 90, "天"),
    "short": (STOCK, 1, "基本单位"), "surplus": (STOCK, 100, "基本单位"),
    "capacity": (("designer.read",), 90, "%"),
    "late": (("outbound.read",), 0, "小时"), "held": (("outbound.read",), 72, "小时"),
    "readiness": (("outbound.read", "production.read", "stock.read"), 0, "固定"),
    "unallocated": (("outbound.read",), 0, "固定"),
    "delay": (("inbound.read",), 0, "小时"),
    "production": (("production.read", "stock.read", "inbound.read", "outbound.read"), 0, "固定"),
    "tasks": (("task.read",), 24, "小时"),
    "accuracy": (("count.read",), 0, "固定"),
    **{"exchange_" + kind: (("integration.read", read), 1, "小时")
       for kind, read in (("production", "production.read"), ("supply", "inbound.read"),
                          ("snapshot", "stock.read"), ("device", "task.read"))},
    "loss": (("stock.read", "incident.read"), 24, "小时"),
}


def _hit(key, reference, reason, *, sku=None, since=None, person=None):
    return {"source": str(key), "reference": reference, "basis": reason, "sku": sku,
            "since": since.isoformat() if since else None, "person": person}


def _stock(db, scope, wh, owner, kind, threshold, now):
    day = shelf_life.business_day(db, wh)
    entries = {}
    if kind != "expiry":
        ages = inventory_service.continuous_entry(select(StockBalance).where(*scope.predicates(StockBalance)))
        entries = dict(db.execute(select(ages.c.key, ages.c.entered_at)).all())
    for r in db.execute(text(stock_health.CURRENT), dict(warehouse_id=wh, owner_id=owner, today=day)).mappings():
        since = entries.get(r.id)
        if kind == "expiry":
            if r.remaining is None or r.remaining > threshold:
                continue
            label = f"有效期 {r.expires}，" + ("已过期" if r.remaining < 0 else f"剩余 {r.remaining} 天")
        else:
            if kind == "quarantine" and r.quality != "QUARANTINE":
                continue
            if since is None:
                raise ConflictError("当前库存连续占位起点无法证明，不能据此解除风险。")
            if since > now - timedelta(hours=int(threshold) * (24 if kind == "idle" else 1)):
                continue
            label = "待检积压" if kind == "quarantine" else "连续占位，核查呆滞"
        identity = " / ".join(x for x in (r.location, r.lot, r.serial, r.hu) if x)
        yield _hit(r.id, identity, f"{label}，在手 {r.on_hand} {r.uom}", sku=r.sku, since=since)


def _sales(db, scope, wh, owner, kind, threshold):
    body = dict(warehouse_id=wh, owner_id=owner, limit=None)
    if kind == "held":
        body["held_hours"] = int(threshold)
    if kind == "late":
        body["view"] = "late"
    from datetime import datetime
    result = fulfilment_service.analyse(db, scope, body)
    for r in result["rows"]:
        if r["state"] in ("draft", "cancelled") or not r["live"]:
            continue
        since = None
        if kind == "held":
            since = datetime.fromisoformat(r["held_since"])
            label = f'持续占用 {r["reserved"]}，已拣未发 {r["staged"]}'
        elif kind == "late":
            since = datetime.fromisoformat(r["promised_at"])
            if since + timedelta(hours=int(threshold)) > datetime.fromisoformat(result["as_of"]):
                continue
            label = f'已超过承诺，待发 {r["remaining"]}'
        else:
            if D(r["unallocated"]) <= 0:
                continue
            label = f'未分配 {r["unallocated"]}'
        yield _hit(f'{r["order_id"]}-{r["line_no"]}', f'{r["order_no"]} 第 {r["line_no"]} 行',
                   f'{label} {r["uom"]}', sku=r["sku"], since=since, person=r["responsible"])


def evaluate(db, wh, owner, kind, threshold, product, now):
    """先固定单仓单货主，再整单取数。缺失关键依据时整次检查失败。"""
    scope = DataScope(frozenset({wh}), frozenset({owner}))
    if kind in ("expiry", "idle", "quarantine"):
        yield from _stock(db, scope, wh, owner, kind, threshold, now)
    elif kind in PRODUCT:
        p = production_service.product_for(db, owner, product)
        if kind == "short":
            candidates = inventory_service.candidates(db, warehouse_id=wh, product_id=p.id,
                                                        owner_id=owner, qty=D("Infinity"))
            qty = sum((r.allocatable for r in candidates), D(0))
            if qty < threshold:
                yield _hit(p.id, p.sku, f"可分配 {qty}，低于安全量 {threshold} {p.uom}", sku=p.sku)
        else:
            b, i = StockBalance, InventoryIdentity
            qty = db.scalar(select(func.sum(b.on_hand)).join(i, i.id == b.identity_id).where(
                b.warehouse_id == wh, b.product_id == p.id, b.uom == p.uom, i.owner_id == owner)) or D(0)
            if qty > threshold:
                yield _hit(p.id, p.sku, f"在手 {qty}，超过上限 {threshold} {p.uom}", sku=p.sku)
    elif kind == "capacity":
        offset = 0
        while True:
            page = designer_service.occupancy(db, scope=scope, warehouse_id=wh, owner_id=owner,
                                               offset=offset, limit=1000)
            for r in page["rows"]:
                used = r["visible_capacity_usage_pct"]
                if used is not None and D(used) >= threshold:
                    yield _hit(r["id"], r["code"], f"本货主可见容量使用率 {used}%")
            offset += len(page["rows"])
            if offset >= page["total"]:
                break
            if not page["rows"]:
                raise ConflictError("库位范围变化，请重新检查。")
    elif kind == "readiness":
        from factoryflow.services.sales_readiness import risks
        for key, number, index, sku, reason in risks(db, scope, wh, owner, now):
            yield _hit(key, f"{number} 第 {index} 行", reason, sku=sku) | dict(order_no=number)
    elif kind in ("late", "held", "unallocated"):
        yield from _sales(db, scope, wh, owner, kind, threshold)
    elif kind == "production":
        orders = select(ProductionOrder).where(ProductionOrder.warehouse_id == wh,
            ProductionOrder.owner_id == owner, ProductionOrder.state == "released",
            ~production_progress.stop_exists(ProductionOrder.id))
        for order in db.scalars(orders):
            for line in order.lines:
                r = material_coverage._analyse(db, scope, wh, owner, line, order.required_at, order.id, now)
                if D(r["gap"]) > 0:
                    yield _hit(line.id, f"{order.order_no} 第 {line.line_no} 行",
                               f'缺口 {r["gap"]} {line.uom}，合格占用 {r["covered"]}', sku=r["sku"],
                               since=order.required_at, person=order.responsible)
    elif kind.startswith("exchange_"):
        from factoryflow.domain.integration import Inbox, Outbox, Route
        from factoryflow.identity import AppPrincipal
        cutoff = now - timedelta(hours=int(threshold))
        attention = select(Outbox.id).where(Outbox.request_id == Inbox.id,
            (Outbox.comparison.in_(("different", "review"))) |
            (Outbox.confirmed_at.is_(None) & (Outbox.created_at <= cutoff))).exists()
        pending = Inbox.state.in_(("waiting", "failed", "disputed")) | (
            (Inbox.state == "received") & (Inbox.received_at <= cutoff))
        stmt = (select(Inbox, AppPrincipal.code, attention).join(Route, Route.id == Inbox.route_id)
                .join(AppPrincipal, AppPrincipal.id == Route.peer_id)
                .where(Route.owner_id == owner, Route.warehouse_id == wh, Route.kind == kind[9:],
                       pending | attention))
        for item, peer, event in db.execute(stmt):
            reasons = {"failed": "执行失败", "waiting": "前序版本未到", "disputed": "快照有差异",
                       "received": "待处理超时"}
            yield _hit(item.id, f"{peer} / {item.external_ref} / {item.message_id}",
                       reasons.get(item.state, "回执超时或对账待复核"), since=item.received_at) | dict(peer=peer, message_id=item.message_id)
    elif kind == "delay":
        n, o = ArrivalNotice, InboundOrder
        for row in db.scalars(select(n).join(o, o.id == n.order_id).where(
                o.warehouse_id == wh, o.owner_id == owner, o.state.in_(("open", "partially_received")),
                n.state.in_(("scheduled", "expected")), n.expected_at < now - timedelta(hours=int(threshold)))):
            yield _hit(row.id, row.notice_no, "预计到货时间已过，尚未登记到达", since=row.expected_at)
    elif kind in ("tasks", "accuracy", "loss"):
        for r in db.execute(metric_facts.facts(db, scope, None, kind, wh, owner)).mappings():
            if r.at > now - timedelta(hours=int(threshold)):
                continue
            if kind == "tasks" and r.state in overview_service.OPEN_TASK_STATES:
                yield _hit(r.key, r.reference, "任务仍未完成", person=r.person, since=r.at)
            if kind == "accuracy" and r.stage != "equal" and r.state not in ("closed", "superseded"):
                yield _hit(r.key, r.reference, "盘盈待核清" if r.stage == "gain" else "盘亏待核清", since=r.at)
            if kind == "loss" and r.state not in ("closed", "disposed", "recovered", "repacked"):
                yield _hit(r.key, r.reference, f"尚未完成处置 {r.planned} {r.unit}", person=r.person, since=r.at)
    else:
        raise ConflictError("未接入风险来源。")


def confirm_visibility(db, rule, case):
    """原来源不再可证明时不能把授权过滤、缺失日期或容量当作解警。"""
    from factoryflow.domain.counting import CountPlan, CountResult
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import Location
    from factoryflow.domain.task import WarehouseTask

    wh, owner, kind = rule.warehouse_id, rule.owner_id, rule.kind
    scope = DataScope(frozenset({wh}), frozenset({owner}))
    if kind.startswith("exchange_"):
        from factoryflow.domain.integration import Inbox, Route
        visible = db.scalar(select(Inbox.id).join(Route, Route.id == Inbox.route_id).where(
            Inbox.id == int(case.source), Route.warehouse_id == wh, Route.owner_id == owner, Route.kind == kind[9:]))
    elif kind == "readiness":
        from factoryflow.domain.outbound import OutboundLine, OutboundOrder
        from factoryflow.domain.models import Product
        visible = db.scalar(select(OutboundLine.id).select_from(OutboundLine)
            .join(OutboundOrder, OutboundOrder.id == OutboundLine.order_id)
            .join(Product, Product.id == OutboundLine.product_id)
            .where(*scope.predicates(OutboundOrder), OutboundLine.id == int(case.source),
                   (Product.owner_id == owner) | Product.owner_id.is_(None), Product.sku == case.evidence["sku"],
                   OutboundOrder.order_no == case.evidence["order_no"]))
    elif kind == "tasks":
        visible = db.scalar(select(WarehouseTask.id).where(*scope.predicates(WarehouseTask),
                            WarehouseTask.id == int(case.source)))
    elif kind == "accuracy":
        visible = db.scalar(select(CountPlan.id).join(CountResult, CountResult.plan_id == CountPlan.id)
                            .where(*scope.predicates(CountPlan), CountResult.id == int(case.source)))
    elif kind in ("idle", "quarantine", "expiry"):
        row = db.execute(select(StockBalance, Lot.expiry_date)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .outerjoin(Lot, Lot.id == InventoryIdentity.lot_id)
            .where(StockBalance.id == int(case.source), *scope.predicates(StockBalance))).one_or_none()
        visible = row and (kind != "expiry" or not row[0].on_hand or row[1] is not None)
    elif kind == "capacity":
        loc = db.get(Location, int(case.source))
        visible = loc and loc.warehouse_id == wh and loc.active and loc.capacity and loc.capacity > 0 and loc.capacity_uom
    else:
        return
    if not visible:
        raise ConflictError("原始业务范围或判断依据已变化，请核对后复查。")
