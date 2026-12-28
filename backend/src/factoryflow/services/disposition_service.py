"""出库余量处置。已发事实不改写，已拣未发不得直接释放。"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import digest_scope
from factoryflow.audit import record_audit
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.models import InventoryIdentity, Product
from factoryflow.domain.outbound import (
    OUTBOUND_TERMINAL, OutboundDisposition, OutboundOrder, Shipment,
)
from factoryflow.domain.reservation import ACTIVE_GROUP_STATES
from factoryflow.domain.task import TASK_OPEN, TaskLine, WarehouseTask
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_outbound_resources
from factoryflow.services import reservation_service
from factoryflow.services.document_review_service import _author, _snapshot, guard_release
from factoryflow.services.locks import acquire_admin_lock
from factoryflow.services.outbound_service import _lock_order, _now

ZERO = Decimal(0)


def _verify(condition):
    if not condition:
        raise ConflictError("原单、分配、预占、暂存与实发不一致，请先核查原始记录。")


def _shipment_totals(session, order, bindings):
    by_binding = defaultdict(Decimal)
    records = []
    for shipment in session.scalars(select(Shipment).where(
            Shipment.outbound_order_id == order.id).order_by(Shipment.id)):
        if shipment.warehouse_id != order.warehouse_id:
            raise ScopeViolation("发运仓库与原单不一致。")
        if shipment.state == "draft":
            raise ConflictError("有未决发运草稿，请先核对并处理。")
        if shipment.state == "cancelled":
            continue
        _verify(shipment.state == "shipped" and shipment.shipped_at and shipment.lines)
        for row in shipment.lines:
            b = bindings.get(row.binding_id)
            _verify(b and row.state == "shipped" and row.identity_id == b.identity_id
                    and row.hu_id == b.hu_id and row.uom == b.uom)
            by_binding[b.id] += row.qty
            records.append([shipment.id, row.id, b.id, str(row.qty)])
    return by_binding, records


def _facts(session, scope, order, action):
    resources = authorize_outbound_resources(session, scope, order_id=order.id)
    lines = sorted(resources["lines"], key=lambda row: row.line_no)
    allocations = {a.id: a for a in resources["allocations"] if a.state != "released"}
    bindings = {b.id: b for b in resources["bindings"] if b.state != "released"}
    if not lines or any(line.waived_qty for line in lines):
        raise ConflictError("没有可处置的剩余需求。")
    if action == "reopen":
        if order.state not in ("closed", "shipped"):
            raise ConflictError("只有历史误完结单据允许恢复。")
    elif order.state in OUTBOUND_TERMINAL:
        raise ConflictError("单据已结束，请刷新。")
    if action in ("stop", "reopen") and not (
            any(line.shipped_qty > 0 for line in lines) and any(line.shipped_qty < line.qty for line in lines)):
        raise ConflictError("请核对原单，只有已发出部分货物且存在余量才可处理。")
    if action == "stop" and order.state != "partially_shipped":
        raise ConflictError("请先核实部分发运状态。")
    if session.scalar(select(WarehouseTask.id).join(TaskLine).where(
            TaskLine.outbound_allocation_id.in_(allocations.keys()), WarehouseTask.state.in_(TASK_OPEN))):
        raise ConflictError("仍有在办拣货，请先在任务中心完成或取消。")
    actual, shipments = _shipment_totals(session, order, bindings)
    grouped = defaultdict(list)
    staged, sent = defaultdict(Decimal), defaultdict(Decimal)
    pending = []
    staged_claims = defaultdict(Decimal)
    for b in bindings.values():
        a = allocations.get(b.allocation_id)
        _verify(a and a.order_line_id == b.outbound_line_id and actual[b.id] == b.shipped_qty
                and b.uom == a.uom and b.qty >= b.shipped_qty)
        if b.remaining:
            if action != "putback":
                raise ConflictError("现场仍有已拣未发货物，请先处理暂存、包装和实际发运。")
            _verify(b.state == ("partially_shipped" if b.shipped_qty else "bound") and a.reservation_group_id)
            if b.packing_unit_id:
                raise ConflictError("请先撤装未发货物，再退拣回库。")
            pending.append(b)
            staged_claims[(a.id, b.staging_location_id, b.identity_id)] += b.remaining
        else:
            _verify(b.state == "fulfilled")
        staged[a.id] += b.qty
        sent[a.id] += b.shipped_qty
    groups = {g.id: g for g in resources["groups"]}
    stock, pieces, targets = [], [], []
    held = defaultdict(Decimal)
    for a in sorted(allocations.values(), key=lambda row: row.id):
        grouped[a.order_line_id].append(a)
        _verify(a.qty >= a.picked_qty == staged[a.id] and sent[a.id] == a.shipped_qty)
        stock.append([a.id, a.state, a.identity_id, a.location_id, a.hu_id, str(a.qty),
                      str(a.picked_qty), str(a.shipped_qty), a.reservation_group_id])
        if a.state == "allocated":
            _verify(a.reservation_group_id is None and not a.picked_qty)
            targets.append(a)
            continue
        group = groups.get(a.reservation_group_id)
        _verify(group and group.allocated_qty == a.qty)
        for part in sorted(group.allocations, key=lambda row: row.id):
            pieces.append([part.id, part.identity_id, part.location_id, part.state,
                           str(part.qty), str(part.fulfilled_qty)])
            if part.state == "open":
                # The claim stays on its own identity while it waits at the allocation's place;
                # after a partial pick from a container the slice follows the loose stock that
                # the pick really staged, which is proved by the binding at that place.
                at_home = part.location_id == a.location_id
                _verify(group.state in ACTIVE_GROUP_STATES and part.remaining > 0
                        and (part.identity_id == a.identity_id or (
                            not at_home and staged_claims.get(
                                (a.id, part.location_id, part.identity_id), 0) >= part.remaining)))
                if not at_home:
                    _verify(staged_claims.pop((a.id, part.location_id, part.identity_id), None) == part.remaining)
                held[a.id] += part.remaining
        _verify(held[a.id] + a.shipped_qty == a.qty)
        if action == "stop" and held[a.id]:
            targets.append(a)
    _verify(not staged_claims)
    if action == "discard_plan" and not targets:
        raise ConflictError("没有可放弃的未预占计划，请刷新。")
    preview = []
    for line in lines:
        product = session.get(Product, line.product_id)
        if not product or product.owner_id not in (None, order.owner_id):
            raise ScopeViolation("物料不属于本单。")
        rows = grouped[line.id]
        for a in rows:
            identity = session.get(InventoryIdentity, a.identity_id)
            _verify(identity.product_id == line.product_id and identity.uom == a.uom == line.uom)
        _verify(sum((a.qty for a in rows), ZERO) == line.allocated_qty <= line.qty
                and sum((a.shipped_qty for a in rows), ZERO) == line.shipped_qty
                and sum((a.picked_qty for a in rows), ZERO) == line.picked_qty)
        preview.append(dict(line_no=line.line_no, sku=product.sku, uom=line.uom, qty=str(line.qty),
                            shipped=str(line.shipped_qty), remaining=str(line.qty - line.shipped_qty),
                            unreserved=str(sum((a.qty for a in rows if a.state == "allocated"), ZERO)),
                            held=str(sum((held[a.id] for a in rows), ZERO))))
    snapshot = dict(action=action, order_id=order.id, intent=_snapshot("outbound", order),
                    state=order.state, previous_close=order.closed_at.isoformat() if order.closed_at else None,
                    shipments=shipments, stock=stock, pieces=pieces, lines=preview)
    return snapshot, pending if action == "putback" else targets


def dispose(session, scope, actor, payload, *, apply):
    action = payload["action"]
    order = session.get(OutboundOrder, payload["order_id"])
    if not order:
        raise ScopeViolation("单据不可用。")
    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)
    if apply:
        acquire_admin_lock(session)
        _lock_order(session, order, scope)
        _author(session, actor, "outbound.cancel", order.warehouse_id, order.owner_id)
        _author(session, actor, "outbound.read", order.warehouse_id, order.owner_id)
    snapshot, targets = _facts(session, scope, order, action)
    digest = digest_scope(snapshot)
    if not apply:
        return dict(order_no=order.order_no, lines=snapshot["lines"], digest=digest)
    if digest != payload["digest"]:
        raise ConflictError("发运、需求或占用已变化，请重新预览。")
    reason = payload["reason"].strip()
    if not reason:
        raise ValidationError("请填写业务处置依据。")
    if action == "reopen":
        order.state = "partially_shipped"
        order.closed_at = None
        for line in order.lines:
            if line.shipped_qty == line.qty:
                line.state = "shipped"
            elif line.shipped_qty:
                line.state = "partially_shipped"
            else:
                line.state = "allocated" if line.allocated_qty == line.qty else "partially_allocated"
    guard_release(session, "outbound", order, actor, scope)
    released = []
    for a in targets:
        if a.reservation_group_id is not None:
            group = reservation_service.release(session, group_id=a.reservation_group_id,
                command_ref=f"stop:{order.id}:{a.id}", reason="remainder", warehouse_id=order.warehouse_id)
            _verify(group.id == a.reservation_group_id and group.state == "released" and not any(
                piece.state == "open" and piece.remaining > 0 for piece in group.allocations))
            released.append(group.id)
        a.state = "released"
        if a.dock_demand_id:
            from factoryflow.services.crossdock import reconcile_demand
            reconcile_demand(session, a, actor)
    if action == "stop":
        for line in order.lines:
            line.waived_qty = line.qty - line.shipped_qty
            if line.waived_qty:
                line.state = "cancelled"
        order.state, order.closed_at = "closed", _now()
    elif action == "discard_plan":
        for line in order.lines:
            line.allocated_qty -= sum((a.qty for a in targets if a.order_line_id == line.id), ZERO)
            line.short_qty = line.qty - line.allocated_qty
            if line.short_qty and not line.shipped_qty:
                line.state = "partially_allocated"
        if order.state != "partially_shipped":
            order.state = "partially_allocated"
    session.add(OutboundDisposition(order_id=order.id, action=action, digest=digest,
                                    snapshot=snapshot, actor=actor, reason=reason))
    session.flush()
    record_audit(session, action="outbound." + action, entity_type="outbound_order",
                 entity_id=order.id, actor_id=actor, actor_type="user",
                 metadata={"digest": digest, "reason": reason, "released_groups": released,
                           "order_no": order.order_no, "state": order.state})
    return dict(order_no=order.order_no, state=order.state, action=action, lines=snapshot["lines"])
