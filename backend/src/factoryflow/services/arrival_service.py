"""按已下达的入库需求组织分车预约，实到才生成收货单。"""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from factoryflow.audit.service import record_audit
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.inbound import (
    ArrivalNotice, ArrivalPlanLine, InboundLine, InboundOrder, Receipt, ReceiptLine,
)
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Location, Product, Warehouse
from factoryflow.security import ScopeViolation
from factoryflow.services import inbound_service, receipt_settlement
from factoryflow.services.locks import acquire_scope_lock

PENDING = ("expected", "scheduled")


def require_no_pending_arrivals(session, order_id):
    if session.scalar(select(ArrivalNotice.id).where(ArrivalNotice.order_id == order_id,
                                                     ArrivalNotice.state.in_(PENDING)).limit(1)):
        raise ConflictError("原单还有未到车次，请先核对预约并登记到货或撤销通知。")


def _time(value):
    try:
        when = datetime.fromisoformat(value)
        if when.tzinfo is None:
            raise ValueError
        return when.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError) as err:
        raise ValidationError("请提供含时区的有效到货时间。") from err


def _lines(session, order, items, current):
    if order.state not in ("open", "partially_received"):
        raise ConflictError("仅能为已下达、尚未收齐的入库单安排到货。")
    # 已签到但尚未结束的车次仍占用计划份额，已核实到货的部分不再重复计算。
    pending = (select(ArrivalPlanLine.inbound_line_id, func.sum(func.greatest(
        0, ArrivalPlanLine.qty - func.coalesce(ReceiptLine.arrived_qty, 0))))
        .select_from(ArrivalPlanLine).join(ArrivalNotice)
        .outerjoin(Receipt, Receipt.id == ArrivalNotice.receipt_id)
        .outerjoin(ReceiptLine, and_(ReceiptLine.receipt_id == Receipt.id,
                                    ReceiptLine.inbound_line_id == ArrivalPlanLine.inbound_line_id))
        .where(ArrivalNotice.order_id == order.id, or_(ArrivalNotice.state.in_(PENDING),
               and_(ArrivalNotice.state == "arrived", Receipt.state.not_in(("closed", "cancelled"))))))
    if current:
        pending = pending.where(ArrivalNotice.id != current.id)
    planned = dict(session.execute(pending.group_by(ArrivalPlanLine.inbound_line_id)).all())
    offered = {line.line_no: line for line in order.lines if line.state in ("open", "partial")}
    result = {}
    if not items:
        raise ValidationError("至少安排一条原单明细。")
    for item in items:
        line = offered.get(item["line_no"])
        if line is None or line.id in result:
            raise ConflictError("请核对重复行或已收齐的原单行。")
        qty = Decimal(item["qty"])
        product = session.get(Product, line.product_id)
        if qty <= 0 or (qty != qty.to_integral_value() and (
                product.serial_controlled or not product.decimals_allowed)):
            raise ValidationError("请按物料计量精度录入正数，序列件按整件安排。")
        if qty + planned.get(line.id, 0) > line.expected_qty - line.received_qty:
            raise ConflictError(f"第 {line.line_no} 行超过可安排余量，请核对实收及其他车次。")
        result[line.id] = qty
    return result


def _dock(session, scope, order, dock_id, start, end, current):
    if not dock_id and not end:
        return None
    if not dock_id or end is None or end <= start:
        raise ValidationError("预约须同时提供月台和晚于开始时间的结束时间。")
    dock = session.get(Location, dock_id, populate_existing=True)
    if not dock or dock.warehouse_id != order.warehouse_id:
        raise ScopeViolation("月台不在该入库单的仓库。")
    scope.assert_warehouse(dock.warehouse_id)
    if not dock.active or dock.kind not in inbound_service.DOCK_KINDS:
        raise ValidationError("请选择启用的收货月台。")
    booked = select(ArrivalNotice.id).where(
        ArrivalNotice.dock_id == dock_id, ArrivalNotice.state.in_(("scheduled", "arrived")),
        ArrivalNotice.expected_at < end, ArrivalNotice.window_end > start)
    if current:
        booked = booked.where(ArrivalNotice.id != current.id)
    if session.scalar(booked.limit(1)) is not None:
        raise ConflictError("该月台的预约时段不可用，请改选时段或月台。")
    return dock


def _iso(t):
    return t.isoformat() if t else None


def _facts(notice):
    return dict(notice_no=notice.notice_no, notice_id=notice.id, version=notice.version, state=notice.state,
                expected_at=_iso(notice.expected_at), window_end=_iso(notice.window_end),
                inbound_order_id=notice.order_id, dock_id=notice.dock_id, receipt_id=notice.receipt_id)


def _stored_lines(session, notice, order):
    rows = session.execute(select(InboundLine.line_no, ArrivalPlanLine.qty, InboundLine.order_id)
                           .join(ArrivalPlanLine, ArrivalPlanLine.inbound_line_id == InboundLine.id)
                           .where(ArrivalPlanLine.notice_id == notice.id)).all()
    if any(source != order.id for _, _, source in rows):
        raise ScopeViolation("到货明细与原单不一致。")
    return [dict(line_no=n, qty=str(q)) for n, q, _ in rows]


def apply(session, scope, actor, payload):
    """先按授权范围读原单，仓库锁内重查版本、时间冲突及数量。"""
    order = session.get(InboundOrder, payload["inbound_order_id"])
    if order is None:
        raise ScopeViolation("未找到可操作的入库单。")
    warehouse, owner, key = order.warehouse_id, order.owner_id, order.id
    scope.assert_warehouse(warehouse)
    scope.assert_owner(owner)
    acquire_scope_lock(session, warehouse)
    session.flush()
    session.expire_all()
    order = receipt_settlement.lock_order_row(session, key, warehouse)
    if order.owner_id != owner:
        raise ScopeViolation("入库单货主已变化。")
    scope.assert_owner(order.owner_id)
    scope.assert_warehouse(order.warehouse_id)
    action = payload["action"]
    now = datetime.now(timezone.utc)
    notice = None
    before = {}
    if action != "create":
        notice = session.scalar(select(ArrivalNotice).where(
            ArrivalNotice.id == payload["notice_id"], ArrivalNotice.order_id == key).with_for_update())
        if not notice:
            raise ScopeViolation("未找到该入库单的到货通知。")
        if notice.dock_id is not None:
            original_dock = session.get(Location, notice.dock_id)
            if not original_dock or original_dock.warehouse_id != warehouse:
                raise ScopeViolation("原预约月台不属于本仓库。")
        if notice.state not in PENDING or notice.version != payload["version"]:
            raise ConflictError("到货通知已变化或已结束，请重新打开核对。")
        before = _facts(notice) | {"lines": _stored_lines(session, notice, order)}
    if action in ("cancel", "revise") and not payload["reason"].strip():
        raise ValidationError("请说明变更原因。")
    if action == "cancel":
        notice.state = "cancelled"
    else:
        if not session.get(Warehouse, warehouse).active:
            raise ConflictError("仓库已停用，不能预约或签到。")
        if action == "arrive":
            if notice.state != "scheduled" or not payload["receipt_no"].strip():
                raise ConflictError("请核实预约月台及实到收货单号。")
            _lines(session, order, before["lines"], notice)
            _dock(session, scope, order, notice.dock_id, notice.expected_at, notice.window_end, notice)
            receipt = inbound_service.create_receipt(
                session, receipt_no=payload["receipt_no"].strip(), inbound_order_id=order.id,
                dock_location_id=notice.dock_id, supplier_ref=notice.supplier_ref, actor=actor)
            inbound_service.register_arrival(session, receipt.id, actor=actor, at=now)
            notice.state = "arrived"
            notice.receipt_id = receipt.id
        else:
            start = _time(payload["expected_at"])
            if start <= now:
                raise ValidationError("预计到达须晚于当前时间。已经到场的车辆请直接登记到货。")
            end = _time(payload["window_end"]) if payload.get("window_end") else None
            dock = _dock(session, scope, order, payload.get("dock_id"), start, end, notice)
            amounts = _lines(session, order, payload["lines"], notice)
            if notice is None:
                number = payload["notice_no"].strip()
                if not number:
                    raise ValidationError("需要到货通知号。")
                notice = ArrivalNotice(notice_no=number, order_id=key, initial_expected_at=start,
                                       supplier_ref=payload.get("supplier_ref") or order.supplier_ref,
                                       version=1, created_by=actor)
                session.add(notice)
            notice.dock_id = dock.id if dock else None
            notice.expected_at = start
            notice.window_end = end
            notice.state = "scheduled" if dock else "expected"
    if action != "create":
        notice.version += 1
    notice.changed_at = now
    notice.changed_by = actor
    notice.reason = payload.get("reason") or notice.reason
    try:
        session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise ConflictError("通知号不可用，请核对原通知或更换编号。") from exc
        raise
    if action in ("create", "revise"):
        existing = session.scalars(select(ArrivalPlanLine).where(ArrivalPlanLine.notice_id == notice.id)).all()
        for row in existing:
            if row.inbound_line_id in amounts:
                row.qty = amounts.pop(row.inbound_line_id)
            else:
                session.delete(row)
        for line_id, qty in amounts.items():
            session.add(ArrivalPlanLine(notice_id=notice.id, inbound_line_id=line_id, qty=qty))
        session.flush()
    result = _facts(notice)
    record_audit(session, action="inbound.notice_" + action, entity_type="arrival_notice",
                 entity_id=notice.id, actor_id=actor, metadata=dict(
                     before=before, after=result | {"lines": _stored_lines(session, notice, order)},
                     reason=payload.get("reason")))
    return result


def page(session, scope, payload):
    from factoryflow.services.query_service import _like, _page

    offset, limit = _page(payload.get("offset", 0), payload.get("limit", 25))
    stmt = (select(ArrivalNotice, InboundOrder, Owner.code, Warehouse.code, Location.code, Receipt)
            .join(InboundOrder, InboundOrder.id == ArrivalNotice.order_id)
            .join(Owner, Owner.id == InboundOrder.owner_id)
            .join(Warehouse, Warehouse.id == InboundOrder.warehouse_id)
            .outerjoin(Location, and_(Location.id == ArrivalNotice.dock_id,
                                      Location.warehouse_id == InboundOrder.warehouse_id))
            .outerjoin(Receipt, and_(Receipt.id == ArrivalNotice.receipt_id,
                                    Receipt.inbound_order_id == InboundOrder.id,
                                    Receipt.owner_id == InboundOrder.owner_id,
                                    Receipt.warehouse_id == InboundOrder.warehouse_id)))
    if not scope.is_global:
        stmt = stmt.where(*scope.predicates(InboundOrder))
    if payload.get("warehouse_id"):
        scope.assert_warehouse(payload["warehouse_id"])
        stmt = stmt.where(InboundOrder.warehouse_id == payload["warehouse_id"])
    if payload.get("owner_id"):
        scope.assert_owner(payload["owner_id"])
        stmt = stmt.where(InboundOrder.owner_id == payload["owner_id"])
    if payload.get("inbound_order_id"):
        stmt = stmt.where(InboundOrder.id == payload["inbound_order_id"])
    if payload.get("notice_id"):
        stmt = stmt.where(ArrivalNotice.id == payload["notice_id"])
    if payload.get("state"):
        stmt = stmt.where(ArrivalNotice.state == payload["state"])
    if payload.get("search"):
        stmt = stmt.where(or_(*(col.ilike(_like(payload["search"]), escape="\\") for col in (
            ArrivalNotice.notice_no, ArrivalNotice.supplier_ref, Location.code, InboundOrder.order_no,
            Receipt.receipt_no))))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    records = session.execute(stmt.order_by(ArrivalNotice.expected_at, ArrivalNotice.id)
                              .offset(offset).limit(limit)).all()
    rows = []
    now = datetime.now(timezone.utc)
    details = {record[0].id: [] for record in records}
    if details:
        lines = (select(ArrivalNotice.id, InboundLine, Product.sku, ArrivalPlanLine.qty, ReceiptLine)
                 .join(InboundOrder, InboundOrder.id == ArrivalNotice.order_id)
                 .join(InboundLine, InboundLine.order_id == InboundOrder.id)
                 .join(Product, Product.id == InboundLine.product_id)
                 .outerjoin(ArrivalPlanLine, and_(ArrivalPlanLine.notice_id == ArrivalNotice.id,
                                                 ArrivalPlanLine.inbound_line_id == InboundLine.id))
                 .outerjoin(Receipt, and_(Receipt.id == ArrivalNotice.receipt_id,
                                         Receipt.inbound_order_id == InboundOrder.id,
                                         Receipt.owner_id == InboundOrder.owner_id,
                                         Receipt.warehouse_id == InboundOrder.warehouse_id))
                 .outerjoin(ReceiptLine, and_(ReceiptLine.receipt_id == Receipt.id,
                                              ReceiptLine.inbound_line_id == InboundLine.id))
                 .where(ArrivalNotice.id.in_(details.keys())))
        if not scope.is_global:
            lines = lines.where(*scope.predicates(InboundOrder))
        for ref, line, sku, qty, actual in session.execute(lines.order_by(InboundLine.line_no)):
            details[ref].append(dict(
                line_no=line.line_no, sku=sku, uom=line.uom, lot_code=line.lot_code, planned_qty=str(qty or 0),
                remaining_qty=str(max(0, line.expected_qty - line.received_qty))
                if line.state in ("open", "partial") else "0",
                arrived_qty=str(actual.arrived_qty) if actual else None,
                accepted_qty=str(actual.accepted_qty) if actual else None))
    for notice, order, owner, warehouse, dock, receipt in records:
        if (notice.dock_id and not dock) or (notice.receipt_id and receipt is None):
            raise ScopeViolation("预约资源已变化，请联系仓库主管核查。")
        facts = _facts(notice)
        facts.update(order_no=order.order_no, warehouse_id=order.warehouse_id, warehouse_code=warehouse,
                     owner_id=order.owner_id, owner_code=owner, dock_code=dock, supplier_ref=notice.supplier_ref,
                     initial_expected_at=_iso(notice.initial_expected_at), reason=notice.reason,
                     created_by=notice.created_by, changed_by=notice.changed_by, changed_at=_iso(notice.changed_at),
                     receipt_no=receipt.receipt_no if receipt else None,
                     arrived_at=_iso(receipt.arrived_at) if receipt else None,
                     overdue=notice.state in PENDING and now >= (notice.window_end or notice.expected_at),
                     late=bool(receipt.arrived_at >= notice.window_end) if receipt and receipt.arrived_at else None,
                     lines=details[notice.id])
        rows.append(facts)
    return dict(rows=rows, total=total, limit=limit, offset=offset)
