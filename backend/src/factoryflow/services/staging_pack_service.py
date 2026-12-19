"""D0020 按本单暂存分配装箱。唯一数量来源是统一过账和原预占组。"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import HandlingUnit, HuRelation
from factoryflow.domain.models import InventoryIdentity, PostingCommand, StockBalance, StockLedger
from factoryflow.domain.outbound import (
    OUTBOUND_TERMINAL, OutboundAllocation, OutboundLine, PackingUnit,
    Shipment, ShipmentLine, StagingBinding, StagingPackEvent,
)
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.security.authorization import authorize_hu, authorize_outbound_resources
from factoryflow.services import equipment_service, hu_service, packing_unit_service
from factoryflow.services.locks import acquire_scope_lock


def valid_binding(session, allocation, binding):
    """原分配保持不变。只有本行最新的实装和对应两条守恒流水能证明换箱。"""
    if allocation.identity_id == binding.identity_id:
        return allocation.hu_id == binding.hu_id
    if (binding.hu_id is None and allocation.hu_id is not None
            and not binding.packing_unit_id):
        return _split_out_of_container(session, allocation, binding)
    if not binding.packing_unit_id or not binding.hu_id or allocation.hu_id is not None:
        return False
    event = session.scalar(select(StagingPackEvent).where(
        StagingPackEvent.binding_id == binding.id).order_by(StagingPackEvent.id.desc()).limit(1))
    if (not event or event.kind != "load" or event.allocation_id != allocation.id
            or event.packing_unit_id != binding.packing_unit_id or event.qty != binding.qty
            or event.from_identity_id != allocation.identity_id
            or event.to_identity_id != binding.identity_id):
        return False
    unit = session.get(PackingUnit, binding.packing_unit_id)
    old = session.get(InventoryIdentity, allocation.identity_id)
    new = session.get(InventoryIdentity, binding.identity_id)
    if (not unit or unit.hu_id != binding.hu_id or not old or not new
            or old.hu_id is not None or new.hu_id != binding.hu_id or new.uom != binding.uom
            or packing_unit_service._goods_key(old) != packing_unit_service._goods_key(new)):
        return False
    rows = session.scalars(select(StockLedger).where(StockLedger.command_id == event.command_id)).all()
    return len(rows) == 2 and all(
        r.location_id == binding.staging_location_id and r.warehouse_id == unit.warehouse_id
        and r.owner_id == old.owner_id and r.uom == old.uom for r in rows
    ) and {(r.identity_id, r.qty_change, r.movement_type) for r in rows} == {
        (old.id, -event.qty, "hu_load_out"), (new.id, event.qty, "hu_load_in")}


def _split_out_of_container(session, allocation, binding) -> bool:
    """部分拣货把散件从托上取下：暂存的是脱托身份，守恒过账就是脱托事实。

    The claim (`allocation`) stays on the container's identity, and the binding names the loose
    sibling that the pick posting really produced. The proof is that posting: conserving `pick`
    commands of two rows each, out of the allocation's identity at its location and into the
    binding's identity at the staging location. A binding may later shrink to what was actually
    shipped, so the proof sums what the postings moved and asks for at least the binding's lot.
    """
    from factoryflow.domain.models import StockLedger

    old = session.get(InventoryIdentity, allocation.identity_id)
    new = session.get(InventoryIdentity, binding.identity_id)
    if old is None or new is None or old.hu_id != allocation.hu_id or new.hu_id is not None:
        return False
    if (old.owner_id, old.product_id, old.uom) != (new.owner_id, new.product_id, new.uom):
        return False
    if packing_unit_service._goods_key(old) != packing_unit_service._goods_key(new):
        return False
    if binding.qty <= 0:
        return False
    incoming = session.scalars(select(StockLedger).where(
        StockLedger.identity_id == new.id,
        StockLedger.location_id == binding.staging_location_id,
        StockLedger.movement_type == "pick",
        StockLedger.qty_change > 0)).all()
    moved = Decimal(0)
    for row in incoming:
        pairs = list(session.scalars(select(StockLedger).where(
            StockLedger.command_id == row.command_id)).all())
        if len(pairs) != 2:
            continue
        out = [p for p in pairs if p.identity_id == old.id
               and p.location_id == allocation.location_id
               and p.qty_change == -row.qty_change]
        into = [p for p in pairs if p.identity_id == new.id
                and p.location_id == binding.staging_location_id
                and p.qty_change == row.qty_change]
        if out and into:
            moved += row.qty_change
    return moved >= binding.qty


def valid_slice(session, allocation, piece):
    if piece.identity_id == allocation.identity_id:
        return True
    rows = session.scalars(select(StagingBinding).where(
        StagingBinding.allocation_id == allocation.id,
        StagingBinding.outbound_line_id == allocation.order_line_id,
        StagingBinding.staging_location_id == piece.location_id,
        StagingBinding.identity_id == piece.identity_id,
        StagingBinding.state != "released")).all()
    return (bool(rows) and sum(b.qty for b in rows) == piece.qty
            and sum(b.shipped_qty for b in rows) == piece.fulfilled_qty
            and all(valid_binding(session, allocation, b) for b in rows))


def _balance(session, location_id, identity_id):
    return session.scalar(select(StockBalance).where(
        StockBalance.location_id == location_id,
        StockBalance.identity_id == identity_id).with_for_update())


def _check_contents(session, unit, order, location_id, hu):
    expected = defaultdict(Decimal)
    for binding, order_id in session.execute(select(StagingBinding, OutboundLine.order_id)
            .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
            .where(StagingBinding.hu_id == hu.id, StagingBinding.state.in_(("bound", "partially_shipped")))):
        if (order_id != order.id or binding.packing_unit_id != unit.id
                or binding.staging_location_id != location_id):
            raise ConflictError("容器已有其他订单、库位或包装的暂存，请核实容器。")
        expected[binding.identity_id] += binding.remaining
    actual = {r["identity_id"]: Decimal(r["qty"]) for r in hu_service.contents(session, hu)}
    if expected != actual:
        raise ConflictError("箱内实存与本单暂存不一致，请核对包装内容。")
    for identity_id, amount in expected.items():
        row = _balance(session, location_id, identity_id)
        if not row or row.on_hand != amount or row.reserved != amount or row.held:
            raise ConflictError("箱内实存或占用与暂存不符。")


def transfer_claim(session, *, source, target, qty, piece):
    destination = session.scalar(select(ReservationAllocation).where(
        ReservationAllocation.group_id == piece.group_id,
        ReservationAllocation.location_id == target.location_id,
        ReservationAllocation.identity_id == target.identity_id).with_for_update())
    if destination is not None:
        if destination.state == "released":
            raise ConflictError("目标预占已释放，请重新核实本单占用。")
        destination.qty += qty
        destination.state = "open"
        if piece.qty == qty:
            session.delete(piece)
        else:
            piece.qty -= qty
    elif piece.qty == qty:
        piece.location_id = target.location_id
        piece.identity_id = target.identity_id
    else:
        piece.qty -= qty
        session.add(ReservationAllocation(
            group_id=piece.group_id, location_id=target.location_id,
            identity_id=target.identity_id, qty=qty, state="open"))
    if piece.qty == piece.fulfilled_qty:
        piece.state = "fulfilled"
    source.reserved -= qty
    target.reserved += qty
    hu_service.assert_balance_integrity([source, target])


def change_staged(session: Session, *, scope, unit: PackingUnit, order_id: int,
                  binding_id: int, qty: str, command_ref: str, actor: str, unload: bool):
    try:
        amount = Decimal(qty)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError("请填写实际数量。") from None
    if not amount.is_finite() or amount <= 0 or amount.adjusted() > 15 or amount.as_tuple().exponent < -4:
        raise ValidationError("实物数量必须为正数，最多四位小数。")
    if not command_ref.strip() or len(command_ref) > 64:
        raise ValidationError("缺少提交凭据。")
    warehouse_id = unit.warehouse_id
    scope.assert_warehouse(warehouse_id)
    authorize_outbound_resources(session, scope, order_id=order_id)
    acquire_scope_lock(session, warehouse_id)
    session.flush()
    session.expire_all()
    resources = authorize_outbound_resources(session, scope, order_id=order_id)
    order = resources["order"]
    if order.warehouse_id != warehouse_id or unit.warehouse_id != warehouse_id:
        raise ConflictError("仓库发生变化，请刷新。")
    authorize_hu(session, scope, hu_id=unit.hu_id, expected_owner=order.owner_id,
                 expected_warehouse=warehouse_id)
    hu = session.get(HandlingUnit, unit.hu_id) if unit.hu_id else None
    if not hu or unit.state != "open" or unit.shipment_id or order.state in OUTBOUND_TERMINAL:
        raise ConflictError("只有未绑定发运单的开箱和有效出库单可操作。")
    binding = next((b for b in resources["bindings"] if b.id == binding_id), None)
    if not binding or binding.state not in ("bound", "partially_shipped") or amount > binding.remaining:
        raise ConflictError("请核对本单暂存行和未发数量。")
    if unload:
        if (binding.packing_unit_id != unit.id or binding.hu_id != hu.id
                or binding.shipped_qty or binding.qty != amount):
            raise ConflictError("撤装须选择当前箱内完整的未发暂存行。")
    elif binding.packing_unit_id or binding.hu_id:
        raise ConflictError("请选择尚未装箱的散件，换箱前须先撤装。")
    location_id = binding.staging_location_id
    if hu.location_id not in (None, location_id) or hu.parent_hu_id or hu_service.descendants(session, hu):
        raise ConflictError("请选择暂存位上无嵌套的独立容器。")
    if session.scalar(select(ShipmentLine.id).join(Shipment).where(
            ShipmentLine.binding_id == binding.id, Shipment.state == "draft")):
        raise ConflictError("暂存行已在发运草稿中，请先取消发运草稿。")
    allocation = session.get(OutboundAllocation, binding.allocation_id)
    group = session.get(ReservationGroup, allocation.reservation_group_id) if allocation.reservation_group_id else None
    identity = session.get(InventoryIdentity, binding.identity_id)
    line = session.get(OutboundLine, binding.outbound_line_id)
    if (not group or group.state not in ("open", "partially_fulfilled")
            or identity.hu_id != binding.hu_id or identity.quality_status != "AVAILABLE"
            or identity.product_id != line.product_id or binding.uom != identity.uom
            or line.uom != identity.uom or (identity.serial_id and amount != 1)):
        raise ConflictError("本单预占、物料、单位、序列号或质量状态不符合装箱要求。")
    piece = session.scalar(select(ReservationAllocation).where(
        ReservationAllocation.group_id == group.id,
        ReservationAllocation.location_id == location_id,
        ReservationAllocation.identity_id == identity.id).with_for_update())
    source = _balance(session, location_id, identity.id)
    if (not source or not piece or piece.state != "open" or piece.remaining < amount
            or source.reserved < amount or source.on_hand < amount):
        raise ConflictError("暂存位实存或本单预占不足，不能使用其他订单的占用。")
    _check_contents(session, unit, order, location_id, hu)
    hu_service.assert_balance_integrity([source])
    if source.held or hu_service._open_holds_for(session, [hu.id], [source]):
        raise ConflictError("存在冻结，请先处理冻结原因。")
    hu_service.assert_content_changeable(session, hu)
    equipment_service.assert_hu_type_active(session, hu)
    if not unload:
        equipment_service.assert_mixing_allowed(session, hu=hu, identity_ids=[identity.id])
        equipment_service.assert_ancestors_allow(session, hu=hu, identity_ids=[identity.id])
    ref = "pack:" + sha256(command_ref.encode()).hexdigest()[:56]
    if session.scalar(select(PostingCommand.id).where(PostingCommand.command_ref == ref)):
        raise ConflictError("该装箱命令已处理，请查询原提交结果。")
    kind = "unload" if unload else "load"
    target_id = hu_service._identity_transition(
        session, command_ref=ref, actor=actor, location_id=location_id,
        from_identity_id=identity.id, to_hu_id=None if unload else hu.id,
        qty=amount, kind=kind, reason=f"{order.order_no} / {unit.code}")
    if target_id == identity.id or (unload and target_id != allocation.identity_id):
        raise ConflictError("撤装后的库存身份与原分配不一致。")
    target = _balance(session, location_id, target_id)
    if not target or target.held or hu_service._open_holds_for(session, [hu.id], [target]):
        raise ConflictError("目标库存不存在或已冻结。")
    transfer_claim(session, source=source, target=target, qty=amount, piece=piece)
    if amount < binding.qty:
        binding.qty -= amount
        if binding.qty == binding.shipped_qty:
            binding.state = "fulfilled"
        binding = StagingBinding(allocation_id=allocation.id, outbound_line_id=line.id,
                                 staging_location_id=location_id, qty=amount, uom=identity.uom)
        session.add(binding)
    binding.identity_id = target_id
    binding.hu_id = None if unload else hu.id
    binding.packing_unit_id = None if unload else unit.id
    session.flush()
    posting_id = session.scalar(select(PostingCommand.id).where(PostingCommand.command_ref == ref))
    session.add(StagingPackEvent(
        binding_id=binding.id, allocation_id=allocation.id, packing_unit_id=unit.id,
        command_id=posting_id, from_identity_id=identity.id, to_identity_id=target_id,
        kind=kind, qty=amount, actor=actor))
    session.add(HuRelation(kind=kind, from_hu_id=hu.id if unload else None,
                           to_hu_id=None if unload else hu.id, identity_id=target_id,
                           qty=amount, uom=identity.uom, actor=actor, command_ref=ref))
    if hu.status == "empty" and not unload:
        hu.status = "loading"
    session.flush()
    hu_service.sync_position(session, hu)
    equipment_service.check_loaded_hu(session, hu, allow_relief=unload)
    _check_contents(session, unit, order, location_id, hu)
    if unload and not hu_service.contents(session, hu):
        hu.status = "empty"
    session.flush()
    session.expire(group, ["allocations"])
    authorize_outbound_resources(session, scope, order_id=order.id)
    return {"binding_id": binding.id, "order_id": order.id, "moved": str(amount),
            "posting_ref": ref, "from_identity_id": identity.id, "to_identity_id": target_id}
