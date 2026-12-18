"""按工单行预占、追加和撤销。数量来自 ReservationGroup 的真实切片。"""
from collections import defaultdict
from decimal import Decimal as D

from sqlalchemy import String, select

from factoryflow.audit import record_audit
from factoryflow.domain.masterdata import Lot, Serial
from factoryflow.domain.models import InventoryIdentity as Identity, Location
from factoryflow.domain.production import ProductionLine as Line, ProductionOrder as Order
from factoryflow.domain.reservation import ACTIVE_GROUP_STATES, ReservationAllocation as Piece, ReservationGroup as Group
from factoryflow.domain.transfer import TaskTransit
from factoryflow.errors import ConflictError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_hu
from factoryflow.services import document_review_service as review, inventory_service, production_service
from factoryflow.services import production_progress as progress, reservation_service, shelf_life

SOURCE = "production_line"


def claims(warehouse, owner):
    return (select(Order, Line, Group, Piece, Identity, Location)
            .select_from(Order).join(Line, Line.order_id == Order.id)
            .join(Group, Group.source_id == Line.id.cast(String))
            .join(Piece, Piece.group_id == Group.id)
            .join(Identity, Identity.id == Piece.identity_id)
            .join(Location, Location.id == Piece.location_id)
            .where(Order.warehouse_id == warehouse, Order.owner_id == owner, Order.state == "released",
                   Group.source_type == SOURCE, Group.state.in_(ACTIVE_GROUP_STATES),
                   Piece.state == "open", Piece.qty > Piece.fulfilled_qty))


def pending(session, location_id, identity_id):
    return session.scalar(select(TaskTransit.id).where(
        TaskTransit.state == "PENDING", TaskTransit.from_location_id == location_id,
        TaskTransit.identity_id == identity_id).limit(1)) is not None


def verify(session, scope, order, line, group, piece, identity, location):
    if (identity.owner_id != order.owner_id or identity.product_id != line.product_id
            or group.uom != line.uom or identity.uom != line.uom or location.warehouse_id != order.warehouse_id):
        raise ScopeViolation("生产占用的实物或库位与工单不符。")
    authorize_hu(session, scope, hu_id=identity.hu_id, expected_owner=order.owner_id,
                 expected_warehouse=order.warehouse_id)
    current = inventory_service.available(session, location_id=location.id, identity_id=identity.id)
    if current.reserved < piece.remaining or current.on_hand < piece.remaining:
        raise ConflictError("生产占用与实际余额不符，请先核对库存。")
    # 已实际送达的专用线边位不向常规出库开放，仍可按原工单领用。
    at_line = location.id == order.location_id and current.reason == "zone_gate"
    if (not location.active or (current.reason and not at_line) or pending(session, location.id, identity.id)
            or inventory_service.scope_gate(session, location_id=location.id, identity_id=identity.id).blocked
            or shelf_life.for_identity(session, identity, order.warehouse_id)):
        return False
    return not shelf_life.for_identity(session, identity, order.warehouse_id, promised_at=order.required_at)


def inspect_line(session, scope, order_id, line, warehouse, owner):
    valid, invalid, positions = D(0), D(0), []
    stmt = claims(warehouse, owner).where(Order.id == order_id, Line.id == line.id)
    for row in session.execute(stmt.order_by(Piece.id)):
        order, demand, group, piece, identity, location = row
        usable = verify(session, scope, *row)
        lot = session.get(Lot, identity.lot_id) if identity.lot_id else None
        serial = session.get(Serial, identity.serial_id) if identity.serial_id else None
        if serial and serial.product_id != demand.product_id:
            raise ScopeViolation("序列件与生产物料不符。")
        positions.append({"location": location.code, "qty": str(piece.remaining), "usable": usable,
                          "lot": lot.code if lot else None, "serial": serial.serial_no if serial else None})
        if usable:
            valid += piece.remaining
        else:
            invalid += piece.remaining
    if valid + invalid + progress.issued(session, line) > line.qty:
        raise ConflictError("工单占用超过需求，请核对实物与来源。")
    return valid, invalid, positions


def _reserve(session, scope, order, line, wanted):
    candidates = inventory_service.candidates(session, warehouse_id=order.warehouse_id,
        owner_id=order.owner_id, product_id=line.product_id, qty=D("Infinity"))
    pins = []
    left = wanted
    for item in candidates:
        identity = session.get(Identity, item.identity_id)
        if pending(session, item.location_id, identity.id):
            continue
        if identity.uom != line.uom or shelf_life.for_identity(
                session, identity, order.warehouse_id, lock=True, promised_at=order.required_at):
            continue
        authorize_hu(session, scope, hu_id=identity.hu_id, expected_owner=order.owner_id,
                     expected_warehouse=order.warehouse_id)
        take = min(item.allocatable, left)
        pins.append((item.location_id, identity.id, take))
        left -= take
        if not left:
            break
    if not pins:
        return D(0)
    group = reservation_service.create_reservation(
        session, source_type=SOURCE, source_id=str(line.id), source_line=str(order.version),
        product_id=line.product_id, qty=wanted - left, uom=line.uom,
        warehouse_id=order.warehouse_id, owner_id=order.owner_id, pins=pins,
        command_ref=f"production-reserve:{line.id}:{order.version}")
    if (group.source_type != SOURCE or group.source_id != str(line.id) or group.source_line != str(order.version)
            or group.allocated_qty != wanted - left or group.state != "open"):
        raise ConflictError("本次实际占用与申请不符，请核对工单。")
    return group.allocated_qty


def apply(session, scope, actor, body):
    order = review._document(session, scope, "production", body["order_id"])
    wh, owner = order.warehouse_id, order.owner_id
    review._lock(session, wh)
    order = review._document(session, scope, "production", body["order_id"])
    if (order.warehouse_id, order.owner_id, order.version) != (wh, owner, body["version"]) or order.state != "released":
        raise ConflictError("请从当前已下达的工单重新核对。")
    for perm in ("production.write", "stock.read"):
        review._author(session, actor, perm, wh, owner)
    reserve = body["action"] == "reserve"
    if reserve:
        if progress.stopped(session, order.id):
            raise ConflictError("工单已停供，不可追加占用。")
        production_service._location(session, wh, owner, order.location_id)
    elif not body["reason"].strip():
        raise ConflictError("释放占用须说明原因。")
    pieces = session.execute(claims(wh, owner).where(Order.id == order.id).order_by(Piece.id)).all()
    groups = {}
    existing = defaultdict(D)
    for row in pieces:
        verify(session, scope, *row)
        _, line, group, piece, _, _ = row
        if not reserve and pending(session, piece.location_id, piece.identity_id):
            raise ConflictError("物料正在搬运，须先核实任务结果再释放。")
        groups[group.id] = group
        existing[line.id] += piece.remaining
    changed = []
    if reserve:
        for line in order.lines:
            product = production_service.product_for(session, owner, line.product_id)
            if product.uom != line.uom or existing[line.id] > line.qty:
                raise ConflictError("请核对工单的数量和基本单位。")
            need = line.qty - existing[line.id] - progress.issued(session, line)
            if need < 0:
                raise ConflictError("工单已出账及占用超过需求，请核对领用记录。")
            if need:
                qty = _reserve(session, scope, order, line, need)
                if qty:
                    changed.append({"line_no": line.line_no, "qty": str(qty), "uom": line.uom})
        if not changed:
            raise ConflictError("当前无需追加或没有满足供料日期的可分配实物。")
    else:
        if progress.in_use(session, groups):
            raise ConflictError("工单已有备料或线边交接，须先处理实物。")
        if not groups or any(g.state != "open" for g in groups.values()):
            raise ConflictError("没有可整体释放的未执行占用。")
        for key, group in groups.items():
            if any(p.fulfilled_qty or p.state != "open" for p in group.allocations):
                raise ConflictError("已有执行记录，请先核实余料。")
            reservation_service.release(session, group_id=key, warehouse_id=wh, reason="cancelled",
                                        command_ref=f"production-release:{key}:{order.version}")
        changed = [{"line_no": line.line_no, "qty": str(existing[line.id]), "uom": line.uom}
                   for line in order.lines if existing[line.id]]
    order.version += 1
    session.flush()
    record_audit(session, action="production." + body["action"], entity_type="production_order",
                 entity_id=order.id, actor_type="user", actor_id=actor,
                 metadata={"order_no": order.order_no, "version": order.version,
                           "reason": body.get("reason"), "lines": changed})
    return {"order_no": order.order_no, "version": order.version, "lines": changed}
