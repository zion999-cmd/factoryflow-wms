"""已独立判定的原案同位换装（P0007-incidents §原案实际换装）。

A case that has been investigated and judged `repack` is executed here: the protected quantity
is put into a container, or moved from the old container into a new one, at the **same** location.
The implementation does not move stock itself - it reuses `hu_service.load` / `hu_service.repack`
and the Posting Core, so the ledger keeps one conserving transition and there is no second
inventory path.

Everything the operation depends on is checked inside the caller's warehouse lock (the incident
service took it before reaching here) and the whole case is executed at once:

* the scanned location is the location the case was registered at, and it is not a stack;
* the scanned old container / serial number still match the facts recorded at registration;
* the target is an independent empty container of the same warehouse and owner, not nested, not
  linked to a shipping unit, not in transit, not itself the source, and with no open holds;
* the physical limits (container, carrier, location) are judged by the existing
  `equipment_service.check_loaded_hu`, so an unprovable weight or dimension is a refusal;
* the case's own hold slice - and only that slice - is released right before the transition, and
  the free quantity is re-checked so another count or protection stops the operation;
* after posting, the new identity must carry the same owner, product, unit, lot, serial and
  quality, stand at the same location, and the command must have produced exactly the pair
  `-q @old / +q @new`.

Any refusal raises; the caller rolls the whole transaction back, so the hold, the balances, the
ledger, the containers and the case stay exactly as they were.
"""
from uuid import uuid4

from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit as HU
from factoryflow.domain.incident import IncidentRepack
from factoryflow.domain.models import (
    InventoryIdentity as Item,
    Location,
    PostingCommand,
    StockLedger,
)
from factoryflow.domain.transfer import TaskTransit
from factoryflow.errors import ConflictError
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import authorize_hu
from factoryflow.services import (
    equipment_service,
    hu_service,
    inventory_service,
    packing_unit_service,
    resource_service,
    stack_service,
)

#: What a container must be for this operation: empty, un-nested and free of other work.
_OPERABLE = ("empty", "loading", "stored")


def _container(session, scope, case, key):
    """Lock one container of this case's warehouse and owner, and prove it may be used."""
    hu = session.scalar(select(HU).where(
        HU.id == key, HU.owner_id == case.owner_id,
        HU.warehouse_id == case.warehouse_id).with_for_update())
    if not hu:
        raise ScopeViolation("请核对容器所在仓库及实际货主。")
    authorize_hu(session, scope, hu_id=key, expected_owner=case.owner_id,
                 expected_warehouse=case.warehouse_id)
    if (hu.status not in _OPERABLE or hu.parent_hu_id
            or hu_service.descendants(session, hu)
            # Same actual location: an unplaced container is placed by this operation, one
            # standing somewhere else is a cross-location move and belongs to that task.
            or hu.location_id not in (None, case.location_id)
            # A container that is part of a shipping unit follows the shipping flow.
            or packing_unit_service.live_unit_state(session, hu)):
        raise ConflictError("请使用同位、未嵌套、未关联发运包装且可操作的独立容器。")
    if session.scalar(select(TaskTransit.id).where(
            TaskTransit.state == "PENDING",
            (TaskTransit.from_hu_id == key) | (TaskTransit.to_hu_id == key))):
        raise ConflictError("容器仍有在途作业，请先处理原任务。")
    if hu.carrier_id:
        carrier = session.scalar(select(Carrier).where(
            Carrier.id == hu.carrier_id).with_for_update())
        if not carrier or carrier.owner_id not in (None, case.owner_id):
            raise ScopeViolation("请核实载具货主。")
        if (not carrier.active or carrier.current_hu_id != key
                or carrier.carrier_status != "occupied"):
            raise ConflictError("请核实载具当前绑定及启用状态。")
        equipment_service.carrier_allowed_for(session, hu=hu, carrier=carrier)
    if hu.location_id:
        stack_service.assert_reachable(session, hu)
    return hu


def _facts_of_identity(item):
    """The identity dimensions a container change must not alter."""
    return (item.owner_id, item.product_id, item.uom, item.lot_id, item.serial_id,
            item.quality_status)


def execute(session, scope, case, body, actor):
    """Carry out the judged repack of the whole case. Returns nothing; raises on refusal."""
    from factoryflow.services import incident_service, return_service

    place = session.get(Location, case.location_id)
    if (not place or not place.active or place.warehouse_id != case.warehouse_id
            or place.code != body["location"].strip()
            or resource_service.stack_of(session, location_id=place.id)):
        raise ConflictError("请核实原库位。堆叠库位需先按原作业解除限制。")
    item = incident_service._active_item(session, scope, case)
    labels = inventory_service.identity_labels(session, item)
    # The registration facts and the scanned source must still describe the same real piece.
    if (labels != case.facts or labels["serial"] != body.get("serial")
            or labels["hu"] != body.get("source")):
        raise ConflictError("原容器、序列或批次与发现记录不一致。")
    target = _container(session, scope, case, body["target_id"])
    if (target.id == item.hu_id or target.status != "empty"
            or target.code != body["target"].strip()
            or hu_service.contents(session, target, include_nested=True)
            or hu_service._open_holds_for(session, [target.id], [])):
        raise ConflictError("请扫描与所选目标一致的空容器，不能使用原容器。")
    source = _container(session, scope, case, item.hu_id) if item.hu_id else None
    if source and source.location_id != place.id:
        raise ConflictError("原容器不在登记位置，请先核对实物。")
    if inventory_service.protected_free_of(session, location_id=place.id, identity_id=item.id):
        raise ConflictError("原库存仍有在途保护，请先核对运输任务。")

    # Release exactly this case's slice, then re-check what is really free: an active count, an
    # in-transit protection or any other hold stops the operation here.
    incident_service._release(session, scope, case)
    free, reason = return_service._reverse_available(
        session, location_id=place.id, identity_id=item.id)
    if reason != "ok" or free < case.qty:
        raise ConflictError("盘点、其他保护或在手不足，请核对现场。")

    ref = "incident-" + uuid4().hex
    if source:
        # Container to container: the target takes the position before its content is written so
        # every ledger line names a real place.
        target.location_id = place.id
        session.flush()
        new_identity_id = hu_service.repack(
            session, from_hu=source, to_hu=target, identity_id=item.id, qty=case.qty,
            command_ref=ref, actor=actor, reason=body["note"])
        if not hu_service.contents(session, source):
            source.status = "empty"
        target.status = "loading"
        suffix = ":repack"
    else:
        # Loose stock into a container.
        new_identity_id = hu_service.load(
            session, hu=target, location_id=place.id, identity_id=item.id, qty=case.qty,
            command_ref=ref, actor=actor, reason=body["note"])
        suffix = ":load"
    session.flush()

    # Conservation and identity, checked against what the posting really wrote.
    new = session.get(Item, new_identity_id)
    command_id = session.scalar(select(PostingCommand.id).where(
        PostingCommand.command_ref == ref + suffix))
    if (not new or new.hu_id != target.id or _facts_of_identity(new) != _facts_of_identity(item)
            or target.location_id != place.id or not command_id):
        raise ConflictError("换装后的身份或位置不一致，未完成换装。")
    movements = list(session.execute(select(StockLedger.identity_id, StockLedger.qty_change).where(
        StockLedger.command_id == command_id, StockLedger.location_id == place.id)))
    if len(movements) != 2 or dict(movements) != {item.id: -case.qty, new.id: case.qty}:
        raise ConflictError("换装流水不守恒，未完成换装。")
    session.add(IncidentRepack(incident_id=case.id, command_id=command_id,
                               identity_id=new.id, container=target.code))
