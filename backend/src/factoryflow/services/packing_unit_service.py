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
from factoryflow.domain.masterdata import PackagingSpec
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import PACKING_UNIT_STATES, PackingUnit, Shipment
from factoryflow.domain.posting import compute_payload_hash
from factoryflow.services import hu_service, packaging_service

TRYING_STATES = ("open", "sealed")


def live_unit_state(session: Session, hu: HandlingUnit) -> str | None:
    """The state of the *live* unit over this HU, if any (used to freeze sealed boxes)."""
    unit = session.scalar(
        select(PackingUnit).where(
            PackingUnit.hu_id == hu.id, PackingUnit.state.in_(TRYING_STATES)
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
    """The box may only ride with a shipment that actually contains its goods.

    Matching is by the staging binding's HU: the shipment lines that were picked from this
    very container are the manual proof that the goods in it are shipping. Identity ids are
    *not* used here - a pick or a location move creates new identity rows, so an id
    comparison would refuse the normal flow while still accepting a look-alike box.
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
    own = [line for line, binding in rows if binding.hu_id == hu.id]
    if not own:
        raise EquipmentError(
            f"packing unit {unit.code} is not part of shipment "
            f"{shipment.shipment_no}: no line was picked from this container"
        )
    shipped_qty = sum((Decimal(line.qty) for line in own), Decimal(0))
    content_qty = sum((Decimal(item["qty"]) for item in contents), Decimal(0))
    if content_qty > shipped_qty:
        raise EquipmentError(
            f"packing unit {unit.code} holds {content_qty} but "
            f"{shipment.shipment_no} only ships {shipped_qty} from it"
        )
    shipped_products = set()
    for line in own:
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is not None:
            shipped_products.add(_goods_key(identity))
    held_products = set()
    for item in contents:
        identity = session.get(InventoryIdentity, int(item["identity_id"]))
        if identity is not None:
            held_products.add(_goods_key(identity))
    if shipped_products and not held_products <= shipped_products:
        raise EquipmentError(
            f"packing unit {unit.code} holds goods that "
            f"{shipment.shipment_no} does not ship"
        )


def _goods_key(identity) -> tuple:
    return (identity.product_id, identity.lot_id, identity.quality_status,
            identity.owner_id)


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
    return {
        "code": unit.code,
        "state": unit.state,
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
