"""实物退拣回原位，保留原单占用及已经完成的发运。"""
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import digest_scope
from factoryflow.audit import record_audit
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Lot, Serial
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.outbound import OutboundAllocation, OutboundDisposition, OutboundOrder, OutboundLine
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.task import TaskLine
from factoryflow.security import ScopeViolation
from factoryflow.services import hu_service, inventory_service, stack_service, task_service
from factoryflow.services.disposition_service import _facts, _verify
from factoryflow.services.document_review_service import _author, guard_release
from factoryflow.services.locks import acquire_admin_lock
from factoryflow.services.outbound_service import _lock_order, _move_reservation_slice

PERMISSIONS = ("outbound.read", "outbound.cancel", "task.execute", "task.post")


def _same_goods(session, allocation_identity_id: int, binding_identity_id: int) -> bool:
    """The two identities carry the same goods (owner, product, unit, lot, serial, quality)."""
    from factoryflow.services import packing_unit_service

    old = session.get(InventoryIdentity, allocation_identity_id)
    new = session.get(InventoryIdentity, binding_identity_id)
    return (old is not None and new is not None
            and packing_unit_service._goods_key(old) == packing_unit_service._goods_key(new))


def _plan(session, order, bindings):
    if not bindings:
        raise ConflictError("没有可退回的未发暂存实物。")
    records, moves = [], []
    for number, b in enumerate(sorted(bindings, key=lambda row: row.id), 1):
        a = session.get(OutboundAllocation, b.allocation_id)
        line = session.get(OutboundLine, b.outbound_line_id)
        source, target = session.get(Location, b.staging_location_id), session.get(Location, a.location_id)
        identity = session.get(InventoryIdentity, b.identity_id)
        # A whole container was staged as itself; a partial pick staged loose pieces that came
        # off that container, so the binding names the loose sibling of the allocation identity.
        same_container = (a.identity_id == b.identity_id and identity.hu_id == a.hu_id == b.hu_id)
        split_off = (b.hu_id is None and a.hu_id is not None and identity.hu_id is None
                     and _same_goods(session, a.identity_id, b.identity_id))
        _verify((same_container or split_off)
                and b.staging_location_id == order.staging_location_id and b.remaining > 0
                and identity.quality_status == "AVAILABLE" and source.active)
        # A whole container staged as itself must still be standing at the stage alone. Pieces
        # that came off a container go back onto it, so the operator scans that container; it
        # stays at the original place by definition and is checked there before the move.
        if target.kind == "dock":
            from factoryflow.services.crossdock import require_origin
            require_origin(session, a, target)
        hu_id = b.hu_id or a.hu_id
        hu = session.get(HandlingUnit, hu_id) if hu_id else None
        if same_container and hu and (
                hu.location_id != source.id or hu.parent_hu_id
                or list(hu_service.descendants(session, hu))):
            raise ConflictError("请先核对整托位置和嵌套关系，不能连带移动其他货物。")
        item = {"step": number, "line_no": line.line_no, "sku": session.get(Product, line.product_id).sku,
                "from_code": source.code, "to_code": target.code, "qty": str(b.remaining), "uom": b.uom,
                "hu_code": hu.code if hu else None,
                "lot_code": session.get(Lot, identity.lot_id).code if identity.lot_id else None,
                "serial_no": session.get(Serial, identity.serial_id).serial_no if identity.serial_id else None}
        # The posting reference names what really moves: a whole container, or one binding's
        # pieces (loose stock, or pieces returning onto their own container).
        if b.hu_id is not None:
            ref = f"putback:{order.id}:hu:{b.hu_id}"
            ref += f":{min(other.id for other in bindings if other.hu_id == b.hu_id)}"
        else:
            ref = f"putback:{order.id}:binding:{b.id}"
        records.append(dict(item, binding=b.id, identity=b.identity_id, allocation=a.id, group=a.reservation_group_id,
                            original_qty=str(b.qty), shipped=str(b.shipped_qty), posting_ref=ref))
        # 使用现场行承载物理校验的输入，不插入虚构的上架任务。
        move = TaskLine(outbound_allocation_id=a.id, line_no=number, identity_id=identity.id, from_location_id=source.id,
                        actual_to_location_id=target.id, hu_id=b.hu_id, qty=b.remaining,
                        confirmed_qty=b.remaining, uom=b.uom)
        moves.append((move, identity, target, b, a, line, ref, split_off))
    return records, moves


def _scan(record):
    return {k: record[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no") if record[k] is not None}


def _match(records, observed):
    if len(records) != len(observed):
        raise ValidationError("请逐项确认全部退回实物。")
    for record, actual in zip(records, sorted(observed, key=lambda row: row["step"]), strict=True):
        if Decimal(actual["qty"]) != Decimal(record["qty"]) or {**actual, "qty": record["qty"]} != _scan(record):
            raise ConflictError(f"退拣第 {record['step']} 项实数、货位、载具或序列不符，请核实。")


def _preflight(session, order, moves, *, lock):
    groups = task_service._plan_hu_moves(session, [m[0] for m in moves], task_no=order.order_no)
    arriving = defaultdict(list)
    required = defaultdict(Decimal)
    for move, identity, target, b, a, line, ref, split in moves:
        arriving[target.id].append((move, identity, target))
        required[(move.from_location_id, identity.id)] += move.qty
        if identity.serial_id and move.qty != 1:
            raise ConflictError("序列实物必须逐件核实。")
        if b.hu_id:
            hu = groups[b.hu_id].hu
            hu_service.assert_content_changeable(session, hu)
            stack_service.assert_reachable(session, hu)
        for location in (move.from_location_id, target.id):
            stmt = select(StockBalance).where(StockBalance.location_id == location,
                                              StockBalance.identity_id == identity.id)
            row = session.scalar(stmt.with_for_update() if lock else stmt)
            if (row and row.held) or inventory_service.scope_gate(
                    session, location_id=location, identity_id=identity.id).blocked:
                raise ConflictError("实物或货位已冻结，请先核实冻结原因。")
            if location == move.from_location_id:
                total = required[(location, identity.id)]
                if not row or row.on_hand < total or row.reserved < total:
                    raise ConflictError("暂存实物或预占不足，请核对原单。")
        task_service._validate_identity_rules(session, line=move, identity=identity, qty=move.qty)
    for rows in arriving.values():
        first, identity, target = rows[0]
        task_service._validate_location_rules(
            session, line=first, identity=identity, target=target,
            qty=sum(item[0].qty for item in rows), identities=[item[1] for item in rows])
    for move, identity, target, b, a, line, ref, split in moves:
        task_service._validate_physical(session, location=target, hu_id=b.hu_id, identity=identity,
                                        qty=move.qty, uom=move.uom)
    return groups


def _execute(session, order, moves, actor, reason, groups):
    handled = set()
    for move, identity, target, b, a, line, ref, split in moves:
        if b.hu_id is not None:
            if b.hu_id not in handled:
                group = groups[b.hu_id]
                task_service._validate_location_rules(
                    session, line=move, identity=identity, target=target, qty=group.total_qty,
                    identities=[session.get(InventoryIdentity, r.identity_id) for r in group.lines])
                hu_service.move(session, hu=group.hu, to_location_id=target.id, command_ref=ref, actor=actor,
                                movement_type="pick_reverse", reason=reason)
                handled.add(b.hu_id)
        elif split:
            # Pieces picked off a container return onto it (shared with order cancellation).
            from factoryflow.services.outbound_service import return_split_to_container

            return_split_to_container(
                session, binding=b, allocation=a, identity=identity, qty=move.qty,
                actor=actor, note=f"退拣 {order.order_no}", command_ref=ref)
        else:
            task_service._validate_placement(session, line=move, identity=identity, target=target, qty=move.qty)
            common = dict(product_id=identity.product_id, identity_id=identity.id, uom=b.uom,
                          movement_type="pick_reverse", actor=actor, note=f"退拣 {order.order_no}")
            posting = [PostingLine(location_id=move.from_location_id, qty_change=-move.qty, **common),
                       PostingLine(location_id=target.id, qty_change=move.qty, **common)]
            post(session, command_ref=ref, payload_hash=compute_payload_hash(posting), lines=posting, conserving=True)
            _move_reservation_slice(session, from_location_id=move.from_location_id, identity_id=identity.id,
                                    to_location_id=target.id, qty=move.qty, group_id=a.reservation_group_id)
        a.picked_qty -= move.qty
        a.state = "reserved"
        if a.dock_demand_id:
            from factoryflow.services.crossdock import reconcile_demand
            reconcile_demand(session, a, actor)
        line.picked_qty -= move.qty
        line.state = "partially_shipped" if line.shipped_qty else (
            "allocated" if line.allocated_qty == line.qty else "partially_allocated")
        if b.shipped_qty:
            b.qty = b.shipped_qty
            b.state = "fulfilled"
        else:
            b.state = "released"
        session.flush()
    order.state = "partially_shipped" if any(r.shipped_qty for r in order.lines) else (
        "allocated" if all(r.allocated_qty == r.qty for r in order.lines) else "partially_allocated")
    session.flush()


def process(session, scope, actor, payload, *, apply):
    order = session.get(OutboundOrder, payload["order_id"])
    if not order:
        raise ScopeViolation("单据不可用。")
    scope.assert_warehouse(order.warehouse_id)
    scope.assert_owner(order.owner_id)
    if apply:
        acquire_admin_lock(session)
        _lock_order(session, order, scope)
        for permission in PERMISSIONS:
            _author(session, actor, permission, order.warehouse_id, order.owner_id)
        task_service._lock_target_locations(session, session.scalars(
            select(OutboundAllocation.location_id).join(OutboundLine).where(OutboundLine.order_id == order.id)))
        session.expire_all()
    snapshot, bindings = _facts(session, scope, order, "putback")
    records, moves = _plan(session, order, bindings)
    groups = _preflight(session, order, moves, lock=apply)
    snapshot["returns"] = records
    digest = digest_scope(snapshot)
    result = dict(order_no=order.order_no, digest=digest,
                  returns=[public_item(row) for row in records])
    if not apply:
        return result
    if digest != payload["digest"]:
        raise ConflictError("原单占用、实物或发运已变化，请刷新并重新核对。")
    reason = payload["reason"].strip()
    if not reason:
        raise ValidationError("请记录实际退回依据。")
    _match(records, payload["observed"])
    guard_release(session, "outbound", order, actor, scope)
    _execute(session, order, moves, actor, reason, groups)
    session.expire_all()
    _facts(session, scope, order, "reconcile")
    event = OutboundDisposition(order_id=order.id, action="putback", digest=digest, actor=actor,
                                snapshot=snapshot, reason=reason)
    session.add(event)
    session.flush()
    record_audit(session, action="outbound.putback", entity_type="outbound_order", entity_id=order.id,
                 actor_id=actor, actor_type="user", metadata={"order_no": order.order_no, "digest": digest,
                                                            "event_id": event.id, "reason": reason})
    return result


def public_item(record):
    return {key: record[key] for key in ("step", "line_no", "sku", "from_code", "to_code", "qty", "uom",
                                         "hu_code", "lot_code", "serial_no")}
