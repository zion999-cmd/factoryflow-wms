"""停止新增供料与解除未用占用分步执行。关闭不替代任何现场操作。"""
from collections import defaultdict
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.approvals import digest_scope
from factoryflow.audit import record_audit
from factoryflow.domain.inbound import InboundOrder, PutawayDemand, Receipt, ReceiptVariance
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.production import ProductionDisposition as Disposition, ProductionNotice as Notice
from factoryflow.domain.production import ProductionOrder as Order
from factoryflow.domain.reservation import ReservationAllocation as Piece
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.services import document_review_service as review, production_execution as execution
from factoryflow.services import production_progress as progress, production_reservation as reserved
from factoryflow.services import production_service, reservation_service
from factoryflow.services.locks import acquire_scope_lock

READ = ("production.read", "stock.read", "inbound.read", "task.read")
WRITE = (*READ, "production.close")


def _receipts(session, order, blockers):
    returned = defaultdict(D)
    evidence = []
    for notice in session.scalars(select(Notice).where(Notice.order_id == order.id).order_by(Notice.id)):
        receipt_order = session.get(InboundOrder, notice.inbound_id)
        if (not receipt_order or (notice.warehouse_id, notice.owner_id) != (order.warehouse_id, order.owner_id)
                or (receipt_order.warehouse_id, receipt_order.owner_id) != (order.warehouse_id, order.owner_id)
                or len(receipt_order.lines) != 1):
            raise ScopeViolation("生产通知与入库范围不一致。")
        line, = receipt_order.lines
        if notice.task_id is not None:
            returned[notice.task_id] += line.received_qty
        if receipt_order.state not in ("closed", "cancelled"):
            blockers.add("请先结清关联入库单。")
        placed = D(0)
        for receipt in session.scalars(select(Receipt).where(Receipt.inbound_order_id == receipt_order.id)):
            if (receipt.warehouse_id, receipt.owner_id) != (order.warehouse_id, order.owner_id):
                raise ScopeViolation("关联收货单不在工单范围内。")
            if receipt.state not in ("closed", "cancelled") or session.scalar(select(ReceiptVariance.id)
                    .where(ReceiptVariance.receipt_id == receipt.id, ReceiptVariance.state == "open").limit(1)):
                blockers.add("请先完成收货与差异处理。")
            for demand in session.scalars(select(PutawayDemand).where(PutawayDemand.receipt_id == receipt.id)):
                identity = session.get(InventoryIdentity, demand.identity_id)
                if (demand.warehouse_id != order.warehouse_id or not identity or identity.owner_id != order.owner_id
                        or identity.product_id != line.product_id or demand.uom != line.uom):
                    raise ScopeViolation("入库实物与工单不一致。")
                if demand.state == "done":
                    placed += demand.qty
                elif demand.state != "cancelled":
                    blockers.add("关联实物仍有待上架任务。")
        if placed != line.received_qty:
            blockers.add("关联实收与已上架数量未核平。")
        evidence.append([notice.id, notice.task_id, receipt_order.state, str(line.received_qty), str(placed)])
    return returned, evidence


def _facts(session, scope, order):
    blockers = set()
    returned, notices = _receipts(session, order, blockers)
    groups, pieces, events = set(), [], []
    held, used, back = defaultdict(D), defaultdict(D), defaultdict(D)
    for row in session.execute(reserved.claims(order.warehouse_id, order.owner_id)
                               .where(Order.id == order.id).order_by(Piece.id)):
        reserved.verify(session, scope, *row)
        _, line, group, piece, identity, place = row
        if reserved.pending(session, place.id, identity.id):
            blockers.add("物料正在搬运，请先核实到位或退回。")
        groups.add(group.id)
        held[line.id] += piece.remaining
        pieces.append([piece.id, group.id, identity.id, place.id, str(piece.remaining)])
    delivered = False
    for batch in progress.batches(session, line_ids=[line.id for line in order.lines]).values():
        task, line, item, identity, source = execution._check_task(session, scope, order, batch)
        state, left = progress.progress(batch)
        events.extend(e.id for e in batch)
        delivered |= any(e.action == "deliver" for e in batch)
        used[line.id] += sum(e.qty for e in batch if e.action == "consume")
        if state == "handover" and order.custody == "mes":
            qty = returned.pop(task.id, D(0))
            back[line.id] += qty
            left -= qty
        if left:
            blockers.add("请先核实未撤销备料、线边余料或制造消耗与实退。")
    if returned:
        raise ConflictError("制造退回没有匹配的剩余交接凭据。")
    lines = []
    for line in order.lines:
        issued = progress.issued(session, line)
        if issued + held[line.id] > line.qty or used[line.id] + back[line.id] > issued:
            raise ConflictError("需求、出账与实际消耗不符，请核对原始凭据。")
        if issued != used[line.id] + back[line.id]:
            blockers.add("出账量尚未由实际消耗及制造退回核平。")
        product = production_service.product_for(session, order.owner_id, line.product_id, False)
        lines.append(dict(sku=product.sku, uom=line.uom, qty=str(line.qty), issued=str(issued),
                          consumed=str(used[line.id]), returned=str(back[line.id]), reserved=str(held[line.id]),
                          unissued=str(line.qty - issued)))
    stopped = progress.stopped(session, order.id)
    allowed = [] if stopped else ["stop"]
    if not blockers:
        if not delivered and not notices:
            allowed.append("cancel")
        if stopped:
            allowed.append("close")
    snapshot = dict(document=review._snapshot("production", order), pieces=pieces, events=events,
                    notices=notices, lines=lines, allowed=allowed, blockers=sorted(blockers))
    return snapshot, groups


def dispose(session, scope, actor, payload, *, apply):
    order = review._document(session, scope, "production", payload["order_id"])
    wh, owner = order.warehouse_id, order.owner_id
    if apply:
        review._lock(session, wh)
    else:
        acquire_scope_lock(session, wh)
        session.expire_all()
    order = review._document(session, scope, "production", payload["order_id"])
    if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, payload["version"]):
        raise ConflictError("工单已变更，请重新预览。")
    if not apply:
        history = [{"action": d.action, "actor": d.actor, "reason": d.reason, "at": d.at.isoformat(),
                    "version": d.version, "lines": d.snapshot["lines"]}
                   for d in session.scalars(select(Disposition).where(Disposition.order_id == order.id)
                                            .order_by(Disposition.id))]
        if order.state != "released":
            return {"allowed": [], "history": history, "lines": [], "blockers": []}
    else:
        for perm in WRITE:
            review._author(session, actor, perm, wh, owner)
        if order.state != "released":
            raise ConflictError("仅能处置已下达的工单。")
    snapshot, groups = _facts(session, scope, order)
    digest = digest_scope(snapshot)
    if not apply:
        return dict(digest=digest, lines=snapshot["lines"], history=history,
                    blockers=snapshot["blockers"], allowed=snapshot["allowed"])
    action = payload["action"]
    reason = payload["reason"].strip()
    if not reason:
        raise ValidationError("请说明停供、取消或结单依据。")
    if digest != payload["digest"] or action not in snapshot["allowed"]:
        raise ConflictError("现场作业或处置条件已变化，请重新预览。")
    if action != "stop":
        for key in sorted(groups):
            reservation_service.release(session, group_id=key, warehouse_id=wh, reason="cancelled",
                                        command_ref=f"production-settle:{key}:{order.version}")
        order.state = "closed" if action == "close" else "cancelled"
    order.version += 1
    session.add(Disposition(order_id=order.id, version=order.version, action=action, digest=digest,
                            snapshot=snapshot, actor=actor, reason=reason))
    session.flush()
    result = dict(order_no=order.order_no, action=action, version=order.version, state=order.state,
                  reason=reason, digest=digest)
    record_audit(session, action="production.settle." + action, actor_type="user", actor_id=actor,
                 entity_type="production_order", entity_id=order.id, metadata=result)
    return result
