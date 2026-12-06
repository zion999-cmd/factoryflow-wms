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
from factoryflow.domain.hu import Carrier, HandlingUnit, HuType
from factoryflow.domain.masterdata import (
    StackPosition,
    Aisle,
    LocationRestriction,
    Rack,
    StorageStack,
    Workstation,
    WorkstationLocation,
)
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.services import masterdata_service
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
    """Weight and volume of a load, with explicit semantics and no double counting.

    Composition (each part counted exactly once):

    ``gross = own goods net + Σ(child gross) + own container tare + load carrier tare``

    * *own goods* are the balances whose identity sits directly in this HU;
    * a nested child contributes its own gross (its goods plus its container), so its stock
      is never added again at the parent;
    * *tare* is the container itself (`hu.tare_weight_kg`, else the HU type's tare) and the
      physical appliance it stands on (`carrier.tare_weight_kg`), which are different things;
    * an explicitly measured `hu.net_weight_kg` wins over the computed goods weight.

    Anything unknown makes the total unknown; it is never replaced by zero.
    """
    from factoryflow.services import hu_service

    hu_type = session.scalar(select(HuType).where(
        HuType.code == (hu.hu_type_code or hu.hu_type)))
    own_tare = _first_not_none(hu.tare_weight_kg,
                               hu_type.tare_weight_kg if hu_type else None)
    carrier = session.get(Carrier, hu.carrier_id) if hu.carrier_id else None
    carrier_tare = carrier.tare_weight_kg if carrier is not None else None

    contents = hu_service.contents(session, hu, include_nested=False)
    known = True
    net = ZERO if hu.net_weight_kg is None else Decimal(hu.net_weight_kg)
    volume = ZERO
    for item in contents:
        product = session.get(Product, item["product_id"])
        qty = Decimal(item["qty"])
        if hu.net_weight_kg is None:
            if product is None or product.unit_net_weight_kg is None:
                known = False
            else:
                net += qty * Decimal(product.unit_net_weight_kg)
        if product is None or product.unit_volume_l is None:
            known = False
        else:
            volume += qty * Decimal(product.unit_volume_l)

    children = session.scalars(select(HandlingUnit).where(
        HandlingUnit.parent_hu_id == hu.id)).all()
    child_gross = ZERO
    for child in children:
        child_physical = hu_physical(session, child)
        if not child_physical["weight_known"]:
            known = False
        else:
            child_gross += Decimal(child_physical["gross_weight_kg"])
        if child_physical["net_volume_l"] is None:
            known = False
        else:
            volume += Decimal(child_physical["net_volume_l"])

    if own_tare is None:
        known = False
    gross = None if not known else net + child_gross + Decimal(own_tare or 0) + Decimal(
        carrier_tare or 0)
    dims = {
        "length_cm": _first_not_none(hu.length_cm, hu_type.length_cm if hu_type else None),
        "width_cm": _first_not_none(hu.width_cm, hu_type.width_cm if hu_type else None),
        "height_cm": _first_not_none(hu.height_cm, hu_type.height_cm if hu_type else None),
    }
    return {
        "hu_id": hu.id,
        "code": hu.code,
        "measured_net_weight_kg": None if hu.net_weight_kg is None else str(hu.net_weight_kg),
        "computed_net_weight_kg": str(net),
        "child_weight_kg": str(child_gross),
        "container_tare_kg": None if own_tare is None else str(own_tare),
        "carrier_tare_kg": None if carrier_tare is None else str(carrier_tare),
        "net_weight_kg": str(net),
        "gross_weight_kg": gross,
        "net_volume_l": str(volume),
        "weight_known": known,
        "dimensions_known": all(value is not None for value in dims.values()),
        "missing": [name for name, ok in (
            ("weight", known), ("dimensions", all(v is not None for v in dims.values()))
        ) if not ok],
        **{key: None if value is None else str(value) for key, value in dims.items()},
    }


def location_occupancy(session: Session, location: Location,
                        *, exclude_hu_id: int | None = None) -> dict[str, Any]:
    """What stands there now.

    Quantity covers **all** stock at the location - loose stock and stock inside HUs - because
    a balance is a balance. Weight and volume add the loose remainder (no HU) and the HU gross
    (which already contains its own contents), so nothing is counted twice.
    """
    rows = session.execute(
        select(StockBalance.uom, StockBalance.identity_id, StockBalance.on_hand)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == location.id, StockBalance.on_hand > 0)
    ).all()
    per_uom: dict[str, Decimal] = {}
    loose_weight = ZERO
    loose_volume = ZERO
    weight_known = True
    volume_known = True
    for uom, identity_id, on_hand in rows:
        per_uom[uom] = per_uom.get(uom, ZERO) + Decimal(on_hand)
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None or identity.hu_id is not None:
            continue  # inside an HU: counted through the HU gross below
        product = session.get(Product, identity.product_id)
        qty = Decimal(on_hand)
        if product is None or product.unit_net_weight_kg is None:
            weight_known = False
        else:
            loose_weight += qty * Decimal(product.unit_net_weight_kg)
        if product is None or product.unit_volume_l is None:
            volume_known = False
        else:
            loose_volume += qty * Decimal(product.unit_volume_l)

    hus = session.scalars(select(HandlingUnit).where(
        HandlingUnit.location_id == location.id,
        HandlingUnit.parent_hu_id.is_(None))).all()
    hu_weight = ZERO
    hu_volume = ZERO
    for hu in hus:
        if exclude_hu_id is not None and hu.id == exclude_hu_id:
            continue
        physical = hu_physical(session, hu)
        if not physical["weight_known"]:
            weight_known = False
        else:
            hu_weight += Decimal(physical["gross_weight_kg"])
        hu_volume += Decimal(physical["net_volume_l"] or 0)

    occupied_weight = (loose_weight + hu_weight) if weight_known else None
    occupied_volume = (loose_volume + hu_volume) if volume_known else None
    return {
        "location_id": location.id,
        "code": location.code,
        "quantity_by_uom": {uom: str(qty) for uom, qty in per_uom.items()},
        "hu_count": len(hus),
        "occupied_weight_kg": None if occupied_weight is None else str(occupied_weight),
        "occupied_volume_l": None if occupied_volume is None else str(occupied_volume),
        "weight_known": weight_known,
        "volume_known": volume_known,
        "capacity": None if location.capacity is None else str(location.capacity),
        "capacity_uom": location.capacity_uom,
        "max_weight": None if location.max_weight is None else str(location.max_weight),
        "max_volume_l": (None if location.max_volume_l is None
                         else str(location.max_volume_l)),
        "remaining": _remaining(location, per_uom,
                               occupied_weight, occupied_volume),
    }


def _remaining(location: Location, per_uom: dict[str, Decimal],
               occupied_weight: Decimal | None,
               occupied_volume: Decimal | None) -> dict[str, Any]:
    """Actual head-room, not just the configured limit (P0005.3 review §2)."""
    remaining: dict[str, Any] = {}
    if location.capacity is not None and location.capacity_uom is not None:
        used = per_uom.get(location.capacity_uom, ZERO)
        remaining["quantity"] = str(Decimal(location.capacity) - used)
        remaining["quantity_uom"] = location.capacity_uom
    if location.max_weight is not None:
        remaining["weight_kg"] = (None if occupied_weight is None
                                  else str(Decimal(location.max_weight) - occupied_weight))
    if location.max_volume_l is not None:
        remaining["volume_l"] = (None if occupied_volume is None
                                 else str(Decimal(location.max_volume_l) - occupied_volume))
    return remaining


def evaluate(
    session: Session,
    *,
    location: Location,
    hu: HandlingUnit | None = None,
    product_id: int | None = None,
    qty: Decimal | str | None = None,
    uom: str | None = None,
    owner_id: int | None = None,
    exclude_hu_id: int | None = None,
) -> dict[str, Any]:
    """Can this load stand here? `{allowed, reasons[], facts{}}`, evaluated once.

    A whole-pallet check derives product, owner, quantity and unit **from the HU itself**
    when the caller does not name them, so a move or a putaway cannot bypass the limits by
    omitting arguments. Re-validating an HU that is already here excludes its own current
    contribution, otherwise the second check would count it twice.
    """
    reasons: list[str] = []
    facts: dict[str, Any] = {}
    if not location.active:
        reasons.append("location_inactive")
    for field in ("aisle", "rack"):
        reference = session.get(Aisle if field == "aisle" else Rack,
                               getattr(location, f"{field}_id") or 0)
        if reference is not None and not reference.active:
            reasons.append(f"{field}_inactive")

    if hu is not None and qty is None:
        # Derive the load from the HU's real content: never trust an omission.
        derived = _hu_load(session, hu)
        product_id = product_id if product_id is not None else derived["product_id"]
        owner_id = owner_id if owner_id is not None else derived["owner_id"]
        qty = derived["qty"] if derived["qty"] is not None else None
        uom = uom if uom is not None else derived["uom"]
        facts["derived_from_hu"] = True

    mode_reason = evaluate_storage_mode(session, location=location, hu=hu,
                                        product_id=product_id)
    if mode_reason:
        reasons.append(mode_reason)

    restrictions = session.scalars(select(LocationRestriction).where(
        LocationRestriction.location_id == location.id,
        LocationRestriction.active.is_(True))).all()
    product = session.get(Product, product_id) if product_id is not None else None
    hu_type_code = (hu.hu_type_code or hu.hu_type) if hu is not None else None
    for row in restrictions:
        if row.kind == "hu_type" and hu_type_code is not None:
            if row.ref_code not in (None, hu_type_code):
                reasons.append(f"hu_type_not_allowed:{row.ref_code}")
        if row.kind == "product" and product is not None:
            if row.ref_code != product.sku:
                reasons.append(f"product_not_allowed:{row.ref_code}")
        if row.kind == "product_category" and product is not None:
            if row.ref_code != (product.category or ""):
                reasons.append(f"category_not_allowed:{row.ref_code}")
        if row.kind == "owner" and owner_id is not None:
            if row.ref_code != str(owner_id):
                reasons.append(f"owner_not_allowed:{row.ref_code}")

    occupancy = location_occupancy(session, location, exclude_hu_id=exclude_hu_id)

    # --- quantity: only comparable inside one unit of measure -------------------
    if location.capacity is not None:
        if qty is None or uom is None:
            reasons.append("quantity_unknown")
        elif location.capacity_uom is None:
            # Legacy rows carry a capacity without declaring its unit. Their number was
            # always compared against quantities of the same unit, so only same-unit stock
            # is summed here - never a cross-unit total.
            occupied = Decimal(occupancy["quantity_by_uom"].get(uom, "0"))
            if occupied + Decimal(str(qty)) > Decimal(location.capacity):
                reasons.append("capacity_exceeded")
            facts["capacity_uom_missing"] = True
            facts["occupied_qty"] = str(occupied)
            facts["capacity"] = str(location.capacity)
        elif uom != location.capacity_uom:
            reasons.append("capacity_uom_mismatch")
        else:
            occupied = Decimal(occupancy["quantity_by_uom"].get(uom, "0"))
            if occupied + Decimal(str(qty)) > Decimal(location.capacity):
                reasons.append("capacity_exceeded")
            facts["occupied_qty"] = str(occupied)
            facts["capacity"] = str(location.capacity)

    # --- weight ----------------------------------------------------------------
    if location.max_weight is not None:
        incoming = None
        if hu is not None:
            physical = hu_physical(session, hu)
            facts["incoming_weight_kg"] = physical["gross_weight_kg"]
            if not physical["weight_known"]:
                reasons.append("weight_unknown")
            else:
                incoming = Decimal(physical["gross_weight_kg"])
        elif product is not None and qty is not None:
            if product.unit_net_weight_kg is None:
                reasons.append("weight_unknown")
            else:
                incoming = Decimal(str(qty)) * Decimal(product.unit_net_weight_kg)
                facts["incoming_weight_kg"] = str(incoming)
        else:
            reasons.append("weight_unknown")
        occupied = occupancy["occupied_weight_kg"]
        if incoming is not None:
            if occupied is None:
                reasons.append("weight_unknown")
            elif Decimal(occupied) + incoming > Decimal(location.max_weight):
                reasons.append("weight_exceeded")
            facts["occupied_weight_kg"] = occupied

    # --- volume ----------------------------------------------------------------
    if location.max_volume_l is not None:
        incoming_volume = None
        if hu is not None:
            physical = hu_physical(session, hu)
            if physical["net_volume_l"] is not None:
                incoming_volume = Decimal(physical["net_volume_l"])
        elif product is not None and qty is not None and product.unit_volume_l is not None:
            incoming_volume = Decimal(str(qty)) * Decimal(product.unit_volume_l)
        occupied_volume = occupancy["occupied_volume_l"]
        if incoming_volume is None or occupied_volume is None:
            reasons.append("volume_unknown")
        else:
            if Decimal(occupied_volume) + incoming_volume > Decimal(location.max_volume_l):
                reasons.append("volume_exceeded")
            facts["occupied_volume_l"] = occupied_volume
            facts["incoming_volume_l"] = str(incoming_volume)
            facts["max_volume_l"] = str(location.max_volume_l)

    # --- dimensions: every axis that is configured counts -----------------------
    if hu is not None:
        physical = hu_physical(session, hu)
        configured = {axis: getattr(location, axis) for axis in
                      ("length_cm", "width_cm", "height_cm")
                      if getattr(location, axis) is not None}
        for axis, limit in configured.items():
            if physical[axis] is None:
                reasons.append(f"dimensions_unknown:{axis}")
            elif Decimal(physical[axis]) > Decimal(limit):
                reasons.append(f"dimension_exceeded:{axis}")
        if configured:
            facts["dimensions"] = {axis: physical[axis] for axis in configured}

    # --- container limits registered on the HU type (P0005.2) -------------------
    if hu is not None:
        hu_type = session.scalar(select(HuType).where(
            HuType.code == (hu.hu_type_code or hu.hu_type)))
        if hu_type is not None:
            physical = hu_physical(session, hu)
            if hu_type.max_weight_kg is not None:
                if not physical["weight_known"]:
                    reasons.append("container_weight_unknown")
                elif Decimal(physical["gross_weight_kg"]) > Decimal(hu_type.max_weight_kg):
                    reasons.append("container_weight_exceeded")
            if hu_type.capacity_l is not None:
                if physical["net_volume_l"] is None:
                    reasons.append("container_volume_unknown")
                elif Decimal(physical["net_volume_l"]) > Decimal(hu_type.capacity_l):
                    reasons.append("container_volume_exceeded")

    return {"location_id": location.id, "code": location.code,
            "allowed": not reasons, "reasons": reasons, "facts": facts}


def evaluate_storage_mode(session: Session, *, location: Location,
                          hu: HandlingUnit | None,
                          product_id: int | None) -> str | None:
    """Storage-mode rule. Returns a refusal reason, or None when the load is allowed.

    * `random`: any legal product/HU - the location is chosen per putaway.
    * `fixed`: an explicit assignment (product or category restriction) must exist and the
      load must match it; a fixed location without an assignment is a configuration error,
      not "anything goes".
    * `mixed`: both are acceptable, assignment only narrows what may come here.
    """
    mode = location.storage_mode or "mixed"
    if mode == "random":
        return None
    assignments = session.scalars(select(LocationRestriction).where(
        LocationRestriction.location_id == location.id,
        LocationRestriction.active.is_(True),
        LocationRestriction.kind.in_(("product", "product_category")))).all()
    if mode == "fixed" and not assignments:
        return "fixed_without_assignment"
    if not assignments:
        return None
    product = session.get(Product, product_id) if product_id is not None else None
    for row in assignments:
        if row.kind == "product" and product is not None and row.ref_code == product.sku:
            return None
        if (row.kind == "product_category" and product is not None
                and row.ref_code == (product.category or "")):
            return None
    return "not_assigned_to_fixed_location"


def _hu_load(session: Session, hu: HandlingUnit) -> dict[str, Any]:
    """The load an HU actually carries: product, quantity, unit and owner."""
    from factoryflow.services import hu_service

    contents = hu_service.contents(session, hu, include_nested=True)
    products = {item["product_id"] for item in contents}
    uoms = {item["uom"] for item in contents}
    total = sum((Decimal(item["qty"]) for item in contents), ZERO)
    owner = hu.owner_id
    if len(contents) == 1:
        identity = session.get(InventoryIdentity, int(contents[0]["identity_id"]))
        owner = identity.owner_id if identity is not None else owner
    return {"product_id": products.pop() if len(products) == 1 else None,
            "qty": total if contents else None,
            "uom": uoms.pop() if len(uoms) == 1 else None,
            "owner_id": owner,
            "mixed": len(products) > 1 or len(uoms) > 1}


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
    exclude_location_ids: Iterable[int] = (),
) -> list[dict[str, Any]]:
    """Locations that are genuinely usable for this load, in the established order.

    "Usable" means: the resource chain is active, the location is allocatable under the
    existing master-data rule, the storage mode accepts the load, every physical limit passes
    with head-room to spare, and - when the location is a stack - a legal position is free.
    Ordering stays deterministic (`pick_sequence`, code); nothing here changes stock.
    """
    from factoryflow.services import stack_service

    excluded = set(int(item) for item in exclude_location_ids)
    stmt = (select(Location)
            .where(Location.warehouse_id == warehouse_id, Location.active.is_(True))
            .order_by(Location.pick_sequence, Location.code))
    out: list[dict[str, Any]] = []
    for location in session.scalars(stmt).all():
        if location.id in excluded:
            continue
        if location.storage_mode == "fixed" and not include_fixed:
            continue
        if not masterdata_service.location_is_allocatable(session, location):
            continue
        verdict = evaluate(session, location=location, hu=hu, product_id=product_id,
                           qty=qty, uom=uom, owner_id=owner_id,
                           exclude_hu_id=hu.id if hu is not None else None)
        if not verdict["allowed"]:
            continue
        stack = stack_of(session, location_id=location.id)
        if stack is not None:
            if hu is not None and session.scalar(select(StackPosition).where(
                    StackPosition.stack_id == stack.id,
                    StackPosition.occupied_by_hu_id == hu.id)) is not None:
                pass  # already standing there: its own position is fine
            elif not stack_service._has_free_position(session, stack):
                continue
        out.append({**verdict,
                    "remaining": location_occupancy(session, location)["remaining"],
                    "storage_mode": location.storage_mode})
    return out


def assert_location_accepts(session: Session, **kwargs) -> dict[str, Any]:
    """Refuse with a typed equipment error when the location cannot take the load."""
    verdict = evaluate(session, **kwargs)
    if not verdict["allowed"]:
        raise EquipmentError(
            f"location {verdict['code']} refused ({', '.join(verdict['reasons'])})"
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
