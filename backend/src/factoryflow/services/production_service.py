"""工单意图和下达生命周期，不产生库存变化。"""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from factoryflow.audit import record_audit
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.domain.production import ProductionLine as Line, ProductionOrder as Order
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.services import document_review_service as review, production_progress as progress


def demand_time(value):
    try:
        t = datetime.fromisoformat(value)
        if t.tzinfo is None:
            raise ValueError
        return t.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("请核对需求时刻和时区。") from exc


def _location(session, warehouse, owner, key, active=True):
    place = session.get(Location, key)
    wh = session.get(Warehouse, warehouse)
    party = session.get(Owner, owner)
    if not wh or not party or not place or place.warehouse_id != warehouse:
        raise ScopeViolation("请核对工单所属仓库、货主和供料点。")
    if active and (not wh.active or not party.active or not place.active or
                   place.kind not in ("bulk", "shelf", "rack", "pickface", "line_side", "floor", "staging")):
        raise ConflictError("请使用启用的生产缓存位、存储位或线边位。")
    return place


def product_for(session, owner, product_id, active=True):
    product = session.get(Product, product_id)
    if not product or product.owner_id not in (None, owner):
        raise ScopeViolation("物料不在工单货主范围内。")
    if active and not product.active:
        raise ConflictError("需求含停用物料，请重新选择。")
    return product


def check_lines(session, owner, items):
    if not items:
        raise ValidationError("请填写已展开的物料需求。")
    seen = set()
    for n, item in enumerate(items, 1):
        product = product_for(session, owner, item["product_id"])
        if product.id in seen:
            raise ValidationError("请按基本单位合并相同物料后再提交。")
        seen.add(product.id)
        qty = Decimal(item["qty"])
        if not qty.is_finite() or qty <= 0 or qty >= 10**16 or qty.as_tuple().exponent < -4 or (
                (product.serial_controlled or not product.decimals_allowed) and qty % 1):
            raise ValidationError("请核实需求量及物料小数规则。")
        if item["uom"] != product.uom:
            raise ValidationError("物料基本单位已变化，请核对后重新提交。")
        yield Line(line_no=n, product_id=product.id, uom=product.uom, qty=qty)


def _attributes(session, data, warehouse, owner):
    _location(session, warehouse, owner, data["location_id"])
    return dict(location_id=data["location_id"], priority=data["priority"], custody=data["custody"],
                required_at=demand_time(data["required_at"]), note=data.get("note"),
                lines=list(check_lines(session, owner, data["lines"])))


def _row(session, order, details=True):
    location = _location(session, order.warehouse_id, order.owner_id, order.location_id, False)
    row = {"id": order.id, "order_no": order.order_no, "warehouse_id": order.warehouse_id,
           "owner_id": order.owner_id, "state": order.state, "version": order.version,
           "priority": order.priority, "required_at": order.required_at.isoformat(), "custody": order.custody,
           "owner": session.get(Owner, order.owner_id).code, "warehouse": session.get(Warehouse, order.warehouse_id).code,
           "location_id": location.id, "location": location.code, "responsible": order.responsible, "note": order.note}
    if details:
        row["lines"] = [{"id": line.id, "line_no": line.line_no, "product_id": line.product_id,
                         "sku": product_for(session, order.owner_id, line.product_id, False).sku,
                         "uom": line.uom, "qty": format(line.qty, ".4f")} for line in order.lines]
    return row


def page(session, scope, data):
    stmt = select(Order, progress.stop_exists(Order.id))
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(Order))
    for key in ("warehouse_id", "owner_id", "state"):
        if key in data:
            stmt = stmt.where(getattr(Order, key) == data[key])
    if data.get("order_id"):
        stmt = stmt.where(Order.id == data["order_id"])
    if data.get("search"):
        stmt = stmt.where(Order.order_no.icontains(data["search"].strip(), autoescape=True))
    if data.get("product_id"):
        stmt = stmt.where(Order.lines.any(Line.product_id == data["product_id"]))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = session.execute(stmt.order_by(Order.id.desc()).limit(data.get("limit", 20)).offset(data.get("offset", 0)))
    return {"total": total, "rows": [dict(_row(session, row, "order_id" in data), stopped=stop) for row, stop in rows]}


def change(session, scope, actor, data):
    action = data["action"]
    if action == "create":
        warehouse, owner = data["warehouse_id"], data["owner_id"]
    else:
        old = review._document(session, scope, "production", data["order_id"])
        warehouse, owner = old.warehouse_id, old.owner_id
    review._scope(scope, warehouse, owner)
    review._lock(session, warehouse)
    review._author(session, actor, "production.write", warehouse, owner)
    before = None
    if action == "create":
        code = data["order_no"].strip()
        if not code:
            raise ValidationError("请输入标准工单号。")
        if session.scalar(select(Order.id).where(Order.warehouse_id == warehouse, Order.owner_id == owner,
                                                  Order.order_no == code)):
            raise ConflictError("该工单已登记，请查原单核对需求版本。")
        order = Order(warehouse_id=warehouse, owner_id=owner, order_no=code, created_by=actor,
                      responsible=actor, state="draft", version=1, **_attributes(session, data, warehouse, owner))
        session.add(order)
    else:
        order = review._document(session, scope, "production", data["order_id"])
        if (order.warehouse_id, order.owner_id, order.version) != (warehouse, owner, data["version"]):
            raise ConflictError("工单范围或版本已变化，请刷新原单。")
        if order.state != "draft":
            raise ConflictError("只能修改、取消或下达草稿。请先核实现场执行进度。")
        before = review._snapshot("production", order)
        if action == "release":
            _location(session, warehouse, owner, order.location_id)
            list(check_lines(session, owner, before["lines"]))
            review.guard_release(session, "production", order, actor, scope)
            order.state = "released"
        else:
            if not data["reason"].strip():
                raise ValidationError("请填写变更或取消原因。")
            if action == "cancel":
                review.cancel_review(session, "production", order, actor)
                order.state = "cancelled"
            elif action == "revise":
                attributes = _attributes(session, data, warehouse, owner)
                review.cancel_review(session, "production", order, actor, reason="工单需求修订。")
                order.lines.clear()
                session.flush()
                for field, value in attributes.items():
                    setattr(order, field, value)
                order.responsible = actor
            else:
                raise ValidationError("未知工单动作。")
        order.version += 1
    session.flush()
    record_audit(session, action="production." + action, actor_type="user", actor_id=actor,
                 entity_type="production_order", entity_id=order.id,
                 metadata={"before": before, "after": review._snapshot("production", order),
                           "state": order.state, "reason": data.get("reason")})
    return _row(session, order)
