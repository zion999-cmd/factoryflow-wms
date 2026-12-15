"""Packing unit lifecycle: pack, seal, reopen, unpack, repack, ship, cancel (P0005.2 §3.5).

A packing unit is a *shipping instance over one HU*. It never holds stock of its own: the
HU owns the container and the identities, the packing unit owns the commercial lifecycle and
the traceability chain. Every operation that moves stock delegates to `hu_service`, so the
conservation posting path (`_identity_transition` -> ledger) stays the only one.

Rules that matter operationally:

* a unit is bound to exactly one live HU at a time (partial unique index);
* sealing requires content, and a packaging spec must match the content that is actually in
  the box - a mismatch is refused, never silently corrected;
* unpacking and repacking move stock through the existing HU functions;
* a shipped unit cannot be reopened or cancelled: that has to go through returns.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.errors import EquipmentError
from factoryflow.domain.hu import Carrier, HandlingUnit, HuRelation
from factoryflow.domain.masterdata import Lot, PackagingSpec, Serial
from factoryflow.domain.models import InventoryIdentity, Product
from factoryflow.domain.outbound import PACKING_UNIT_STATES, PackingUnit, Shipment
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.posting import compute_payload_hash
from factoryflow.services import hu_service, packaging_service

TRYING_STATES = ("open", "sealed")


def live_unit_state(session: Session, hu: HandlingUnit | int | None) -> str | None:
    """The state of the *live* unit over this HU (or HU id), if any.

    Accepts an id as well as a row so the posting core can ask the question with what it
    has in hand without loading the object first.
    """
    hu_id = hu.id if isinstance(hu, HandlingUnit) else hu
    if hu_id is None:
        return None
    unit = session.scalar(
        select(PackingUnit).where(
            PackingUnit.hu_id == hu_id, PackingUnit.state.in_(TRYING_STATES)
        )
    )
    return None if unit is None else unit.state


def open_unit(
    session: Session,
    *,
    code: str,
    hu: HandlingUnit,
    actor: str = "system",
    packaging_spec_id: int | None = None,
    note: str | None = None,
) -> PackingUnit:
    """Start packing into an existing HU. The HU keeps its stock and structure."""
    if not code or len(code) > 64:
        raise ValidationError("a packing unit needs a code of at most 64 characters")
    if session.scalar(select(PackingUnit).where(PackingUnit.code == code)) is not None:
        raise ConflictError(f"packing unit {code!r} already exists")
    live = session.scalar(
        select(PackingUnit).where(
            PackingUnit.hu_id == hu.id, PackingUnit.state.in_(TRYING_STATES)
        )
    )
    if live is not None:
        raise ConflictError(
            f"HU {hu.code} already belongs to live packing unit {live.code}"
        )
    if packaging_spec_id is not None:
        if session.get(PackagingSpec, packaging_spec_id) is None:
            raise ValidationError(f"unknown packaging spec {packaging_spec_id}")
    unit = PackingUnit(
        code=code, hu_id=hu.id, warehouse_id=hu.warehouse_id,
        packaging_spec_id=packaging_spec_id, state="open", note=note,
    )
    session.add(unit)
    session.flush()
    return unit


def seal_unit(
    session: Session, *, unit: PackingUnit, actor: str = "system",
    packages: Decimal | str | None = None,
) -> dict[str, Any]:
    """Close the box. Content must exist, and it must match the declared packaging spec."""
    _require_state(unit, "open", action="seal")
    hu = _hu(session, unit)
    content = hu_service.content_total(session, hu, include_nested=True)
    if content <= 0:
        raise ValidationError(f"HU {hu.code} is empty; there is nothing to seal")
    checked = None
    if unit.packaging_spec_id is not None:
        spec = session.get(PackagingSpec, unit.packaging_spec_id)
        product_id = _single_product(session, hu)
        count = Decimal(str(packages if packages is not None else 1))
        amount, _uom = packaging_service.packaging_to_base(
            session, product_id=product_id, code=spec.code, packages=count
        )
        if amount != content:
            # No clamping: a box whose content disagrees with its spec is a real problem.
            raise ValidationError(
                f"packing unit {unit.code} holds {content} but its spec declares {amount}",
                details={"code": unit.code, "content": str(content),
                         "declared": str(amount)},
            )
        checked = {"packages": str(count), "declared": str(amount)}
    unit.state = "sealed"
    unit.sealed_at = _now()
    unit.sealed_by = actor
    session.flush()
    return {"code": unit.code, "state": unit.state, "content": str(content),
            "spec_check": checked}


def reopen_unit(
    session: Session, *, unit: PackingUnit, actor: str = "system", reason: str | None = None
) -> PackingUnit:
    """Open a sealed box again (before shipment). Unpacked/repacked/shipped are final."""
    _require_state(unit, "sealed", action="reopen")
    if unit.shipment_id is not None:
        shipment = session.get(Shipment, unit.shipment_id)
        if shipment is not None and shipment.state == "shipped":
            raise ConflictError(
                f"packing unit {unit.code} is already shipped; use a return, not reopen"
            )
    unit.state = "open"
    unit.sealed_at = None
    unit.sealed_by = None
    unit.shipment_id = None
    unit.note = _append_note(unit.note, f"reopened: {reason or 'no reason given'}")
    session.flush()
    return unit


def unpack_unit(
    session: Session,
    *,
    unit: PackingUnit,
    target_hu: HandlingUnit,
    command_ref: str,
    actor: str = "system",
    reason: str | None = None,
) -> dict[str, Any]:
    """Move everything out of the box into another HU, then close the unit as `unpacked`.

    The move goes through `hu_service.merge_hus`, i.e. the existing conservation posting -
    this function never writes stock itself.
    """
    if unit.state not in TRYING_STATES:
        raise ValidationError(
            f"packing unit {unit.code} is {unit.state}; only open/sealed units unpack"
        )
    hu = _hu(session, unit)
    # Unpacking is the sanctioned way to reverse a seal: open it first so the content
    # guard sees a legitimate change instead of refusing its own operation.
    if unit.state == "sealed":
        unit.state = "open"
        session.flush()
    if target_hu.id == hu.id:
        raise ValidationError("cannot unpack a packing unit into its own HU")
    if target_hu.warehouse_id != hu.warehouse_id:
        raise ValidationError("no cross-warehouse unpacking")
    before = hu_service.content_total(session, hu, include_nested=True)
    if before > 0:
        if target_hu.location_id is None:
            target_hu.location_id = hu.location_id
        hu_service.merge_hus(
            session, sources=[hu], target=target_hu, command_ref=command_ref,
            actor=actor, reason=reason or f"unpack {unit.code}",
        )
    after_source = hu_service.content_total(session, hu, include_nested=True)
    after_target = hu_service.content_total(session, target_hu, include_nested=True)
    if after_source != 0:
        raise ConflictError(
            f"HU {hu.code} still holds {after_source} after unpacking; refusing to close"
        )
    unit.state = "unpacked"
    unit.note = _append_note(unit.note, f"unpacked into {target_hu.code}")
    session.flush()
    return {"code": unit.code, "state": unit.state, "moved": str(before),
            "target_content": str(after_target)}


def repack_unit(
    session: Session,
    *,
    unit: PackingUnit,
    new_code: str,
    command_ref: str,
    hu_type: str | None = None,
    actor: str = "system",
    packaging_spec_id: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Repack into a new container (box -> pallet, pallet -> pallet ...).

    A new HU plus a new packing unit is created, the content is moved by the existing HU
    merge, and the chain is recorded both on `repack_of_id` and in `hu_relation`.
    """
    if unit.state not in TRYING_STATES:
        raise ValidationError(
            f"packing unit {unit.code} is {unit.state}; only open/sealed units repack"
        )
    if unit.shipment_id is not None:
        raise ConflictError(f"packing unit {unit.code} is already linked to a shipment")
    source = _hu(session, unit)
    if unit.state == "sealed":
        # Repacking replaces the container; opening first keeps the sealed-content guard
        # meaningful (it protects against *outside* change, not this operation).
        unit.state = "open"
        session.flush()
    total = hu_service.content_total(session, source, include_nested=True)
    if total <= 0:
        raise ValidationError(f"HU {source.code} is empty; nothing to repack")
    target = hu_service.create_hu(
        session, code=new_code, owner_id=source.owner_id,
        hu_type=hu_type or source.hu_type, warehouse_id=source.warehouse_id,
    )
    target.location_id = source.location_id
    session.flush()
    hu_service.merge_hus(
        session, sources=[source], target=target, command_ref=command_ref, actor=actor,
        reason=reason or f"repack {unit.code} -> {new_code}",
    )
    if hu_service.content_total(session, source, include_nested=True) != 0:
        raise ConflictError(f"HU {source.code} still holds stock after repack")
    replacement = open_unit(
        session, code=f"{new_code}#PU", hu=target, actor=actor,
        packaging_spec_id=packaging_spec_id,
    )
    replacement.repack_of_id = unit.id
    unit.state = "repacked"
    unit.note = _append_note(unit.note, f"repacked into {new_code}")
    session.flush()
    return {
        "code": unit.code, "state": unit.state,
        "replacement": {"code": replacement.code, "hu_id": target.id,
                        "hu_code": target.code},
        "moved": str(total),
    }


def link_shipment(
    session: Session, *, unit: PackingUnit, shipment: Shipment, actor: str = "system"
) -> PackingUnit:
    """Attach a sealed unit to a shipment (box-level traceability both ways)."""
    _require_state(unit, "sealed", action="link to a shipment")
    if shipment.state != "draft":
        raise ConflictError(f"shipment {shipment.shipment_no} is {shipment.state}")
    if shipment.warehouse_id != unit.warehouse_id:
        raise ValidationError("a packing unit cannot be shipped from another warehouse")
    if unit.shipment_id is not None and unit.shipment_id != shipment.id:
        raise ConflictError(
            f"packing unit {unit.code} is already linked to shipment {unit.shipment_id}"
        )
    _assert_unit_ships_with(session, unit=unit, shipment=shipment)
    unit.shipment_id = shipment.id
    session.flush()
    return unit


def _assert_unit_ships_with(session: Session, *, unit: PackingUnit,
                           shipment: Shipment) -> None:
    """The box may only ride with a shipment that ships *this* stock, in this quantity.

    Comparison is per inventory identity and quantity - not a total and not just a set of
    products - because "60 units of the same product" is not the same fact as "the 60 units
    that are in this box". A sealed box is shipped whole: the shipment must cover every
    identity in it completely. Partial quantities require a legal unpack/split/repack first.
    """
    from factoryflow.domain.outbound import ShipmentLine, StagingBinding

    hu = _hu(session, unit)
    contents = hu_service.contents(session, hu, include_nested=True)
    if not contents:
        raise ConflictError(f"packing unit {unit.code} is empty; nothing to ship")
    rows = session.execute(
        select(ShipmentLine, StagingBinding)
        .join(StagingBinding, StagingBinding.id == ShipmentLine.binding_id)
        .where(ShipmentLine.shipment_id == shipment.id)
    ).all()
    if not rows:
        raise ConflictError(f"shipment {shipment.shipment_no} has no lines to pack for")
    shipped: dict[int, Decimal] = {}
    for line, _binding in rows:
        shipped[line.identity_id] = shipped.get(line.identity_id, Decimal(0)) + Decimal(
            line.qty
        )
    for item in contents:
        identity_id = int(item["identity_id"])
        qty = Decimal(item["qty"])
        covered = shipped.get(identity_id, Decimal(0))
        if covered == 0:
            raise EquipmentError(
                f"packing unit {unit.code} holds identity {identity_id} which shipment "
                f"{shipment.shipment_no} does not ship"
            )
        if qty != covered:
            raise EquipmentError(
                f"packing unit {unit.code} holds {qty} of identity {identity_id} but "
                f"{shipment.shipment_no} only ships {covered}; a sealed box ships whole - "
                "unpack, split or repack for a partial shipment"
            )


def _goods_key(identity) -> tuple:
    """Identity semantics minus `hu_id` (serial and uom included)."""
    return (identity.owner_id, identity.product_id, identity.uom, identity.lot_id,
            identity.serial_id, identity.quality_status)


def assert_shipment_packaging_consistent(session: Session, *, shipment: Shipment) -> None:
    """Ship-time enforcement: sealed goods may only leave as the packaging says.

    `link_shipment` is a declaration; this is the check at the moment of shipping, so a
    sealed box that was never linked, a partial quantity of it, or content that no longer
    matches the linked packaging all refuse *before* any stock moves.
    """
    from factoryflow.domain.outbound import ShipmentLine, StagingBinding

    rows = session.execute(
        select(ShipmentLine, StagingBinding)
        .join(StagingBinding, StagingBinding.id == ShipmentLine.binding_id)
        .where(ShipmentLine.shipment_id == shipment.id)
    ).all()
    hus: dict[int, HandlingUnit] = {}
    for _line, binding in rows:
        if binding.packing_unit_id is not None:
            packed = session.get(PackingUnit, binding.packing_unit_id)
            if not packed or packed.hu_id != binding.hu_id or packed.state != "sealed":
                raise ConflictError("实装货物须先封箱才能发运。")
            if packed.shipment_id != shipment.id:
                raise ConflictError("实装货物未绑定当前发运单，请先绑定整箱。")
        if binding.hu_id is None:
            continue
        hu = session.get(HandlingUnit, binding.hu_id)
        if hu is not None:
            hus[hu.id] = hu
    linked: dict[int, PackingUnit] = {}
    for unit in session.scalars(
        select(PackingUnit).where(PackingUnit.state == "sealed")
    ).all():
        if unit.hu_id is not None and unit.hu_id in hus:
            linked[unit.hu_id] = unit

    for hu_id, hu in hus.items():
        unit = linked.get(hu_id)
        state = live_unit_state(session, hu)
        if state == "sealed" and unit is None:
            raise ConflictError(
                f"HU {hu.code} is sealed in a packing unit that is not linked to "
                f"shipment {shipment.shipment_no}; link it or reopen it"
            )
        if unit is not None:
            if unit.shipment_id is None:
                raise ConflictError(
                    f"HU {hu.code} is sealed in packing unit {unit.code} that is not "
                    f"linked to shipment {shipment.shipment_no}; link it or reopen it"
                )
            if unit.shipment_id != shipment.id:
                raise ConflictError(
                    f"packing unit {unit.code} is linked to another shipment; "
                    f"it cannot ship with {shipment.shipment_no}"
                )
            # Whole-box shipping, checked per identity and quantity at the real entry.
            _assert_unit_ships_with(session, unit=unit, shipment=shipment)
    # A linked unit whose goods are not in this shipment's staged lines is equally wrong.
    for unit in session.scalars(
        select(PackingUnit).where(PackingUnit.shipment_id == shipment.id,
                                 PackingUnit.state == "sealed")
    ).all():
        _assert_unit_ships_with(session, unit=unit, shipment=shipment)


def mark_shipped(session: Session, *, shipment: Shipment, actor: str = "system") -> list[str]:
    """Called when a shipment actually ships: units become `shipped`, carriers are freed.

    The load carrier (pallet, IBC, drum) leaves with the goods, so its physical record is
    released back to the pool instead of staying pinned to a HU that no longer carries it.
    """
    from factoryflow.services import equipment_service

    if shipment.state != "shipped":
        raise ConflictError(
            f"shipment {shipment.shipment_no} is {shipment.state}; "
            "a packing unit cannot be marked shipped before the goods leave"
        )
    units = session.scalars(
        select(PackingUnit).where(
            PackingUnit.shipment_id == shipment.id, PackingUnit.state == "sealed"
        )
    ).all()
    released: list[str] = []
    for unit in units:
        hu = session.get(HandlingUnit, unit.hu_id) if unit.hu_id else None
        if hu is not None and hu_service.content_total(session, hu,
                                                       include_nested=True) > 0:
            # Part of this box did not ship: it stays sealed and its carrier stays here.
            continue
        unit.state = "shipped"
        if hu is not None and hu.carrier_id is not None:
            carrier = session.get(Carrier, hu.carrier_id)
            if carrier is not None and carrier.current_hu_id == hu.id:
                # The carrier physically left the warehouse; it is not an available empty
                # carrier standing in a bin. Recovery is a separate, explicit step.
                hu.carrier_id = None
                carrier.current_hu_id = None
                carrier.carrier_status = "departed"
                released.append(carrier.code)
    session.flush()
    return [unit.code for unit in units if unit.state == "shipped"]


def cancel_unit(
    session: Session, *, unit: PackingUnit, reason: str | None = None,
    actor: str = "system",
) -> PackingUnit:
    """Cancel before shipment. Stock is untouched: the HU keeps whatever it holds."""
    from factoryflow.domain.outbound import StagingBinding

    if session.scalar(select(StagingBinding.id).where(
            StagingBinding.packing_unit_id == unit.id,
            StagingBinding.state.in_(("bound", "partially_shipped")))):
        raise ConflictError("请先撤装本单暂存货物，再取消包装。")
    if unit.state not in TRYING_STATES:
        raise ValidationError(
            f"packing unit {unit.code} is {unit.state}; only open/sealed units cancel"
        )
    if unit.shipment_id is not None:
        shipment = session.get(Shipment, unit.shipment_id)
        if shipment is not None and shipment.state == "shipped":
            raise ConflictError(
                f"packing unit {unit.code} is already shipped; cancel the return instead"
            )
    unit.state = "cancelled"
    unit.note = _append_note(unit.note, f"cancelled: {reason or 'no reason given'}")
    session.flush()
    return unit


# ------------------------------------------------------------ repack task
def create_repack_task(
    session: Session,
    *,
    unit: PackingUnit,
    new_code: str,
    actor: str = "system",
    hu_type: str | None = None,
    packaging_spec_id: int | None = None,
    reason: str | None = None,
) -> WarehouseTask:
    """Book the repack as a warehouse task. **No stock changes here.**

    The task lists the identities that will move, so the operator has a real work order and
    the audit trail says what was planned. The conserving conversion happens only on
    confirmation, through the same HU functions the direct repack uses.
    """
    _require_state(unit, "open", action="book a repack for")
    if unit.shipment_id is not None:
        raise ConflictError(f"packing unit {unit.code} is already linked to a shipment")
    hu = _hu(session, unit)
    contents = hu_service.contents(session, hu, include_nested=True)
    if not contents:
        raise ValidationError(f"HU {hu.code} is empty; nothing to repack")
    if hu.location_id is None:
        raise ValidationError(f"HU {hu.code} has no location")
    task = WarehouseTask(
        task_no=_task_no(session, "RPK"), kind="repack", state="created",
        warehouse_id=hu.warehouse_id, source_type="packing_unit",
        source_id=str(unit.id), note=reason,
        # Structured instruction: execution reads this, never the note.
        params={"unit_code": unit.code, "target_code": new_code,
                "hu_type": hu_type, "packaging_spec_id": packaging_spec_id,
                "planned": [{"identity_id": int(item["identity_id"]),
                             "qty": str(item["qty"]), "uom": item["uom"]}
                            for item in contents]},
    )
    session.add(task)
    session.flush()
    for index, item in enumerate(contents, start=1):
        identity = session.get(InventoryIdentity, int(item["identity_id"]))
        session.add(TaskLine(
            task_id=task.id, line_no=index,
            product_id=identity.product_id, identity_id=identity.id,
            hu_id=hu.id, qty=Decimal(item["qty"]), uom=item["uom"],
            from_location_id=hu.location_id, suggested_location_id=hu.location_id,
            state="pending", confirmed_qty=Decimal(0), posted_qty=Decimal(0),
        ))
    session.flush()
    return task


def confirm_repack_task(
    session: Session, *, task_id: int, actor: str = "system"
) -> dict[str, Any]:
    """Execute a booked repack: the conserving conversion happens exactly now."""
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "repack":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task, not a repack")
    if task.state in ("posted", "confirmed", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    if task.source_id is None:
        raise ValidationError(f"task {task.task_no} has no packing unit")
    unit = session.get(PackingUnit, task.source_id)
    if unit is None:
        raise ValidationError(f"task {task.task_no} references a missing packing unit")
    target = _repack_target(task)
    _assert_plan_still_matches(session, unit=unit, task=task)
    task_service.start_task(session, task_id=task.id, actor=actor)
    # The operator statement (confirmed) and the posting (posted) are separate facts and
    # both are recorded here: the repack is executed by this call, not invented later.
    task.confirmed_at = _now()
    for line in task.lines:
        line.state = "confirmed"
        line.confirmed_qty = line.qty
    session.flush()
    result = repack_unit(
        session, unit=unit, new_code=target["new_code"], hu_type=target["hu_type"],
        packaging_spec_id=target["packaging_spec_id"], actor=actor,
        command_ref=f"repack-task:{task.task_no}",
        reason=f"task {task.task_no}",
    )
    task.state = "posted"
    task.posted_at = _now()
    for line in task.lines:
        line.state = "posted"
        line.posted_qty = line.qty
    session.flush()
    return {"task_id": task.id, "task_no": task.task_no, "state": task.state,
            **result}


def cancel_repack_task(
    session: Session, *, task_id: int, reason: str | None = None,
    actor: str = "system",
) -> WarehouseTask:
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "repack":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task, not a repack")
    if task.state in ("posted", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    task_service.cancel_task(session, task_id=task.id, reason=reason or "cancelled",
                             actor=actor)
    return task


def _task_no(session: Session, prefix: str) -> str:
    from sqlalchemy import func

    count = session.scalar(select(func.count()).select_from(WarehouseTask)) or 0
    while True:
        candidate = f"{prefix}-{count + 1:06d}"
        if session.scalar(select(WarehouseTask).where(
                WarehouseTask.task_no == candidate)) is None:
            return candidate
        count += 1


def _repack_target(task: WarehouseTask) -> dict[str, Any]:
    """The booked instruction, read from structured params (never from the note)."""
    params = task.params or {}
    new_code = params.get("target_code")
    if not new_code:
        raise ValidationError(
            f"task {task.task_no} has no structured repack target; rebook it"
        )
    return {"new_code": str(new_code), "hu_type": params.get("hu_type"),
            "packaging_spec_id": params.get("packaging_spec_id")}


def _assert_plan_still_matches(session: Session, *, unit: PackingUnit,
                               task: WarehouseTask) -> None:
    """Execution refuses when the real content is no longer what was planned.

    The plan is part of the task, so a container that changed after booking (extra load, a
    pick, a partial unload) must be re-planned instead of being silently repacked.
    """
    hu = _hu(session, unit)
    planned = {(int(item["identity_id"]), str(item["qty"]))
               for item in (task.params or {}).get("planned", [])}
    if not planned:
        raise ValidationError(
            f"task {task.task_no} has no planned content; rebook it"
        )
    current = {(int(item["identity_id"]), str(item["qty"]))
               for item in hu_service.contents(session, hu, include_nested=True)}
    if current != planned:
        raise ConflictError(
            f"content of {hu.code} changed since the repack was booked; "
            "cancel the task and book it again"
        )


# ---------------------------------------------------------------- traceability
def unit_of_hu(session: Session, hu_id: int) -> dict[str, Any] | None:
    unit = session.scalar(
        select(PackingUnit).where(PackingUnit.hu_id == hu_id)
        .order_by(PackingUnit.id.desc())
    )
    return None if unit is None else describe(session, unit)


def units_of_shipment(session: Session, shipment_id: int) -> list[dict[str, Any]]:
    units = session.scalars(
        select(PackingUnit).where(PackingUnit.shipment_id == shipment_id)
        .order_by(PackingUnit.code)
    ).all()
    return [describe(session, unit) for unit in units]


def describe(session: Session, unit: PackingUnit) -> dict[str, Any]:
    """Box-level trace: unit -> HU -> contents -> relations -> shipment."""
    hu = session.get(HandlingUnit, unit.hu_id) if unit.hu_id is not None else None
    contents = hu_service.contents(session, hu, include_nested=True) if hu else []
    for item in contents:
        product = session.get(Product, item["product_id"])
        item["sku"] = product.sku if product else None
        if item["first_at"] is not None:
            item["first_at"] = item["first_at"].isoformat()
    relations = []
    if hu is not None:
        rows = session.scalars(
            select(HuRelation).where(
                (HuRelation.from_hu_id == hu.id) | (HuRelation.to_hu_id == hu.id)
            ).order_by(HuRelation.id)
        ).all()
        relations = [
            {"kind": row.kind, "from_hu_id": row.from_hu_id, "to_hu_id": row.to_hu_id,
             "qty": None if row.qty is None else str(row.qty), "uom": row.uom,
             "command_ref": row.command_ref, "actor": row.actor, "reason": row.reason}
            for row in rows
        ]
    shipment = session.get(Shipment, unit.shipment_id) if unit.shipment_id else None
    shipped_facts = _shipped_facts(session, unit=unit)
    return {
        "shipped_contents": shipped_facts,
        "id": unit.id,
        "code": unit.code,
        "state": unit.state,
        "sealed_at": unit.sealed_at.isoformat() if unit.sealed_at else None,
        "sealed_by": unit.sealed_by,
        "warehouse_id": unit.warehouse_id,
        "hu": None if hu is None else {
            "id": hu.id, "code": hu.code, "hu_type": hu.hu_type,
            "location_id": hu.location_id, "status": hu.status,
        },
        "contents": contents,
        "relations": relations,
        "repack_of": unit.repack_of_id,
        "shipment": None if shipment is None else {
            "id": shipment.id, "shipment_no": shipment.shipment_no,
            "state": shipment.state,
        },
    }


def _shipped_facts(session: Session, *, unit: PackingUnit) -> list[dict[str, Any]]:
    """What this box actually shipped: product, lot, serial, quantity - from the real facts.

    Sources are `ShipmentLine` (what the document says), `StagingBinding` (which container it
    was picked from) and `InventoryIdentity` (product/lot/serial/uom). Nothing is copied into
    a second content ledger.
    """
    from factoryflow.domain.outbound import ShipmentLine, StagingBinding

    if unit.shipment_id is None or unit.hu_id is None:
        return []
    rows = session.execute(
        select(ShipmentLine, StagingBinding)
        .join(StagingBinding, StagingBinding.id == ShipmentLine.binding_id)
        .where(ShipmentLine.shipment_id == unit.shipment_id,
               StagingBinding.hu_id == unit.hu_id)
        .order_by(ShipmentLine.line_no)
    ).all()
    facts = []
    for line, binding in rows:
        identity = session.get(InventoryIdentity, line.identity_id)
        product = session.get(Product, identity.product_id) if identity else None
        lot = session.get(Lot, identity.lot_id) if identity and identity.lot_id else None
        serial = (session.get(Serial, identity.serial_id)
                  if identity and identity.serial_id else None)
        facts.append({
            "line_no": line.line_no,
            "identity_id": line.identity_id,
            "product_id": identity.product_id if identity else None,
            "sku": product.sku if product else None,
            "lot_id": identity.lot_id if identity else None,
            "lot_code": lot.code if lot else None,
            "serial_id": identity.serial_id if identity else None,
            "serial_no": serial.serial_no if serial else None,
            "qty": str(line.qty),
            "uom": line.uom,
            "state": line.state,
            "staging_location_id": binding.staging_location_id,
        })
    return facts


# -------------------------------------------------------------------- helpers
def _hu(session: Session, unit: PackingUnit) -> HandlingUnit:
    if unit.hu_id is None:
        raise ValidationError(f"packing unit {unit.code} has no HU")
    hu = session.get(HandlingUnit, unit.hu_id)
    if hu is None:
        raise ValidationError(f"packing unit {unit.code} references a missing HU")
    return hu


def _require_state(unit: PackingUnit, expected: str, *, action: str) -> None:
    if unit.state != expected:
        raise ValidationError(
            f"cannot {action} packing unit {unit.code}: it is {unit.state}, not {expected}"
        )


def _single_product(session: Session, hu: HandlingUnit) -> int:
    products = {row["product_id"] for row in hu_service.contents(session, hu,
                                                                include_nested=True)}
    if len(products) != 1:
        raise ValidationError(
            f"HU {hu.code} holds {len(products)} products; a spec check needs exactly one"
        )
    return products.pop()


def _append_note(existing: str | None, addition: str) -> str:
    text = addition if not existing else f"{existing} | {addition}"
    return text[:500]


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def payload_ref(unit: PackingUnit, action: str) -> str:
    """Deterministic command ref for operations that post stock."""
    return f"packing:{unit.code}:{action}"
