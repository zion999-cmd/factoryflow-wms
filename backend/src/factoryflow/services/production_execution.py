"""生产工单批次作业。发料与消耗只在责任模式约定的一个节点出账。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.audit import record_audit
from factoryflow.domain.hu import HandlingUnit
from factoryflow.services.inventory_service import identity_labels as _facts
from factoryflow.domain.models import InventoryIdentity as Identity, Location
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.production import ProductionEvent as Event, ProductionOrder as Order
from factoryflow.domain.reservation import ReservationAllocation as Piece, ReservationGroup as Group
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_task
from factoryflow.services import document_review_service as review, hu_service, inventory_service
from factoryflow.services import production_progress as progress, production_reservation as reserved
from factoryflow.services import production_service, reservation_service, task_service as tasks
from factoryflow.services.outbound_service import _assert_pick_reachable, _staged_identity
from factoryflow.services.staging_pack_service import _balance, transfer_claim

PERMISSIONS = ("production.write", "stock.read", "task.execute", "task.write", "task.post")


def _check_task(session, scope, order, events):
    first = events[0]
    task = session.get(WarehouseTask, first.task_id)
    line = next((line for line in order.lines if line.id == first.line_id), None)
    if (not line or not task or task.kind != "production" or task.source_type != reserved.SOURCE
            or task.source_id != str(line.id) or task.warehouse_id != order.warehouse_id or len(task.lines) != 1
            or any((e.warehouse_id, e.owner_id, e.group_id, e.line_id) != (
                order.warehouse_id, order.owner_id, first.group_id, line.id) for e in events)):
        raise ScopeViolation("请核对原工单与备料任务。")
    authorize_task(session, scope, task)
    item, = task.lines
    identity = session.get(Identity, item.identity_id)
    source = session.get(Location, item.from_location_id)
    group = session.get(Group, first.group_id)
    if (not identity or identity.owner_id != order.owner_id or not source or source.warehouse_id != order.warehouse_id
            or not group or group.source_type != reserved.SOURCE or group.source_id != str(line.id)
            or identity.product_id != line.product_id or item.product_id != line.product_id
            or item.uom != identity.uom or item.uom != line.uom or item.hu_id != identity.hu_id
            or item.suggested_location_id != order.location_id or item.qty != first.qty
            or (task.state == "posted" and item.actual_to_location_id != order.location_id)):
        raise ScopeViolation("物料、来源或供料位置与工单不符。")
    return task, line, item, identity, source


def view(session, scope, key):
    order = review._document(session, scope, "production", key["order_id"])
    from factoryflow.services.locks import acquire_scope_lock
    wh, owner = order.warehouse_id, order.owner_id
    acquire_scope_lock(session, wh)
    session.expire_all()
    order = review._document(session, scope, "production", key["order_id"])
    if (order.version, order.warehouse_id, order.owner_id) != (key["version"], wh, owner):
        raise ConflictError("请刷新工单后再核对备料。")
    positions = []
    stmt = reserved.claims(wh, owner).where(Order.id == order.id)
    for row in session.execute(stmt.order_by(Piece.id)):
        _, line, _, piece, identity, place = row
        usable = reserved.verify(session, scope, *row)
        free = progress.unplanned(session, piece)
        if free:
            positions.append({"piece_id": piece.id, "from_location": place.code, "qty": str(free),
                "usable": usable, "sku": production_service.product_for(session, owner, line.product_id, False).sku,
                "uom": line.uom, **_facts(session, identity)})
    feeds = []
    for events in progress.batches(session, line_ids=[line.id for line in order.lines]).values():
        task, line, item, identity, source = _check_task(session, scope, order, events)
        state, remaining = progress.progress(events)
        if state == "handover" and order.custody == "mes":
            from factoryflow.services.production_notice import budget
            remaining -= budget(session, task.id)
            if remaining == 0:
                state = "committed"
        feeds.append({"task_id": task.id, "task_no": task.task_no, "state": state, "qty": str(item.qty),
                      "remaining": str(remaining), "from_location": source.code, "uom": item.uom,
                      "sku": production_service.product_for(session, owner, line.product_id, False).sku,
                      **_facts(session, identity), "events": [
                          {"event_no": e.event_no, "action": e.action, "qty": str(e.qty),
                           "issued": str(e.issued_qty), "at": e.at.isoformat(), "actor": e.actor, "note": e.note}
                          for e in events]})
    return {"positions": positions, "feeds": feeds[::-1]}


def _move(session, item, identity, source, target, piece, qty, actor, ref, returning):
    if source.id == target.id:
        return
    tasks._lock_target_locations(session, [source.id, target.id])
    destination = identity
    if returning and identity.hu_id:
        hu = session.get(HandlingUnit, identity.hu_id)
        if hu.location_id != source.id or hu.parent_hu_id or hu_service.descendants(session, hu):
            raise ConflictError("请先核实原托位置和嵌套关系。")
        if hu_service.content_total(session, hu, include_nested=True) > qty:
            from factoryflow.services.packing_unit_service import live_unit_state

            hu_service.assert_content_changeable(session, hu)
            if live_unit_state(session, hu):
                raise ConflictError("发运包装不能作为生产退料来源。")
            destination = _staged_identity(session, identity)
    if not target.active or inventory_service.scope_gate(
            session, location_id=target.id, identity_id=destination.id).blocked:
        raise ConflictError("供料或退回位置暂不可用。")
    ok, reason = tasks._capacity_allows(session, location=target, qty=qty)
    if not ok or not tasks._mixing_allows(session, location=target, identities=destination):
        raise ConflictError("请核对目标容量及混放规则。")
    tasks._validate_physical(session, location=target, hu_id=destination.hu_id,
                             identity=destination, qty=qty, uom=item.uom)
    movement = "production_return" if returning else "production_supply"
    if destination.hu_id:
        hu = session.get(HandlingUnit, identity.hu_id)
        if (hu.location_id != source.id or hu.parent_hu_id or hu_service.descendants(session, hu)
                or hu_service.content_total(session, hu, include_nested=True) != qty):
            raise ConflictError("须按单一物料整托搬运，请先核实容器及拆分需求。")
        hu_service.move(session, hu=hu, to_location_id=target.id, command_ref=ref, actor=actor,
                        movement_type=movement, reason="生产余料回库" if returning else "原工单供料")
        return
    from factoryflow.services.resource_service import stack_of
    if any(stack_of(session, location_id=loc.id) for loc in (source, target)):
        raise ConflictError("堆叠位须通过整托搬运，不能按散件移动。")
    common = dict(product_id=item.product_id, uom=item.uom, movement_type=movement,
                  actor=actor, task_ref=item.task.task_no)
    posting = [PostingLine(location_id=source.id, identity_id=identity.id, hu_id=identity.hu_id, qty_change=-qty, **common),
               PostingLine(location_id=target.id, identity_id=destination.id, qty_change=qty, **common)]
    post(session, command_ref=ref, payload_hash=compute_payload_hash(posting), lines=posting, conserving=True)
    transfer_claim(session, source=_balance(session, source.id, identity.id),
                   target=_balance(session, target.id, destination.id), qty=qty, piece=piece)


def _confirm(session, task, item, actor, destination, qty, note):
    tasks.start_task(session, task.id, actor=actor)
    item.confirmed_qty, item.actual_to_location_id = qty, destination
    item.confirmed_at = task.confirmed_at = tasks._now()
    item.state = "confirmed"
    session.add(TaskExecution(task_line_id=item.id, kind="confirm", actor=actor, qty=qty,
                              from_location_id=item.from_location_id, to_location_id=destination, note=note))
    tasks._transition(task, "confirmed")
    session.flush()


def _quantity(session, order, line, qty):
    product = production_service.product_for(session, order.owner_id, line.product_id)
    if (qty <= 0 or line.uom != product.uom or ((product.serial_controlled or not product.decimals_allowed)
                                                and qty % 1)):
        raise ValidationError("请使用物料允许的基本单位和正数数量。")


def _prepare(session, scope, order, data, actor, target, qty):
    stmt = reserved.claims(order.warehouse_id, order.owner_id).where(
        Order.id == order.id, Piece.id == data["piece_id"])
    row = session.execute(stmt).one_or_none()
    if not row:
        raise ScopeViolation("当前工单无该备料来源。")
    _, line, group, piece, identity, place = row
    _quantity(session, order, line, qty)
    if not reserved.verify(session, scope, *row) or qty > progress.unplanned(session, piece):
        raise ConflictError("占用受阻或已有任务，请刷新工单并核对来源。")
    if identity.hu_id and target.id != place.id:
        hu = session.get(HandlingUnit, identity.hu_id)
        if hu.parent_hu_id or hu_service.descendants(session, hu) or hu_service.content_total(
                session, hu, include_nested=True) != qty:
            raise ConflictError("备料须能整托搬运，请先核对实物。")
    task = WarehouseTask(task_no=f"PM-{order.id}-{order.version}", kind="production",
        source_type=reserved.SOURCE, source_id=str(line.id), warehouse_id=order.warehouse_id,
        priority=10 if order.priority == "urgent" else 100, lines=[TaskLine(
            line_no=1, product_id=line.product_id, identity_id=identity.id, hu_id=identity.hu_id,
            qty=qty, uom=line.uom, from_location_id=place.id, suggested_location_id=target.id)])
    session.add(task)
    session.flush()
    authorize_task(session, scope, task)
    tasks.assign_task(session, task.id, actor=actor, assignee=actor, scope=scope)
    return task, line, group.id, D(0)


def _perform(session, scope, order, data, actor, target, qty):
    action = data["action"]
    events = list(session.scalars(select(Event).where(
        Event.task_id == data["task_id"], Event.line_id.in_([line.id for line in order.lines]),
        Event.owner_id == order.owner_id, Event.warehouse_id == order.warehouse_id).order_by(Event.id)))
    if not events:
        raise ScopeViolation("请选择本单的备料任务。")
    task, line, item, identity, origin = _check_task(session, scope, order, events)
    group_id = events[0].group_id
    state, left = progress.progress(events)
    allowed = {"prepare": {"withdraw", "deliver"}, "deliver": {"handover", "return"},
               "handover": {"consume", "return"} if order.custody == "wms" else {"consume"}}
    if (action not in allowed.get(state, ()) or qty > left
            or (action in ("deliver", "withdraw", "handover") and qty != left)
            or task.state != ("assigned" if state == "prepare" else "posted")):
        raise ConflictError("作业状态或剩余量已变化，请重新核对任务。")
    if action == "withdraw":
        if not data["note"].strip():
            raise ValidationError("请说明撤销原因。")
        tasks.cancel_task(session, task.id, reason=data["note"], actor=actor, scope=scope)
        return task, line, group_id, D(0)
    _quantity(session, order, line, qty)
    facts = _facts(session, identity)
    if facts["serial"] and (qty != 1 or data.get("serial") != facts["serial"]):
        raise ConflictError("请扫描本次实际使用的序列件。")
    if action == "consume" and order.custody == "mes":
        from factoryflow.services.production_notice import budget
        if qty > left - budget(session, task.id):
            raise ConflictError("已通知退回的数量不可再登记消耗，请核对退料单。")
        return task, line, group_id, D(0)
    position = origin if state == "prepare" else target
    row = session.execute(reserved.claims(order.warehouse_id, order.owner_id).where(
        Order.id == order.id, Group.id == group_id, Piece.identity_id == item.identity_id,
        Piece.location_id == position.id)).one_or_none()
    if not row or row[3].remaining < left or not reserved.verify(session, scope, *row):
        raise ConflictError("实际占用、效期或可作业状态已变化，请核对后重试。")
    piece = row[3]
    progress.unplanned(session, piece)
    _assert_pick_reachable(session, item)
    if identity.hu_id:
        hu = session.get(HandlingUnit, identity.hu_id)
        if hu.parent_hu_id or hu.location_id != position.id:
            raise ConflictError("请核实容器位置和嵌套关系。")
    ref = f"production:{order.id}:{order.version}"
    issued = D(0)
    if action == "deliver":
        if data["destination"] != target.code:
            raise ConflictError("实扫供料点与工单不符。")
        _confirm(session, task, item, actor, target.id, qty, data["event_no"])
        _move(session, item, identity, origin, target, piece, qty, actor, ref, False)
        tasks._mark_line_posted(session, item, qty=qty, to_location_id=target.id, actor=actor)
        tasks._transition(task, "posted")
        task.posted_at = tasks._now()
    elif action == "return":
        if data["destination"] != origin.code or not data["note"].strip():
            raise ConflictError("请核对实际退料位置并说明退回原因。")
        _move(session, item, identity, target, origin, piece, qty, actor, ref, True)
    elif action == "consume" or order.custody == "mes":
        issued = qty
        posting = [PostingLine(location_id=target.id, product_id=line.product_id, uom=line.uom,
            identity_id=identity.id, hu_id=identity.hu_id, qty_change=-qty, actor=actor,
            movement_type="production_" + action, task_ref=task.task_no, note=data["event_no"])]
        post(session, command_ref=ref, payload_hash=compute_payload_hash(posting), lines=posting)
        reservation_service.fulfil(session, allocation_id=piece.id, qty=qty, warehouse_id=order.warehouse_id)
    return task, line, group_id, issued


def apply(session, scope, actor, data):
    order = review._document(session, scope, "production", data["order_id"])
    wh, owner = order.warehouse_id, order.owner_id
    review._lock(session, wh)
    order = review._document(session, scope, "production", data["order_id"])
    if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, data["version"]) or order.state != "released":
        raise ConflictError("工单已变动，请核对最新需求。")
    for permission in PERMISSIONS:
        review._author(session, actor, permission, wh, owner)
    action = data["action"]
    if action in ("prepare", "deliver", "handover") and progress.stopped(session, order.id):
        raise ConflictError("工单已停供，请撤销未送达任务或退回未交接物料。")
    target = production_service._location(session, wh, owner, order.location_id, action != "withdraw")
    number = data["event_no"].strip()
    if not number or session.scalar(select(Event.id).where(
            Event.warehouse_id == wh, Event.owner_id == owner, Event.event_no == number)):
        raise ConflictError("请使用唯一现场凭据号，重复提交请核对原记录。")
    qty = D(data["qty"])
    method = _prepare if action == "prepare" else _perform
    task, line, group_id, issued = method(session, scope, order, data, actor, target, qty)
    session.add(Event(warehouse_id=wh, owner_id=owner, line_id=line.id, group_id=group_id,
        task_id=task.id, action=action, qty=qty, issued_qty=issued, event_no=number, actor=actor, note=data.get("note")))
    order.version += 1
    session.flush()
    result = {"version": order.version, "order_no": order.order_no, "task_id": task.id,
              "task_no": task.task_no, "event_no": number, "action": action, "qty": str(qty), "issued": str(issued)}
    record_audit(session, action="production." + action, entity_type="production_order", entity_id=order.id,
                 actor_type="user", actor_id=actor, metadata=result)
    return result
