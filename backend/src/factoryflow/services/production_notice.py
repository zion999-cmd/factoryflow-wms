"""完工和退料通知复用标准入库审批、实收、检验和上架。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.audit import record_audit
from factoryflow.domain.inbound import InboundLine, InboundOrder, PutawayDemand, Receipt
from factoryflow.domain.models import InventoryIdentity, Product
from factoryflow.domain.production import ProductionEvent, ProductionNotice as Notice
from factoryflow.domain.task import TaskLine
from factoryflow.errors import ConflictError
from factoryflow.security import ScopeViolation
from factoryflow.services import document_review_service as review, inbound_service
from factoryflow.services import production_execution as execution, production_progress as progress, production_service

PERMISSIONS = ("production.write", "inbound.write", "stock.read", "task.read")


def budget(session, task_id):
    # 已结单按实收，不再为获准的短收预留；其余按已通知量防止同时退回和消耗。
    from sqlalchemy import case
    amount = case((InboundOrder.state.in_(("closed", "cancelled")), InboundLine.received_qty),
                  else_=InboundLine.expected_qty)
    return session.scalar(select(func.coalesce(func.sum(amount), 0)).select_from(Notice)
        .join(InboundOrder, InboundOrder.id == Notice.inbound_id)
        .join(InboundLine, InboundLine.order_id == InboundOrder.id).where(Notice.task_id == task_id))


def _returned(session, scope, order, data, qty):
    events = list(session.scalars(select(ProductionEvent).where(
        ProductionEvent.task_id == data["task_id"], ProductionEvent.line_id.in_([line.id for line in order.lines]),
        ProductionEvent.warehouse_id == order.warehouse_id, ProductionEvent.owner_id == order.owner_id
    ).order_by(ProductionEvent.id)))
    if not events:
        raise ScopeViolation("请选择原工单交接任务。")
    task, line, item, identity, origin = execution._check_task(session, scope, order, events)
    state, remaining = progress.progress(events)
    if order.custody != "mes" or state != "handover" or qty > remaining - budget(session, task.id):
        raise ConflictError("未取得制造接管凭据或超过剩余可退数量，请核实交接与消耗。")
    execution._quantity(session, order, line, qty)
    return line.product_id, line.uom, execution._facts(session, identity)["lot"]


def create(session, scope, actor, data):
    order = review._document(session, scope, "production", data["order_id"])
    wh, owner = order.warehouse_id, order.owner_id
    review._lock(session, wh)
    order = review._document(session, scope, "production", data["order_id"])
    if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, data["version"]) or order.state != "released":
        raise ConflictError("请刷新已下达工单后再接收。")
    for permission in PERMISSIONS:
        review._author(session, actor, permission, wh, owner)
    reference = data["reference"].strip()
    if not reference or session.scalar(select(Notice.id).where(
            Notice.warehouse_id == wh, Notice.owner_id == owner, Notice.reference == reference)):
        raise ConflictError("请核对原始通知凭据，不能重复登记。")
    kind = data["kind"]
    if kind == "finished":
        line, = production_service.check_lines(session, owner, [data["item"]])
        product, uom, qty = line.product_id, line.uom, line.qty
        lot = (data.get("lot") or "").strip() or None
    else:
        qty = D(data["qty"])
        product, uom, lot = _returned(session, scope, order, data, qty)
    reason = {"finished": "完工入库", "unused": "制造退料", "defect": "不良退料，必须隔离"}[kind]
    incoming = inbound_service.create_inbound_order(session, warehouse_id=wh, owner_id=owner,
        order_no=f"PMI-{order.id}-{order.version}", actor=actor, kind="production" if kind == "finished" else "return",
        note=f"{reason} · {reference}", lines=[inbound_service.InboundLineInput(
            product_id=product, uom=uom, expected_qty=qty, lot_code=lot)])
    notice = Notice(warehouse_id=wh, owner_id=owner, order_id=order.id, task_id=data.get("task_id"),
                    inbound_id=incoming.id, kind=kind, reference=reference, actor=actor)
    session.add(notice)
    order.version += 1
    session.flush()
    result = {"version": order.version, "order_no": order.order_no, "reference": reference,
              "inbound_id": incoming.id, "inbound_no": incoming.order_no, "kind": kind}
    record_audit(session, action="production.notice", entity_type="production_order", entity_id=order.id,
                 actor_type="user", actor_id=actor, metadata=result)
    return result


def guard_receipt(session, order, line, allocations, excess):
    if order.kind not in ("production", "return"):
        return
    notice = session.scalar(select(Notice).where(Notice.inbound_id == order.id))
    if not notice:
        return
    if (order.warehouse_id, order.owner_id) != (notice.warehouse_id, notice.owner_id):
        raise ScopeViolation("请核对生产入库的仓库及货主。")
    if excess:
        raise ConflictError("超过生产通知余量，请先核实原始凭据。")
    if notice.kind == "finished":
        return
    original = session.scalar(select(InventoryIdentity).join(TaskLine, TaskLine.identity_id == InventoryIdentity.id)
                              .where(TaskLine.task_id == notice.task_id, TaskLine.line_no == 1))
    if not original or original.owner_id != order.owner_id or original.product_id != line.product_id:
        raise ScopeViolation("请核对原交接物料。")
    for part in allocations:
        actual = session.get(InventoryIdentity, part.identity_id)
        if (original.lot_id, original.serial_id, original.uom) != (actual.lot_id, actual.serial_id, actual.uom):
            raise ConflictError("退回批次、序列件或单位与交接实物不一致。")
        if notice.kind == "defect" and actual.quality_status not in ("BLOCKED", "QUARANTINE"):
            raise ConflictError("不良退回必须进入隔离或待检。")


def view(session, scope, data):
    from factoryflow.services.locks import acquire_scope_lock
    order = review._document(session, scope, "production", data["order_id"])
    wh, owner = order.warehouse_id, order.owner_id
    acquire_scope_lock(session, wh)
    session.expire_all()
    order = review._document(session, scope, "production", data["order_id"])
    if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, data["version"]):
        raise ConflictError("请刷新后核对生产通知。")
    stmt = (select(Notice, InboundOrder, InboundLine, Product).select_from(Notice)
        .join(InboundOrder, InboundOrder.id == Notice.inbound_id)
        .join(InboundLine, InboundLine.order_id == InboundOrder.id)
        .join(Product, Product.id == InboundLine.product_id)
        .where(Notice.order_id == order.id, Notice.owner_id == owner, Notice.warehouse_id == wh,
               InboundOrder.owner_id == owner, InboundOrder.warehouse_id == wh,
               (Product.owner_id == owner) | Product.owner_id.is_(None)))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = []
    for n, incoming, line, product in session.execute(stmt.order_by(Notice.id.desc())
            .limit(data.get("limit", 20)).offset(data.get("offset", 0))):
        putaway = session.scalar(select(func.coalesce(func.sum(PutawayDemand.qty), 0))
            .join(Receipt, Receipt.id == PutawayDemand.receipt_id)
            .join(InventoryIdentity, InventoryIdentity.id == PutawayDemand.identity_id)
            .where(Receipt.inbound_order_id == incoming.id, Receipt.owner_id == owner,
                   Receipt.warehouse_id == wh, PutawayDemand.warehouse_id == wh,
                   InventoryIdentity.owner_id == owner, InventoryIdentity.product_id == product.id,
                   PutawayDemand.state == "done", PutawayDemand.uom == line.uom))
        rows.append({"reference": n.reference, "kind": n.kind, "inbound_id": incoming.id,
                     "inbound_no": incoming.order_no, "sku": product.sku, "lot": line.lot_code,
                     "qty": str(line.expected_qty), "received": str(line.received_qty), "uom": line.uom,
                     "putaway": str(putaway), "state": incoming.state, "at": n.at.isoformat(), "actor": n.actor})
    return {"rows": rows, "total": total}
