"""收货按原需求串行结算，审批绑定整单实收及所有批次。"""
from decimal import Decimal

from sqlalchemy import func, or_, select

from factoryflow.approvals import ApprovalRequest, digest_scope
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.inbound import InboundLine, InboundOrder, Receipt, ReceiptLine, ReceiptVariance
from factoryflow.domain.models import Location, Product
from factoryflow.security import ScopeViolation

SHORT = "CAP-IN-012"


def lock_order_row(session, order_id, warehouse_id):
    order = session.scalar(select(InboundOrder).where(InboundOrder.id == order_id)
                           .with_for_update().execution_options(populate_existing=True))
    if not order or order.warehouse_id != warehouse_id:
        raise ScopeViolation("入库单范围已变化。")
    session.expire(order, ["lines"])
    return order


def lock_receipt_rows(session, receipt, scope=None):
    original = receipt.inbound_order_id, receipt.warehouse_id, receipt.owner_id, receipt.dock_location_id
    order = lock_order_row(session, *original[:2])
    session.refresh(receipt, with_for_update=True)
    if original != (receipt.inbound_order_id, receipt.warehouse_id, receipt.owner_id, receipt.dock_location_id):
        raise ScopeViolation("到货单归属或月台已变化。")
    verify(session, receipt, order, scope)
    # 调用者可能已在等待锁前看过旧行，须同时刷新集合和行本身。
    for model, predicate in ((InboundLine, InboundLine.order_id == order.id),
                             (ReceiptLine, ReceiptLine.receipt_id == receipt.id)):
        session.scalars(select(model).where(predicate).execution_options(populate_existing=True)).all()
    session.expire(receipt, ["lines"])
    return order


def verify(session, receipt, order, scope):
    if not receipt or not order or (receipt.warehouse_id, receipt.owner_id) != (order.warehouse_id, order.owner_id):
        raise ScopeViolation("收货单和原需求不一致。")
    if scope is not None:
        scope.assert_warehouse(order.warehouse_id)
        scope.assert_owner(order.owner_id)
    if receipt.dock_location_id is not None:
        warehouse = session.scalar(select(Location.warehouse_id).where(Location.id == receipt.dock_location_id))
        if warehouse != order.warehouse_id:
            raise ScopeViolation("收货月台不属于原仓库。")


def authorize(session, receipt_id, scope):
    receipt = session.get(Receipt, receipt_id)
    if not receipt:
        raise ScopeViolation("收货单不可用。")
    order = session.get(InboundOrder, receipt.inbound_order_id)
    verify(session, receipt, order, scope)
    return receipt, order


def snapshot(session, receipt_id, scope=None):
    receipt, order = authorize(session, receipt_id, scope)
    if receipt.state not in ("arrived", "receiving", "received", "variance_pending") or order.state not in (
            "open", "partially_received"):
        raise ConflictError("收货状态已变化，请刷新单据。")
    from factoryflow.services.arrival_service import require_no_pending_arrivals
    require_no_pending_arrivals(session, order.id)
    batches = session.scalars(select(Receipt).where(
        Receipt.inbound_order_id == order.id).order_by(Receipt.id)).all()
    for row in batches:
        verify(session, row, order, scope)
        if row.id != receipt.id and row.state not in ("closed", "cancelled"):
            raise ConflictError("请先结束其他在办批次，再确认原单短收。")
    differences = session.scalars(select(ReceiptVariance).where(
        ReceiptVariance.receipt_id.in_([r.id for r in batches])).order_by(ReceiptVariance.id)).all()
    if any(v.state == "open" for v in differences):
        raise ConflictError("请先处理未决收货差异。")
    mapped = {line.inbound_line_id: line for line in receipt.lines if line.state != "cancelled"}
    demands = [line for line in order.lines if line.state not in ("closed", "cancelled")]
    if set(mapped) != {line.id for line in demands} or len(mapped) != len(receipt.lines):
        raise ConflictError("短收须由覆盖全部有效需求行的最后一个批次办理。")
    items = []
    for line in sorted(demands, key=lambda row: row.line_no):
        current = mapped[line.id]
        if (current.product_id, current.uom, current.line_no, current.lot_code) != (
                line.product_id, line.uom, line.line_no, line.lot_code):
            raise ScopeViolation("批次与原需求行不一致。")
        items.append(dict(line_no=line.line_no, sku=session.get(Product, line.product_id).sku,
                          lot_code=line.lot_code, uom=line.uom, expected=str(line.expected_qty),
                          received=str(line.received_qty), arrived=str(current.arrived_qty),
                          accepted=str(current.accepted_qty),
                          missing=str(max(Decimal(0), line.expected_qty - line.received_qty))))
        if line.min_remaining_days:
            items[-1]["min_remaining_days"] = line.min_remaining_days
    if not any(Decimal(item["missing"]) for item in items):
        raise ConflictError("需求已经满足，请正常关闭。")
    display = dict(order_no=order.order_no, receipt_no=receipt.receipt_no, items=items)
    facts = dict(order=order.id, warehouse=order.warehouse_id, owner=order.owner_id, state=order.state,
                 batches=[[r.id, r.state, r.dock_location_id] for r in batches],
                 decisions=[[v.id, v.state, v.kind, str(v.qty)] for v in differences],
                 lines=[[line.id, line.product_id, mapped[line.id].id, line.state] for line in demands],
                 display=display)
    from factoryflow.domain.inbound import ArrivalNotice

    revisions = session.execute(select(ArrivalNotice.id, ArrivalNotice.version)
                                .where(ArrivalNotice.order_id == order.id).order_by(ArrivalNotice.id)).all()
    if revisions:
        facts["arrivals"] = [[ref, revision] for ref, revision in revisions]
    return {"receipt_id": receipt_id, "digest": digest_scope(facts), **display}


def subject(session, payload):
    data = snapshot(session, payload["receipt_id"])
    if data["digest"] != payload.get("digest"):
        raise ConflictError("原单需求、到货批次或已收数量已变化，请重新核实短收。")
    reason = payload.get("reason", "")
    if len(reason.strip()) < 3:
        raise ValidationError("请明确记录剩余需求不再到货的原因。")
    return dict(data, reason=reason)


def preview(session, scope, actor, receipt_id):
    data = snapshot(session, receipt_id, scope)
    receipt = session.get(Receipt, receipt_id)
    row = session.scalar(select(ApprovalRequest).where(
        ApprovalRequest.capability_id == SHORT, ApprovalRequest.requested_by == actor,
        ApprovalRequest.warehouse_id == receipt.warehouse_id, ApprovalRequest.owner_id == receipt.owner_id,
        ApprovalRequest.scope["receipt_id"].as_integer() == receipt_id,
        ApprovalRequest.scope["digest"].as_string() == data["digest"],
        ApprovalRequest.status.in_(("requested", "approved")),
        or_(ApprovalRequest.expires_at.is_(None), ApprovalRequest.expires_at > func.now())
    ).order_by(ApprovalRequest.id.desc()).limit(1))
    return dict(data, pending={"approval_id": row.approval_id, "reason": row.scope["reason"]} if row else None)
