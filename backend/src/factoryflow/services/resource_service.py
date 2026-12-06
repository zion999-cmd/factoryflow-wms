"""Warehouse resources and their physical limits (P0005.3 §3.1–§3.3).

The question this module answers is narrow and concrete: *may this load stand in that
location, and if not, why?* It does not choose master data (that is `masterdata_service`)
and it does not post anything - it evaluates persisted physical facts.

Rules that matter:

* a missing measurement is `NULL`, never zero: unknown weight must never "prove" that a load
  fits, and it must be *reported* rather than assumed;
* weight and volume are computed once per HU - tare + net content - and a nested child counts
  once, through its parent, so no double counting;
* quantities are only comparable inside one unit of measure, so capacity in `EA` and stock in
  `KG` is a refusal, not a sum;
* evaluation is a pure read: candidates and refusals never change stock.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import (
    Aisle,
    LocationRestriction,
    Rack,
    StorageStack,
    Workstation,
    WorkstationLocation,
)
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import EquipmentError

STORAGE_MODES = ("fixed", "random", "mixed")
RESTRICTION_KINDS = ("product", "product_category", "hu_type", "owner")
WORKSTATION_KINDS = ("receiving", "putaway", "picking", "packing", "staging", "shipping")
ZERO = Decimal(0)


# ------------------------------------------------------------------ hierarchy
def create_aisle(session: Session, *, warehouse_id: int, code: str,
                 name: str = "") -> Aisle:
    if not code:
        raise ValidationError("an aisle needs a code")
    if session.scalar(select(Aisle).where(Aisle.warehouse_id == warehouse_id,
                                         Aisle.code == code)):
        raise ConflictError(f"aisle {code!r} already exists in warehouse {warehouse_id}")
    row = Aisle(warehouse_id=warehouse_id, code=code, name=name or code)
    session.add(row)
    session.flush()
    return row


def create_rack(session: Session, *, aisle_id: int, code: str, name: str = "",
                levels: int | None = None) -> Rack:
    if session.get(Aisle, aisle_id) is None:
        raise ValidationError(f"unknown aisle {aisle_id}")
    if levels is not None and levels < 1:
        raise ValidationError("a rack needs at least one level")
    if session.scalar(select(Rack).where(Rack.aisle_id == aisle_id, Rack.code == code)):
        raise ConflictError(f"rack {code!r} already exists in aisle {aisle_id}")
    row = Rack(aisle_id=aisle_id, code=code, name=name or code, levels=levels)
    session.add(row)
    session.flush()
    return row


def place_location(session: Session, *, location_id: int, aisle_id: int | None = None,
                   rack_id: int | None = None, level_no: int | None = None) -> Location:
    """Attach a location to the physical hierarchy. Flat warehouses simply skip it."""
    location = _location(session, location_id)
    if rack_id is not None:
        rack = session.get(Rack, rack_id)
        if rack is None:
            raise ValidationError(f"unknown rack {rack_id}")
        aisle = session.get(Aisle, rack.aisle_id)
        if aisle is None or aisle.warehouse_id != location.warehouse_id:
            raise ValidationError("a rack must belong to the same warehouse as the location")
        if aisle_id is not None and aisle_id != rack.aisle_id:
            raise ValidationError("the aisle does not match the rack")
        if rack.levels is not None and level_no is not None and level_no > rack.levels:
            raise ValidationError(
                f"rack {rack.code} has {rack.levels} levels; {level_no} does not exist"
            )
        location.rack_id = rack.id
        location.aisle_id = rack.aisle_id
    elif aisle_id is not None:
        aisle = session.get(Aisle, aisle_id)
        if aisle is None or aisle.warehouse_id != location.warehouse_id:
            raise ValidationError("an aisle must belong to the same warehouse")
        location.aisle_id = aisle.id
    if level_no is not None:
        if level_no < 1:
            raise ValidationError("levels start at 1")
        location.level_no = level_no
    session.flush()
    return location


def set_location_physical(
    session: Session,
    *,
    location_id: int,
    storage_mode: str | None = None,
    capacity: Decimal | str | None = None,
    capacity_uom: str | None = None,
    max_weight: Decimal | str | None = None,
    max_volume_l: Decimal | str | None = None,
    length_cm: Decimal | str | None = None,
    width_cm: Decimal | str | None = None,
    height_cm: Decimal | str | None = None,
) -> Location:
    """Configure what a location can physically take. Unset values stay unknown."""
    location = _location(session, location_id)
    if storage_mode is not None:
        if storage_mode not in STORAGE_MODES:
            raise ValidationError(f"unknown storage mode {storage_mode!r}",
                                  details={"allowed": list(STORAGE_MODES)})
        location.storage_mode = storage_mode
    for field, value in (("capacity", capacity), ("max_weight", max_weight),
                         ("max_volume_l", max_volume_l), ("length_cm", length_cm),
                         ("width_cm", width_cm), ("height_cm", height_cm)):
        if value is None:
            continue
        number = Decimal(str(value))
        if number < 0:
            raise ValidationError(f"{field} cannot be negative")
        if number == 0:
            raise ValidationError(
                f"{field} of zero is not a limit; leave it unset to mean 'no limit'"
            )
        setattr(location, field, number)
    if capacity_uom is not None:
        location.capacity_uom = capacity_uom
    if location.capacity is not None and location.capacity_uom is None:
        raise ValidationError("a capacity needs its unit of measure")
    session.flush()
    return location


def add_restriction(session: Session, *, location_id: int, kind: str,
                    ref_code: str | None) -> LocationRestriction:
    """Declare what this location refuses (product / category / HU type / owner)."""
    location = _location(session, location_id)
    if kind not in RESTRICTION_KINDS:
        raise ValidationError(f"unknown restriction kind {kind!r}",
                              details={"allowed": list(RESTRICTION_KINDS)})
    if kind != "product_category" and not ref_code:
        raise ValidationError(f"a {kind} restriction needs its reference")
    existing = session.scalar(select(LocationRestriction).where(
        LocationRestriction.location_id == location.id,
        LocationRestriction.kind == kind,
        LocationRestriction.ref_code == ref_code))
    if existing is not None:
        raise ConflictError("restriction already exists")
    row = LocationRestriction(location_id=location.id, kind=kind, ref_code=ref_code)
    session.add(row)
    session.flush()
    return row


def create_workstation(session: Session, *, warehouse_id: int, code: str, kind: str,
                       name: str = "",
                       location_ids: Iterable[int] = ()) -> Workstation:
    if kind not in WORKSTATION_KINDS:
        raise ValidationError(f"unknown workstation kind {kind!r}",
                              details={"allowed": list(WORKSTATION_KINDS)})
    if session.scalar(select(Workstation).where(Workstation.warehouse_id == warehouse_id,
                                               Workstation.code == code)):
        raise ConflictError(f"workstation {code!r} already exists")
    station = Workstation(warehouse_id=warehouse_id, code=code, name=name or code,
                          kind=kind)
    session.add(station)
    session.flush()
    for location_id in location_ids:
        location = _location(session, location_id)
        if location.warehouse_id != warehouse_id:
            raise ValidationError("a workstation only maps locations of its own warehouse")
        session.add(WorkstationLocation(workstation_id=station.id,
                                        location_id=location.id))
    session.flush()
    return station


def set_active(session: Session, *, entity: str, code: str, active: bool,
               warehouse_id: int | None = None) -> Any:
    """Retire or re-enable a resource. Never deletes: history keeps its reference."""
    model = {"aisle": Aisle, "rack": Rack, "workstation": Workstation}.get(entity)
    if model is None:
        raise ValidationError(f"unknown resource {entity!r}")
    stmt = select(model).where(model.code == code)
    if entity in ("aisle", "workstation") and warehouse_id is not None:
        stmt = stmt.where(model.warehouse_id == warehouse_id)
    row = session.scalar(stmt)
    if row is None:
        raise ValidationError(f"unknown {entity} {code!r}")
    row.active = active
    session.flush()
    return row


# ------------------------------------------------------- physical evaluation
def hu_physical(session: Session, hu: HandlingUnit) -> dict[str, Any]:
    """Weight and volume of a load, counted once.

    Tare (the container) plus the net content; nested children are part of their parent's
    content, so they are not added again. Any unknown part makes the total unknown instead
    of silently smaller.
    """
    from factoryflow.services import hu_service

    hu_type = session.scalar(select(HuType).where(
        HuType.code == (hu.hu_type_code or hu.hu_type)))
    tare = _first_not_none(hu.tare_weight_kg,
                           hu_type.tare_weight_kg if hu_type else None)
    contents = hu_service.contents(session, hu, include_nested=False)
    known = True
    # An explicitly measured net weight wins over a computed one; otherwise weight comes
    # from the product's per-unit weight. Unknown stays unknown - never zero.
    measured_net = hu.net_weight_kg
    net = ZERO if measured_net is None else Decimal(measured_net)
    volume = ZERO
    volume_known = bool(contents)
    for item in contents:
        product = session.get(Product, item["product_id"])
        qty = Decimal(item["qty"])
        if measured_net is None:
            if product is None or product.unit_net_weight_kg is None:
                known = False
            else:
                net += qty * Decimal(product.unit_net_weight_kg)
        if product is None or product.unit_volume_l is None:
            volume_known = False
        else:
            volume += qty * Decimal(product.unit_volume_l)
    if tare is None:
        known = False
    dims = {
        "length_cm": _first_not_none(hu.length_cm, hu_type.length_cm if hu_type else None),
        "width_cm": _first_not_none(hu.width_cm, hu_type.width_cm if hu_type else None),
        "height_cm": _first_not_none(hu.height_cm, hu_type.height_cm if hu_type else None),
    }
    return {
        "hu_id": hu.id,
        "code": hu.code,
        "tare_weight_kg": None if tare is None else str(tare),
        "net_weight_kg": str(net),
        "gross_weight_kg": None if not known else str(net + Decimal(tare)),
        "net_volume_l": str(volume) if volume_known else None,
        "weight_known": known,
        "dimensions_known": all(value is not None for value in dims.values()),
        **{key: None if value is None else str(value) for key, value in dims.items()},
    }


def location_occupancy(session: Session, location: Location) -> dict[str, Any]:
    """What is standing there now: quantity per UoM, number of HUs, weight if known."""
    rows = session.execute(
        select(StockBalance.uom, StockBalance.identity_id, StockBalance.on_hand)
        .where(StockBalance.location_id == location.id, StockBalance.on_hand > 0)
    ).all()
    per_uom: dict[str, Decimal] = {}
    for uom, _identity, on_hand in rows:
        per_uom[uom] = per_uom.get(uom, ZERO) + Decimal(on_hand)
    hus = session.scalars(select(HandlingUnit).where(
        HandlingUnit.location_id == location.id)).all()
    weights = [hu_physical(session, hu) for hu in hus]
    known = all(item["weight_known"] for item in weights) if weights else True
    if not weights:
        # Nothing stands there: the occupied weight is zero, not "unknown".
        total_weight: Decimal | None = ZERO
    elif known:
        total_weight = sum((Decimal(item["gross_weight_kg"]) for item in weights), ZERO)
    else:
        total_weight = None
    return {
        "location_id": location.id,
        "code": location.code,
        "quantity_by_uom": {uom: str(qty) for uom, qty in per_uom.items()},
        "hu_count": len(hus),
        "occupied_weight_kg": None if total_weight is None else str(total_weight),
        "weight_known": known,
        "capacity": None if location.capacity is None else str(location.capacity),
        "capacity_uom": location.capacity_uom,
        "max_weight": None if location.max_weight is None else str(location.max_weight),
        "max_volume_l": (None if location.max_volume_l is None
                         else str(location.max_volume_l)),
    }


def evaluate(
    session: Session,
    *,
    location: Location,
    hu: HandlingUnit | None = None,
    product_id: int | None = None,
    qty: Decimal | str | None = None,
    uom: str | None = None,
    owner_id: int | None = None,
) -> dict[str, Any]:
    """Can this load stand here? Returns `{allowed, reasons[], facts{}}`.

    Refusals are explicit and typed so a caller (or a planner) can explain *why*, and a
    missing measurement is reported as `weight_unknown` rather than accepted.
    """
    reasons: list[str] = []
    facts: dict[str, Any] = {}
    if not location.active:
        reasons.append("location_inactive")
    if location.storage_mode == "fixed" and hu is None:
        # A fixed location without an assigned HU is fine; assignment is checked elsewhere.
        facts["storage_mode"] = "fixed"

    restrictions = session.scalars(select(LocationRestriction).where(
        LocationRestriction.location_id == location.id,
        LocationRestriction.active.is_(True))).all()
    hu_type_code = None
    if hu is not None:
        hu_type_code = hu.hu_type_code or hu.hu_type
        for row in restrictions:
            if row.kind == "hu_type" and row.ref_code not in (None, hu_type_code):
                reasons.append(f"hu_type_not_allowed:{row.ref_code}")
            if row.kind == "owner" and owner_id is not None and row.ref_code != str(owner_id):
                reasons.append(f"owner_not_allowed:{row.ref_code}")
    if product_id is not None:
        product = session.get(Product, product_id)
        for row in restrictions:
            if row.kind == "product" and product is not None and row.ref_code != product.sku:
                reasons.append(f"product_not_allowed:{row.ref_code}")
            if row.kind == "product_category" and product is not None:
                category = (product.name or "").split(" ")[0]
                if row.ref_code not in (None, category):
                    reasons.append(f"category_not_allowed:{row.ref_code}")

    # quantity capacity - only comparable inside one unit of measure
    if location.capacity is not None and qty is not None:
        if uom is None or location.capacity_uom is None or uom != location.capacity_uom:
            reasons.append("capacity_uom_mismatch")
        else:
            occupied = Decimal(location_occupancy(
                session, location)["quantity_by_uom"].get(uom, "0"))
            if occupied + Decimal(str(qty)) > Decimal(location.capacity):
                reasons.append("capacity_exceeded")
            facts["occupied_qty"] = str(occupied)
            facts["capacity"] = str(location.capacity)

    # weight
    if location.max_weight is not None:
        if hu is not None:
            physical = hu_physical(session, hu)
            if not physical["weight_known"]:
                reasons.append("weight_unknown")
            else:
                occupied = location_occupancy(session, location)
                already = occupied["occupied_weight_kg"]
                if already is None:
                    reasons.append("weight_unknown")
                else:
                    total = Decimal(already) + Decimal(physical["gross_weight_kg"])
                    if total > Decimal(location.max_weight):
                        reasons.append("weight_exceeded")
                    facts["occupied_weight_kg"] = str(already)
                    facts["incoming_weight_kg"] = physical["gross_weight_kg"]
                    facts["max_weight"] = str(location.max_weight)
        elif product_id is not None and qty is not None:
            # No HU, but the load is described by product + quantity: weigh it that way.
            product = session.get(Product, product_id)
            if product is None or product.unit_net_weight_kg is None:
                reasons.append("weight_unknown")
            else:
                incoming = Decimal(str(qty)) * Decimal(product.unit_net_weight_kg)
                occupied = location_occupancy(session, location)
                already = occupied["occupied_weight_kg"]
                if already is None:
                    reasons.append("weight_unknown")
                else:
                    if Decimal(already) + incoming > Decimal(location.max_weight):
                        reasons.append("weight_exceeded")
                    facts["occupied_weight_kg"] = str(already)
                    facts["incoming_weight_kg"] = str(incoming)
        else:
            reasons.append("weight_unknown")

    # volume / dimensions
    if location.max_volume_l is not None:
        if hu is None:
            # Same rule as weight: a described load can be computed, an undescribed one
            # cannot be proven to fit.
            product = session.get(Product, product_id) if product_id is not None else None
            if product is None or product.unit_volume_l is None or qty is None:
                reasons.append("volume_unknown")
            else:
                volume = Decimal(str(qty)) * Decimal(product.unit_volume_l)
                if volume > Decimal(location.max_volume_l):
                    reasons.append("volume_exceeded")
        else:
            physical = hu_physical(session, hu)
            if physical["net_volume_l"] is None or not physical["dimensions_known"]:
                reasons.append("volume_unknown")
    if hu is not None and all(getattr(location, f) is not None for f in
                              ("length_cm", "width_cm", "height_cm")):
        physical = hu_physical(session, hu)
        if not physical["dimensions_known"]:
            reasons.append("dimensions_unknown")
        else:
            for axis in ("length_cm", "width_cm", "height_cm"):
                if Decimal(physical[axis]) > Decimal(getattr(location, axis)):
                    reasons.append(f"dimension_exceeded:{axis}")

    return {"location_id": location.id, "code": location.code,
            "allowed": not reasons, "reasons": reasons, "facts": facts}


def legal_candidates(
    session: Session,
    *,
    warehouse_id: int,
    hu: HandlingUnit | None = None,
    product_id: int | None = None,
    qty: Decimal | str | None = None,
    uom: str | None = None,
    owner_id: int | None = None,
    include_fixed: bool = True,
) -> list[dict[str, Any]]:
    """Locations that pass every physical and business rule, in the existing order.

    Deterministic filtering plus the established ordering (`pick_sequence`, code) - no
    optimisation, and nothing here changes stock.
    """
    stmt = (select(Location)
            .where(Location.warehouse_id == warehouse_id, Location.active.is_(True))
            .order_by(Location.pick_sequence, Location.code))
    out: list[dict[str, Any]] = []
    for location in session.scalars(stmt).all():
        if not include_fixed and location.storage_mode == "fixed":
            continue
        verdict = evaluate(session, location=location, hu=hu, product_id=product_id,
                           qty=qty, uom=uom, owner_id=owner_id)
        if verdict["allowed"]:
            out.append(verdict)
    return out


def assert_location_accepts(session: Session, **kwargs) -> dict[str, Any]:
    """Refuse with a typed equipment error when the location cannot take the load."""
    verdict = evaluate(session, **kwargs)
    if not verdict["allowed"]:
        raise EquipmentError(
            f"location {verdict['code']} refuses the load: "
            f"{', '.join(verdict['reasons'])}",
        )
    return verdict


def stack_of(session: Session, *, location_id: int) -> StorageStack | None:
    return session.scalar(select(StorageStack).where(
        StorageStack.location_id == location_id, StorageStack.active.is_(True)))


def _location(session: Session, location_id: int) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    return location


def _first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None
