"""原仓实际收回已发出但未交付的尾量。到货量和过账量均保留。"""
from decimal import Decimal

from sqlalchemy import select

from factoryflow.audit import record_audit
from factoryflow.domain.counting import CountScope
from factoryflow.domain.models import InventoryIdentity, Location, StockLedger, PostingCommand
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.task import TaskExecution, WarehouseTask
from factoryflow.domain.transfer import TaskTransit, TransferOrder, TransferVariance
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_task, authorize_transfer_order
from factoryflow.services import inventory_service, resource_service, task_service as tasks, transfer_service as moves
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock


def locked(session, scope, data, actor, *, person):
    task_id = data.get("task_id")
    action = data["action"]
    if action in ("close", "variances"):
        order = session.get(TransferOrder, data["order_id"]) if data.get("order_id") else None
    else:
        task = session.get(WarehouseTask, task_id) if task_id else None
        order = moves._order_for_task(session, task) if task and task.kind == "transfer" else None
    if not order or order.kind != "cross_warehouse" or not order.to_warehouse_id:
        raise ScopeViolation("请选择原跨仓调拨业务。")
    pair = order.warehouse_id, order.to_warehouse_id
    for wh in pair:
        scope.assert_warehouse(wh)
    if action != "variances":
        session.flush()
        acquire_admin_lock(session)
        for wh in sorted(pair):
            acquire_scope_lock(session, wh)
        session.expire_all()
    if ((order.warehouse_id, order.to_warehouse_id) != pair or order.kind != "cross_warehouse"
            or data.get("order_id", order.id) != order.id):
        raise ScopeViolation("原调拨范围已变化。")
    authorize_transfer_order(session, scope, order)
    if action == "variances":
        return order
    if person:
        from factoryflow.services.document_review_service import _author
        owners = {session.get(InventoryIdentity, line.identity_id).owner_id for line in order.lines}
        for wh in pair:
            for owner in owners:
                for permission in ("task.execute", "task.post"):
                    _author(session, actor, permission, wh, owner)
    source = action == "return_remaining"
    if data["warehouse_id"] != pair[0 if source else 1]:
        raise ScopeViolation("请在实际接收仓库办理。")
    if action == "close":
        return order
    authorize_task(session, scope, task)
    if (task.source_type != "transfer_order" or task.source_id != str(order.id)
            or task.warehouse_id != pair[0] or task.kind != "transfer"):
        raise ScopeViolation("作业任务与原单不一致。")
    if not data.get("line_no"):
        raise ValidationError("请选择实际任务行。")
    return task


def receive_back(session, task, data, actor):
    order = moves._order_for_task(session, task)
    line = next((ln for ln in task.lines if ln.line_no == data["line_no"]), None)
    if not line or order.state != "in_progress" or task.state != "partially_posted":
        raise ConflictError("仅部分到达过账后可办理余量回仓。")
    origin = next((ln for ln in order.lines if ln.id == line.transfer_line_id), None)
    transit = session.scalar(select(TaskTransit).where(
        TaskTransit.task_line_id == line.id, TaskTransit.quantity_source == "IN_TRANSIT").with_for_update())
    if not origin or not transit or transit.state not in ("PENDING", "SHORT"):
        raise ConflictError("该行没有可回仓的在途量。")
    qty = Decimal(data.get("qty") or "0")
    reason = (data.get("reason") or "").strip()
    if not reason or not qty.is_finite() or qty <= 0 or qty != transit.qty:
        raise ValidationError("须填写实际交接凭据，并核实该行全部在途余量。")
    location = session.get(Location, origin.from_location_id)
    item = session.get(InventoryIdentity, origin.identity_id)
    if (not item or not location or location.warehouse_id != order.warehouse_id
            or line.identity_id != transit.identity_id or transit.identity_id != item.id
            or not line.uom == origin.uom == item.uom or line.product_id != item.product_id
            or line.qty != origin.qty or line.confirmed_qty != line.posted_qty
            or line.posted_qty + qty != line.qty or line.state not in ("confirmed", "in_progress")
            or not line.from_location_id == location.id == transit.from_location_id
            or transit.to_location_id != origin.to_location_id or data.get("source_code") != location.code):
        raise ConflictError("原位实扫、数量或在途身份已变化，请先核对已确认未过账的到货。")
    bucket = moves._in_transit_location(session, order.warehouse_id)
    verify_journey(session, task, line, transit, item, bucket)
    tasks._lock_target_locations(session, [location.id, bucket.id])
    from factoryflow.services.return_service import _reverse_available
    free, gate = _reverse_available(session, location_id=bucket.id, identity_id=item.id)
    if (gate != "ok" or free < qty or not location.active or location.id == bucket.id
            or inventory_service.scope_gate(session, location_id=location.id, identity_id=item.id).blocked
            or session.scalar(select(CountScope.id).where(
                CountScope.location_id == location.id, CountScope.state == "active"))
            or resource_service.stack_of(session, location_id=location.id)
            or not tasks._capacity_allows(session, location=location, qty=qty)[0]
            or not tasks._mixing_allows(session, location=location, identities=item)):
        raise ConflictError("在途可返实物不足、受保护或原位无法接收。")
    if any((line.hu_id, origin.hu_id, item.hu_id, transit.from_hu_id, transit.to_hu_id)):
        raise ConflictError("不得按单行拆回在途容器，请按完整装载单元核对交接。")
    tasks._validate_physical(session, location=location, hu_id=None, identity=item, qty=qty, uom=item.uom)
    discrepancies = session.scalars(select(TransferVariance).where(
        TransferVariance.task_line_id == line.id, TransferVariance.state == "open")).all()
    if len(discrepancies) != int(transit.state == "SHORT"):
        raise ConflictError("请核实该行差异状态。")
    for variance in discrepancies:
        if (variance.identity_id != item.id or variance.short_qty != qty
                or variance.order_id != order.id or variance.kind != "short_arrival"):
            raise ConflictError("原差异与在途实物不符。")
        variance.state = "closed"
        variance.resolved_by, variance.resolved_at = actor, moves._now()
    ref = f"transfer-back:{transit.id}"
    facts = dict(product_id=item.product_id, identity_id=item.id, uom=item.uom, movement_type="transfer_in",
                 actor=actor, task_ref=task.task_no, note=reason)
    posting = [PostingLine(location_id=bucket.id, qty_change=-qty, **facts),
               PostingLine(location_id=location.id, qty_change=qty, **facts)]
    post(session, command_ref=ref, payload_hash=compute_payload_hash(posting), lines=posting, conserving=True)
    transit.state, transit.close_reason, transit.confirmed_at = "RETURNED", reason, moves._now()
    line.state, origin.state = "posted", "completed"
    line.posted_at = moves._now()
    session.add(TaskExecution(task_line_id=line.id, kind="close", qty=qty, from_location_id=bucket.id,
                              to_location_id=location.id, actor=actor, note=reason))
    if all(ln.state == "posted" for ln in task.lines):
        task.state, task.posted_at = "posted", moves._now()
        moves._complete_order(session, task)
    session.flush()
    result = dict(task_no=task.task_no, order_no=order.order_no, line_no=line.line_no, ref=ref,
                  returned=str(qty), delivered=str(line.posted_qty), state=order.state, reason=reason)
    record_audit(session, action="transfer.returned", entity_type="task_transit", entity_id=transit.id,
                 actor_id=actor, metadata=result)
    return result

def verify_journey(session, task, line, transit, item, bucket):
    """Verify paired ledger entries against this line, including every arrival segment."""
    prefix = f"transfer:{task.task_no}:{line.line_no}:"
    out_ref = f"transfer-out:{task.task_no}:{line.line_no}"
    pairs = {}
    rows = session.execute(select(PostingCommand.command_ref, StockLedger)
        .join(StockLedger, StockLedger.command_id == PostingCommand.id)
        .where((PostingCommand.command_ref == out_ref) | PostingCommand.command_ref.startswith(
            prefix, autoescape=True)).order_by(StockLedger.id))
    for command, entry in rows:
        if (entry.identity_id, entry.uom, entry.owner_id, entry.product_id) != (
                item.id, item.uom, item.owner_id, item.product_id):
            raise ConflictError("原调拨流水身份不一致。")
        pairs.setdefault(command, []).append((entry.location_id, entry.qty_change, entry.movement_type))
    if sorted(pairs.pop(out_ref, [])) != sorted([(line.from_location_id, -line.qty, "transfer_out"),
                                                   (bucket.id, line.qty, "transfer_out")]):
        raise ConflictError("缺少唯一的原发出流水。")
    delivered = Decimal(0)
    for command, pair in pairs.items():
        receipt = sum(qty for loc, qty, movement in pair if loc == transit.to_location_id and qty > 0)
        if (receipt <= 0 or command != prefix + str(delivered.normalize())
                or sorted(pair) != sorted([(bucket.id, -receipt, "transfer"),
                                           (transit.to_location_id, receipt, "transfer")])):
            raise ConflictError("原调拨到货过账凭据不完整。")
        delivered += receipt
    if delivered != line.posted_qty:
        raise ConflictError("到货实绩与原过账数量不符。")


def lock_execution(session, task, scope, actor, permission, context):
    """所有调拨写入口在业务锁内按原任务及原单完整范围重读。"""
    order = moves._order_for_task(session, task)
    warehouses = {task.warehouse_id}
    if order and order.to_warehouse_id:
        warehouses.add(order.to_warehouse_id)
    for warehouse in warehouses:
        scope.assert_warehouse(warehouse)
    session.flush()
    acquire_admin_lock(session)
    for warehouse in sorted(warehouses):
        acquire_scope_lock(session, warehouse)
    session.expire_all()
    if (task.kind != "transfer" or task.warehouse_id not in warehouses
            or moves._order_for_task(session, task) is not order
            or (order and (order.warehouse_id != task.warehouse_id
                or order.to_warehouse_id and order.to_warehouse_id not in warehouses))):
        raise ScopeViolation("调拨单据或仓库已变化，请刷新。")
    authorize_task(session, scope, task)
    if order:
        authorize_transfer_order(session, scope, order)
    if (context and not context.delegation and context.principal.principal_type.value == "user"
            and context.principal.issuer != "static-token"):
        from factoryflow.services.document_review_service import _author
        owners = {session.get(InventoryIdentity, line.identity_id).owner_id for line in task.lines}
        for warehouse in warehouses:
            for owner in owners:
                _author(session, actor, permission, warehouse, owner)


def bucket_claims(session, bucket, line, amount, *, starting=False):
    """Legacy transfers have no split-claim history. Never guess a slice or another trip."""
    from factoryflow.domain.models import StockBalance
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup

    origin = line.from_location_id if starting else bucket.id
    qty = Decimal(amount)
    locs = {origin, bucket.id}
    balances = {b.location_id: b for b in session.scalars(select(StockBalance).where(
        StockBalance.location_id.in_(locs), StockBalance.identity_id == line.identity_id
    ).order_by(StockBalance.location_id).with_for_update())}
    current = balances.get(origin)
    in_transit = balances.get(bucket.id)
    claims = list(session.scalars(select(ReservationAllocation)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(ReservationAllocation.location_id == origin,
               ReservationAllocation.identity_id == line.identity_id,
               ReservationAllocation.qty > ReservationAllocation.fulfilled_qty,
               ReservationGroup.state.in_(("open", "partially_fulfilled")))
        .order_by(ReservationAllocation.id).with_for_update()))
    required = sum((a.remaining for a in claims), Decimal(0))
    if not current or current.reserved != required or current.on_hand - current.held < qty:
        raise ConflictError("在库实物与预占、冻结数量不符，请核查原始占用。")
    if qty < required:
        raise ConflictError(f"本次须完整携带预占 {required} {line.uom}，请先核对原订单。")
    if starting:
        available = moves.executable_quantity(session, location_id=origin, identity_id=line.identity_id,
                                             exclude_line_id=line.id)
        if (available["protected_reserved_by_others"]
                or qty > available["available_free"] + available["available_reserved"]):
            raise ConflictError("本次发出与已开始的其他搬运保护冲突。")
        if in_transit and (in_transit.reserved or required and in_transit.on_hand):
            raise ConflictError("同一身份还有未结在途业务，不能混合预占。")
    elif required and in_transit.on_hand != line.qty - line.posted_qty:
        raise ConflictError("预占无法唯一归属到当前在途行。")
    return claims


def before_cancel(session, task, line, transit, item, bucket):
    origin = session.get(Location, line.from_location_id)
    if (transit.identity_id != item.id or item.hu_id != line.hu_id or transit.qty != line.qty
            or origin.id != transit.from_location_id or origin.warehouse_id != task.warehouse_id
            or item.uom != line.uom or item.product_id != line.product_id):
        raise ConflictError("原发出身份或数量不符。")
    verify_journey(session, task, line, transit, item, bucket)
    tasks._lock_target_locations(session, [origin.id, bucket.id])
    claims = bucket_claims(session, bucket, line, transit.qty)
    if (not origin.active or inventory_service.scope_gate(
            session, location_id=origin.id, identity_id=item.id).blocked
            or inventory_service.scope_gate(session, location_id=bucket.id, identity_id=item.id).blocked
            or session.scalar(select(CountScope.id).where(
                CountScope.location_id.in_([origin.id, bucket.id]), CountScope.state == "active"))
            or not tasks._capacity_allows(session, location=origin, qty=transit.qty)[0]
            or not tasks._mixing_allows(session, location=origin, identities=item)):
        raise ConflictError("原位或在途实物受保护，或原位无法重新接收。")
    tasks._validate_physical(session, location=origin, hu_id=item.hu_id, identity=item,
                             qty=transit.qty, uom=line.uom)
    return claims
