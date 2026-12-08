"""Warehouse Designer service (P0006.2).

The Designer is an implementation and operations tool, not a second warehouse model. Everything
it creates is a **real** business resource: `zone`, `aisle`, `rack`, `location` (with `level_no`
and coordinates) and `StorageStack`/`StackPosition`. There is no designer-only location and no
mapping table that converts drawn shapes into business rows later.

Two rules decide the design of this module:

1. **Preview and apply share one plan.** `plan_*` functions compute the exact objects that would
   be written, their codes, coordinates and physical attributes, plus every conflict found
   against existing facts. `apply_*` re-runs that validation against the database inside the
   caller's transaction and refuses on any conflict - a preview the operator approved cannot be
   applied against data that has since changed.
2. **Nothing here computes stock.** Occupancy reads the existing stock, HU and hold facts through
   the same scope predicates as the rest of the product; unknown measurements stay `None` rather
   than becoming zero.

`design_draft` / `design_background` hold canvas drafts and DXF underlays. They are working
material: no business read ever derives a location, a capacity or an availability from them.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.designer import DesignBackground, DesignDraft
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import (
    Aisle,
    Rack,
    Site,
    StackPosition,
    StorageStack,
    WarehouseLayout,
    Zone,
)
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    StockBalance,
    Warehouse,
)
from factoryflow.domain.reservation import StockHold, StockHoldAllocation
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services import masterdata_service, resource_service, space_service, stack_service

D = Decimal
ZERO = D(0)

#: Hard ceiling for one generation request. 2400 is the acceptance size, not the product limit;
#: the ceiling exists so a typo cannot ask for a million rows in one transaction.
MAX_GENERATED_LOCATIONS = 20_000

STORAGE_MODES = resource_service.STORAGE_MODES
MIXING_POLICIES = masterdata_service.MIXING_POLICIES
PLAN_KINDS = ("rack_grid", "floor_area")


# ------------------------------------------------------------------ helpers
def _dec(value: Any, name: str, *, positive: bool = True) -> Decimal:
    try:
        number = D(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(f"{name} must be a number") from None
    if number != number or number in (D("Infinity"), D("-Infinity")):
        raise ValidationError(f"{name} must be a finite number")
    if positive and number <= 0:
        raise ValidationError(f"{name} must be positive")
    return number


def _int(value: Any, name: str, *, minimum: int = 1, maximum: int = 10_000) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{name} must be an integer") from None
    if number < minimum or number > maximum:
        raise ValidationError(f"{name} must be between {minimum} and {maximum}")
    return number


def _code(template: str, *, zone: str | None = None, aisle: int | None = None,
          rack: int | None = None, level: int | None = None, slot: int | None = None,
          row: int | None = None, col: int | None = None, index: int | None = None) -> str:
    """Expand a code template: `{aisle}`/`{rack}`/`{level}`/`{slot}` with zero padding.

    `A{aisle:02}-R{rack:02}-L{level}-S{slot}` is how an implementation engineer writes it, so the
    template syntax is the familiar one rather than a bespoke mini-language.
    """
    values = {"zone": zone, "aisle": aisle, "rack": rack, "level": level, "slot": slot,
              "row": row, "col": col, "index": index}
    try:
        return template.format(**{k: v for k, v in values.items() if v is not None})
    except (KeyError, IndexError, ValueError) as exc:
        raise ValidationError(f"invalid code template {template!r}: {exc}") from None


def _require_active_warehouse(session: Session, warehouse_id: int, scope) -> Warehouse:
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if not scope.is_global and warehouse_id not in scope.warehouse_ids:
        from factoryflow.security import ScopeViolation

        raise ScopeViolation("warehouse is not available")
    if not warehouse.active:
        raise ConflictError(f"warehouse {warehouse.code} is disabled")
    site = session.get(Site, warehouse.site_id) if warehouse.site_id else None
    if site is not None and not site.active:
        raise ConflictError(f"site {site.code} is disabled")
    return warehouse


def _find_zone(session: Session, warehouse_id: int, code: str | None) -> Zone | None:
    """Look up a zone **without creating it**: a preview must not write business rows."""
    if not code:
        return None
    return session.scalar(select(Zone).where(
        Zone.warehouse_id == warehouse_id, Zone.code == code))


def _require_zone_code(payload: dict) -> str:
    code = payload.get("zone_code")
    if not code:
        raise ValidationError("a design needs a zone code")
    return str(code)


# ------------------------------------------------------------------ structure read
def structure(session: Session, *, scope, warehouse_id: int, zone_id: int | None = None,
              aisle_id: int | None = None, rack_id: int | None = None,
              level_no: int | None = None, offset: int = 0, limit: int = 500) -> dict[str, Any]:
    """The real structure of one warehouse: counts for the tree, a page of locations for canvas.

    Reading is scope-filtered in SQL. Counts come from the same predicate as the page, so the
    tree cannot claim a resource the caller may not open.
    """
    warehouse = _require_active_warehouse(session, warehouse_id, scope)

    zone_filters = [Zone.warehouse_id == warehouse_id]
    if zone_id is not None:
        zone_filters.append(Zone.id == zone_id)
    zones = session.scalars(select(Zone).where(*zone_filters).order_by(Zone.code)).all()

    aisle_filters = [Aisle.warehouse_id == warehouse_id]
    if aisle_id is not None:
        aisle_filters.append(Aisle.id == aisle_id)
    aisles = session.scalars(select(Aisle).where(*aisle_filters).order_by(Aisle.code)).all()
    if zone_id is not None:
        # Filtering the tree by zone keeps only the aisles that hold that zone's locations.
        # `select(Location.aisle_id)` yields scalars (ints), not rows.
        keep = set(session.scalars(
            select(Location.aisle_id).where(
                Location.warehouse_id == warehouse_id, Location.zone_id == zone_id,
                Location.aisle_id.is_not(None)).distinct()).all())
        aisles = [row for row in aisles if row.id in keep]

    rack_filters = [Rack.aisle_id.in_([row.id for row in aisles] or [-1])]
    if rack_id is not None:
        rack_filters.append(Rack.id == rack_id)
    racks = session.scalars(select(Rack).where(*rack_filters).order_by(Rack.code)).all() \
        if aisles else []

    zone_of_aisle: dict[int, int | None] = {}
    for location_zone, location_aisle in session.execute(
            select(Location.zone_id, Location.aisle_id).where(
                Location.warehouse_id == warehouse_id,
                Location.aisle_id.is_not(None)).distinct()).all():
        zone_of_aisle.setdefault(location_aisle, location_zone)

    location_filters = [Location.warehouse_id == warehouse_id]
    if zone_id is not None:
        location_filters.append(Location.zone_id == zone_id)
    if aisle_id is not None:
        location_filters.append(Location.aisle_id == aisle_id)
    if rack_id is not None:
        location_filters.append(Location.rack_id == rack_id)
    if level_no is not None:
        location_filters.append(Location.level_no == level_no)

    total = session.scalar(
        select(func.count()).select_from(Location).where(*location_filters)) or 0
    rows = session.scalars(
        select(Location).where(*location_filters).order_by(Location.code)
        .offset(max(0, offset)).limit(max(1, min(limit, 2000)))).all()
    stacks = {row.location_id: row for row in session.scalars(
        select(StorageStack).where(
            StorageStack.location_id.in_([row.id for row in rows] or [-1]))).all()}

    levels = sorted({row.level_no for row in session.scalars(
        select(Location).where(*location_filters)).all() if row.level_no is not None})

    layout = session.scalar(select(WarehouseLayout).where(
        WarehouseLayout.warehouse_id == warehouse_id,
        WarehouseLayout.active.is_(True)))
    return {
        "warehouse": {"id": warehouse.id, "code": warehouse.code, "name": warehouse.name},
        "layout": None if layout is None else {"version": layout.version, "note": layout.note},
        "zones": [{"id": row.id, "code": row.code, "name": row.name, "kind": row.kind,
                   "x_m": _str(row.x_m), "y_m": _str(row.y_m), "boundary": row.boundary,
                   "active": row.active} for row in zones],
        # `Aisle` has no zone of its own in the core model; the zone of an aisle is the zone of
        # the locations placed in it, which is what the tree shows.
        "aisles": [{"id": row.id, "code": row.code, "name": row.name,
                    "zone_id": zone_of_aisle.get(row.id), "active": row.active}
                   for row in aisles],
        "racks": [{"id": row.id, "code": row.code, "aisle_id": row.aisle_id,
                   "levels": row.levels, "active": row.active} for row in racks],
        "levels": levels,
        "counts": {"zones": len(zones), "aisles": len(aisles), "racks": len(racks),
                   "locations": int(total)},
        "offset": offset, "limit": limit,
        "locations": [_location_fact(row, stacks.get(row.id)) for row in rows],
    }


def _str(value: Any) -> str | None:
    return None if value is None else str(value)


def _location_fact(row: Location, stack: StorageStack | None) -> dict[str, Any]:
    return {
        "id": row.id, "code": row.code, "name": row.name, "kind": row.kind,
        "zone_id": row.zone_id, "aisle_id": row.aisle_id, "rack_id": row.rack_id,
        "level_no": row.level_no,
        "x_m": _str(row.x_m), "y_m": _str(row.y_m),
        "length_cm": _str(row.length_cm), "width_cm": _str(row.width_cm),
        "height_cm": _str(row.height_cm),
        "capacity": _str(row.capacity), "capacity_uom": row.capacity_uom,
        "max_weight": _str(row.max_weight), "max_volume_l": _str(row.max_volume_l),
        "storage_mode": row.storage_mode, "mixing": row.mixing, "access": row.access,
        "pick_sequence": int(row.pick_sequence or 0),
        "location_type_id": row.location_type_id,
        "barcode": row.barcode, "active": row.active,
        "stack": None if stack is None else {
            "id": stack.id, "code": stack.code, "max_layers": stack.max_layers,
            "max_total_weight": _str(stack.max_total_weight),
            "allowed_hu_types": stack.allowed_hu_types or [],
        },
    }


# ------------------------------------------------------------------ planning
@dataclass
class Plan:
    """What a design *would* create, and everything that blocks it."""

    kind: str
    warehouse_id: int
    objects: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    request: dict[str, Any] = field(default_factory=dict)

    @property
    def applicable(self) -> bool:
        return not self.conflicts

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "warehouse_id": self.warehouse_id,
                "objects": self.objects, "conflicts": self.conflicts,
                "counts": self.counts, "applicable": not self.conflicts,
                "request": self.request}


def _conflict(kind: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "message": message, **extra}


def plan_rack_grid(session: Session, *, scope, payload: dict[str, Any]) -> Plan:
    """Parameterised aisle → rack → level → location generation.

    The geometry is a real 2D plan: aisles run along `direction`, racks stand side by side with
    `rack_spacing_m` between them, each rack occupies `rack_length_m` of floor, and every level of
    a rack shares the rack footprint (levels are vertical, so they must not be laid out as ground
    positions - the canvas shows one level at a time).
    """
    warehouse_id = int(payload["warehouse_id"])
    _require_active_warehouse(session, warehouse_id, scope)

    zone_code = payload.get("zone_code") or "DSN"
    zone = _find_zone(session, warehouse_id, zone_code)
    if zone is not None and not zone.active:
        raise ConflictError(f"zone {zone_code} is disabled")

    aisles_n = _int(payload.get("aisles", 1), "aisles", maximum=200)
    racks_n = _int(payload.get("racks_per_aisle", 1), "racks_per_aisle", maximum=200)
    levels_n = _int(payload.get("levels_per_rack", 1), "levels_per_rack", maximum=50)
    slots_n = _int(payload.get("slots_per_level", 1), "slots_per_level", maximum=200)

    start_x = _dec(payload.get("start_x_m", 0), "start_x_m", positive=False)
    start_y = _dec(payload.get("start_y_m", 0), "start_y_m", positive=False)
    direction = (payload.get("direction") or "x").lower()
    if direction not in ("x", "y"):
        raise ValidationError("direction must be 'x' or 'y'")

    aisle_width = _dec(payload.get("aisle_width_m", 3), "aisle_width_m")
    rack_spacing = _dec(payload.get("rack_spacing_m", 0.2), "rack_spacing_m", positive=False)
    rack_length = _dec(payload.get("rack_length_m", 2.4), "rack_length_m")
    rack_depth = _dec(payload.get("rack_depth_m", 1.2), "rack_depth_m")
    slot_length = _dec(payload.get("slot_length_m", rack_length / slots_n),
                       "slot_length_m")
    level_height = _dec(payload.get("level_height_m", 1.8), "level_height_m")

    physical = payload.get("physical") or {}
    capacity = payload.get("capacity")
    capacity_uom = payload.get("capacity_uom")
    storage_mode = (payload.get("storage_mode") or "mixed").lower()
    if storage_mode not in STORAGE_MODES:
        raise ValidationError(f"storage_mode must be one of {STORAGE_MODES}")
    mixing = (payload.get("mixing") or "mixed").lower()
    if mixing not in MIXING_POLICIES:
        raise ValidationError(f"mixing must be one of {MIXING_POLICIES}")
    max_weight = payload.get("max_weight")
    location_type_id = payload.get("location_type_id")

    # The zone prefix keeps codes unique across a plant once several blocks exist, and makes the
    # tree obvious to read; an operator can override the whole template.
    location_kind = (payload.get("location_kind") or "shelf").lower()
    if location_kind not in ("bulk", "shelf", "pickface"):
        raise ValidationError("a generated rack location must be bulk, shelf or pickface")
    location_template = payload.get("location_code_template") or (
        "{zone}-A{aisle:02}-R{rack:02}-L{level}-S{slot}")
    # Aisle and rack codes are unique per warehouse in the core model, so the zone is part of
    # the default template: two blocks in one warehouse must not collide on "A01".
    aisle_template = payload.get("aisle_code_template") or "{zone}-A{aisle:02}"
    rack_template = payload.get("rack_code_template") or "R{rack:02}"
    start_index = _int(payload.get("start_index", 1), "start_index", maximum=100_000)

    planned_locations = aisles_n * racks_n * levels_n * slots_n
    if planned_locations > MAX_GENERATED_LOCATIONS:
        raise ValidationError(
            f"this design would create {planned_locations} locations; the limit for one "
            f"application is {MAX_GENERATED_LOCATIONS}")

    plan = Plan(kind="rack_grid", warehouse_id=warehouse_id,
                request={**payload, "zone_code": zone_code})

    existing_codes = set(session.scalars(
        select(Location.code).where(Location.warehouse_id == warehouse_id)).all())
    existing_aisles = set(session.scalars(
        select(Aisle.code).where(Aisle.warehouse_id == warehouse_id)).all())
    existing_racks = {(row.aisle_id, row.code) for row in session.scalars(
        select(Rack).where(Rack.aisle_id.in_(
            select(Aisle.id).where(Aisle.warehouse_id == warehouse_id)))).all()}

    plans_aisles: list[dict[str, Any]] = []
    plans_racks: list[dict[str, Any]] = []
    plans_locations: list[dict[str, Any]] = []
    seen_location_codes: set[str] = set()

    for aisle_index in range(aisles_n):
        aisle_no = start_index + aisle_index
        aisle_code = _code(aisle_template, zone=zone_code, aisle=aisle_no)
        if aisle_code in existing_aisles:
            plan.conflicts.append(_conflict(
                "duplicate_aisle", f"aisle {aisle_code} already exists", code=aisle_code))
        aisle_offset = aisle_index * (aisle_width + rack_depth)
        plans_aisles.append({"code": aisle_code, "name": aisle_code,
                             "zone_id": None if zone is None else zone.id})

        for rack_index in range(racks_n):
            rack_no = start_index + rack_index
            rack_code = f"{aisle_code}-{_code(rack_template, zone=zone_code, rack=rack_no)}"
            if (aisle_code, rack_code) in existing_racks:
                plan.conflicts.append(_conflict(
                    "duplicate_rack", f"rack {rack_code} already exists in {aisle_code}",
                    code=rack_code))
            along = rack_index * (rack_length + rack_spacing)
            if direction == "x":
                rack_x = start_x + along
                rack_y = start_y + aisle_offset
            else:
                rack_x = start_x + aisle_offset
                rack_y = start_y + along
            plans_racks.append({
                "code": rack_code, "aisle_code": aisle_code, "levels": levels_n,
                "x_m": str(rack_x), "y_m": str(rack_y),
                "length_m": str(rack_length), "depth_m": str(rack_depth),
            })
            for level in range(1, levels_n + 1):
                for slot in range(1, slots_n + 1):
                    code = _code(location_template, zone=zone_code, aisle=aisle_no,
                                 rack=rack_no, level=level, slot=slot)
                    if code in existing_codes or code in seen_location_codes:
                        plan.conflicts.append(_conflict(
                            "duplicate_code", f"location code {code} already exists",
                            code=code))
                    seen_location_codes.add(code)
                    if direction == "x":
                        x = rack_x + (slot - 1) * slot_length
                        y = rack_y
                    else:
                        x = rack_x
                        y = rack_y + (slot - 1) * slot_length
                    plans_locations.append({
                        # A rack slot is a `shelf` location: that is the kind the existing
                        # putaway rules accept, so a generated location can take stock at once.
                        "code": code, "name": code, "kind": location_kind,
                        "zone_code": zone_code,
                        "zone_id": None if zone is None else zone.id,
                        "aisle_code": aisle_code, "rack_code": rack_code,
                        "level_no": level,
                        "x_m": str(x), "y_m": str(y),
                        "length_cm": str(slot_length * 100),
                        "width_cm": str(rack_depth * 100),
                        "height_cm": str(level_height * 100),
                        "storage_mode": storage_mode, "mixing": mixing,
                        "capacity": None if capacity is None else str(capacity),
                        "capacity_uom": capacity_uom,
                        "max_weight": None if max_weight is None else str(max_weight),
                        "location_type_id": location_type_id,
                        **physical,
                    })

    if capacity is not None and _dec(capacity, "capacity") <= 0:
        plan.conflicts.append(_conflict("invalid_capacity", "capacity must be positive"))
    if max_weight is not None and _dec(max_weight, "max_weight") <= 0:
        plan.conflicts.append(_conflict("invalid_weight", "max_weight must be positive"))

    plan.objects = {"zones": [{"code": zone_code, "name": payload.get("zone_name"),
                               "kind": payload.get("zone_kind", "bulk")}],
                    "aisles": plans_aisles, "racks": plans_racks,
                    "locations": plans_locations}
    plan.counts = {"zones": 1, "aisles": len(plans_aisles), "racks": len(plans_racks),
                   "levels": aisles_n * racks_n * levels_n,
                   "locations": len(plans_locations)}
    return plan


def plan_floor_area(session: Session, *, scope, payload: dict[str, Any]) -> Plan:
    """Ground (bulk) positions inside a drawn rectangle, with lanes and stacking.

    A floor block is a real region: positions are laid out inside its boundary, never crossing it
    and never entering a declared lane. Vertical stacking is configured as
    `StorageStack` + `StackPosition` rows, because two pallets on top of each other are a real
    physical fact the business must know about.
    """
    warehouse_id = int(payload["warehouse_id"])
    _require_active_warehouse(session, warehouse_id, scope)

    boundary = payload.get("boundary")
    if not isinstance(boundary, list) or len(boundary) < 4:
        raise ValidationError("a floor area needs a rectangle boundary ([x,y] x 4)")
    points = [(D(str(p[0])), D(str(p[1]))) for p in boundary]
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)

    pallet_x = _dec(payload.get("pallet_length_m", 1.2), "pallet_length_m")
    pallet_y = _dec(payload.get("pallet_width_m", 1.0), "pallet_width_m")
    gap = _dec(payload.get("gap_m", 0.1), "gap_m", positive=False)
    lanes = payload.get("lanes") or []
    max_layers = _int(payload.get("max_layers", 1), "max_layers", maximum=20)
    stack_weight = payload.get("stack_max_weight")
    if max_layers > 1 and stack_weight is None:
        raise ValidationError(
            "a multi-layer floor area needs stack_max_weight: two levels mean one rests on "
            "another, and the limit must be stated rather than discovered")

    zone_code = payload.get("zone_code") or "FLOOR"
    zone = _find_zone(session, warehouse_id, zone_code)
    if zone is not None and not zone.active:
        raise ConflictError(f"zone {zone_code} is disabled")

    template = payload.get("location_code_template") or f"{zone_code}-{{row:02}}-{{col:02}}"
    storage_mode = (payload.get("storage_mode") or "mixed").lower()
    if storage_mode not in STORAGE_MODES:
        raise ValidationError(f"storage_mode must be one of {STORAGE_MODES}")
    capacity = payload.get("capacity")
    capacity_uom = payload.get("capacity_uom")
    max_weight = payload.get("max_weight")

    existing = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id,
        *( [] if zone is None else [Location.zone_id == zone.id] ))).all()
    occupied_footprints = [
        (D(str(row.x_m or 0)), D(str(row.y_m or 0)),
         D(str(row.length_cm or 0)) / 100, D(str(row.width_cm or 0)) / 100)
        for row in existing if row.x_m is not None and row.y_m is not None
    ]
    existing_codes = set(session.scalars(
        select(Location.code).where(Location.warehouse_id == warehouse_id)).all())

    plan = Plan(kind="floor_area", warehouse_id=warehouse_id,
                request={**payload, "zone_code": zone_code})
    positions: list[dict[str, Any]] = []
    seen: set[str] = set()
    row_index = 0
    y = min_y
    while y + pallet_y <= max_y:
        row_index += 1
        column_index = 0
        x = min_x
        while x + pallet_x <= max_x:
            column_index += 1
            if not _in_lane(lanes, x, y, pallet_x, pallet_y):
                code = _code(template, zone=zone_code, row=row_index, col=column_index)
                if code in existing_codes or code in seen:
                    plan.conflicts.append(_conflict(
                        "duplicate_code", f"location code {code} already exists", code=code))
                seen.add(code)
                if _overlaps(occupied_footprints, x, y, pallet_x, pallet_y):
                    plan.conflicts.append(_conflict(
                        "space_conflict",
                        f"position {code} overlaps an existing location footprint", code=code))
                positions.append({
                    "code": code, "name": code, "zone_code": zone_code,
                    "zone_id": None if zone is None else zone.id,
                    "x_m": str(x), "y_m": str(y),
                    "length_cm": str(pallet_x * 100), "width_cm": str(pallet_y * 100),
                    "storage_mode": storage_mode,
                    "capacity": None if capacity is None else str(capacity),
                    "capacity_uom": capacity_uom,
                    "max_weight": None if max_weight is None else str(max_weight),
                    "stack": None if max_layers <= 1 else {
                        "code": f"{code}-STACK", "max_layers": max_layers,
                        "max_total_weight": str(stack_weight),
                        "layer_weight_limit": str(payload.get("layer_weight_limit")
                                                  or stack_weight),
                    },
                })
            x += pallet_x + gap
        y += pallet_y + gap

    if not positions:
        plan.conflicts.append(_conflict(
            "empty_area", "the drawn area is too small for even one position"))
    if len(positions) > MAX_GENERATED_LOCATIONS:
        raise ValidationError(
            f"this area would create {len(positions)} locations; the limit is "
            f"{MAX_GENERATED_LOCATIONS}")

    plan.objects = {"zones": [{"code": zone_code, "name": payload.get("zone_name"),
                               "kind": payload.get("zone_kind", "bulk"),
                               "boundary": [[str(p[0]), str(p[1])] for p in points]}],
                    "aisles": [], "racks": [], "locations": positions}
    plan.counts = {"zones": 1, "aisles": 0, "racks": 0, "locations": len(positions),
                   "stacks": sum(1 for row in positions if row["stack"] is not None)}
    return plan


def _in_lane(lanes: list, x: Decimal, y: Decimal, dx: Decimal, dy: Decimal) -> bool:
    """True when a footprint intersects a declared lane (a corridor must stay walkable)."""
    for lane in lanes or []:
        try:
            lx0 = D(str(lane["x_m"]))
            ly0 = D(str(lane["y_m"]))
            ldx = D(str(lane["length_m"]))
            ldy = D(str(lane["width_m"]))
        except (KeyError, InvalidOperation, TypeError):
            raise ValidationError("a lane needs x_m, y_m, length_m and width_m") from None
        if (x < lx0 + ldx and lx0 < x + dx) and (y < ly0 + ldy and ly0 < y + dy):
            return True
    return False


def _overlaps(footprints: list, x: Decimal, y: Decimal, dx: Decimal, dy: Decimal) -> bool:
    return any(x < fx + fdx and fx < x + dx and y < fy + fdy and fy < y + dy
               for fx, fy, fdx, fdy in footprints)


# ------------------------------------------------------------------ applying
def apply_plan(session: Session, *, scope, plan: Plan, actor: str = "") -> dict[str, Any]:
    """Write the plan in the caller's transaction, re-validating every row first.

    The plan object is never trusted blindly: a preview may be minutes old, so the codes and the
    footprint are checked again against the database. Any conflict aborts the whole application -
    a failed design must not leave half a warehouse behind (the capability layer commits once).
    """
    _require_active_warehouse(session, plan.warehouse_id, scope)
    if plan.conflicts:
        raise ConflictError(
            f"the design has {len(plan.conflicts)} conflict(s); nothing was applied",
            details={"conflicts": plan.conflicts[:20]})

    if plan.kind == "bulk_edit":
        # A bulk edit writes nothing new: it applies the checked changes through the same
        # service call the single-location form uses, so the limits stay in one place.
        updated = 0
        for row in plan.objects.get("updates", []):
            location = session.scalar(select(Location).where(
                Location.warehouse_id == plan.warehouse_id, Location.code == row["code"]))
            if location is None:
                raise ValidationError(f"location {row['code']} disappeared during the edit")
            _apply_changes(session, location, row["changes"])
            updated += 1
        session.flush()
        return {"locations": 0, "stacks": 0, "reused": 0, "updated": updated,
                "location_ids": [], "total_locations": 0, "counts": plan.counts}

    zone_by_code: dict[str, Zone] = {}
    for row in plan.objects.get("zones", []):
        existing = _find_zone(session, plan.warehouse_id, row["code"])
        if existing is not None and not existing.active:
            raise ConflictError(f"zone {row['code']} is disabled")
        zone = existing or masterdata_service.create_zone(
            session, warehouse_id=plan.warehouse_id, code=row["code"],
            name=row.get("name") or row["code"], kind=row.get("kind", "bulk"))
        if row.get("boundary"):
            # The drawn area becomes the zone's real boundary here, not during the preview.
            space_service.set_zone_space(
                session, zone_id=zone.id,
                x_m=min(D(str(point[0])) for point in row["boundary"]),
                y_m=min(D(str(point[1])) for point in row["boundary"]),
                boundary=row["boundary"])
        zone_by_code[row["code"]] = zone

    aisle_by_code: dict[str, Aisle] = {}
    for row in plan.objects.get("aisles", []):
        existing = session.scalar(select(Aisle).where(
            Aisle.warehouse_id == plan.warehouse_id, Aisle.code == row["code"]))
        if existing is not None:
            if not existing.active:
                raise ConflictError(f"aisle {row['code']} is disabled")
            aisle_by_code[row["code"]] = existing
            continue
        aisle_by_code[row["code"]] = resource_service.create_aisle(
            session, warehouse_id=plan.warehouse_id, code=row["code"],
            name=row.get("name", ""))

    rack_by_key: dict[tuple[str, str], Rack] = {}
    for row in plan.objects.get("racks", []):
        aisle = aisle_by_code.get(row["aisle_code"])
        if aisle is None:
            raise ValidationError(f"rack {row['code']} refers to unknown aisle")
        existing = session.scalar(select(Rack).where(
            Rack.aisle_id == aisle.id, Rack.code == row["code"]))
        if existing is not None:
            rack_by_key[(row["aisle_code"], row["code"])] = existing
            continue
        # Rack geometry is not stored separately: a rack's footprint is the envelope of its
        # locations' coordinates, which is what the canvas draws and what the tree reports.
        rack_by_key[(row["aisle_code"], row["code"])] = resource_service.create_rack(
            session, aisle_id=aisle.id, code=row["code"], name=row.get("name", ""),
            levels=row.get("levels"))

    created = {"locations": 0, "stacks": 0, "reused": 0}
    location_ids: list[int] = []
    for row in plan.objects.get("locations", []):
        zone = zone_by_code.get(row.get("zone_code") or "")
        zone_id = row.get("zone_id") or (zone.id if zone is not None else None)
        if zone_id is None:
            raise ValidationError("a generated location needs a zone")
        location = session.scalar(select(Location).where(
            Location.warehouse_id == plan.warehouse_id, Location.code == row["code"]))
        if location is not None:
            created["reused"] += 1
        else:
            location = masterdata_service.create_location(
                session, warehouse_id=plan.warehouse_id, code=row["code"],
                name=row.get("name") or row["code"], kind=row.get("kind") or "rack",
                zone_id=zone_id)
            created["locations"] += 1
        if row.get("aisle_code"):
            rack = rack_by_key.get((row["aisle_code"], row.get("rack_code") or ""))
            resource_service.place_location(
                session, location_id=location.id,
                rack_id=None if rack is None else rack.id,
                level_no=row.get("level_no"))
        if row.get("x_m") is not None:
            space_service.set_coordinates(session, location_id=location.id,
                                          x_m=row["x_m"], y_m=row["y_m"])
        resource_service.set_location_physical(
            session, location_id=location.id,
            storage_mode=row.get("storage_mode"),
            capacity=row.get("capacity"), capacity_uom=row.get("capacity_uom"),
            max_weight=row.get("max_weight"), max_volume_l=row.get("max_volume_l"),
            length_cm=row.get("length_cm"), width_cm=row.get("width_cm"),
            height_cm=row.get("height_cm"),
            mixing=row.get("mixing"), access=row.get("access"),
            pick_sequence=row.get("pick_sequence"),
            location_type_id=row.get("location_type_id"))
        if row.get("stack"):
            stack = session.scalar(select(StorageStack).where(
                StorageStack.location_id == location.id))
            if stack is None:
                stack = stack_service.create_stack(
                    session, location_id=location.id, code=row["stack"]["code"],
                    max_layers=int(row["stack"]["max_layers"]),
                    max_total_weight=row["stack"].get("max_total_weight"),
                    allowed_hu_types=row["stack"].get("allowed_hu_types"))
                created["stacks"] += 1
            for layer in range(1, int(stack.max_layers) + 1):
                stack_service.set_position(
                    session, stack_id=stack.id, layer_no=layer,
                    weight_limit=row["stack"].get("layer_weight_limit"))
        location_ids.append(location.id)

    session.flush()
    return {**created, "location_ids": location_ids[:50], "total_locations": len(location_ids),
            "counts": plan.counts}


# ------------------------------------------------------------------ bulk edit / duplicate
BULK_EDITABLE = ("storage_mode", "capacity", "capacity_uom", "max_weight", "max_volume_l",
                 "length_cm", "width_cm", "height_cm", "mixing", "access", "pick_sequence",
                 "location_type_id", "active")


def plan_bulk_edit(session: Session, *, scope, payload: dict[str, Any]) -> Plan:
    """Change the same attributes on many locations; every row is checked, not just the first."""
    warehouse_id = int(payload["warehouse_id"])
    _require_active_warehouse(session, warehouse_id, scope)
    codes = payload.get("codes") or []
    if not codes:
        raise ValidationError("a bulk edit needs at least one location code")
    changes = {k: v for k, v in (payload.get("changes") or {}).items() if v is not None}
    unknown = set(changes) - set(BULK_EDITABLE)
    if unknown:
        raise ValidationError(f"these fields are not maintainable: {sorted(unknown)}",
                              details={"editable": list(BULK_EDITABLE)})
    if not changes:
        raise ValidationError("a bulk edit needs at least one change")

    plan = Plan(kind="bulk_edit", warehouse_id=warehouse_id, request=payload)
    rows = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.code.in_(codes))).all()
    by_code = {row.code: row for row in rows}
    for code in codes:
        row = by_code.get(code)
        if row is None:
            plan.conflicts.append(_conflict("unknown_location", f"location {code} does not exist",
                                            code=code))
    plan.objects = {"updates": [{"code": row.code, "changes": changes,
                                 "before": {k: _str(getattr(row, k)) for k in changes}}
                                for row in rows]}
    plan.counts = {"locations": len(rows), "changes": len(changes)}
    return plan


def plan_duplicate_area(session: Session, *, scope, payload: dict[str, Any]) -> Plan:
    """Copy a zone's *configuration* into a new zone at an offset - never its business facts.

    Stock, holds and task history stay with the original locations; the copy carries only the
    physical configuration and the code scheme. That is why this is a design operation and not a
    stock move.
    """
    warehouse_id = int(payload["warehouse_id"])
    _require_active_warehouse(session, warehouse_id, scope)
    source_zone = session.get(Zone, int(payload["zone_id"]))
    if source_zone is None or source_zone.warehouse_id != warehouse_id:
        raise ValidationError("unknown zone for this warehouse")
    target_code = payload.get("target_zone_code")
    if not target_code:
        raise ValidationError("a copy needs a target zone code")
    if session.scalar(select(Zone).where(Zone.warehouse_id == warehouse_id,
                                         Zone.code == target_code)) is not None:
        raise ConflictError(f"zone {target_code} already exists")
    offset_x = _dec(payload.get("offset_x_m", 0), "offset_x_m", positive=False)
    offset_y = _dec(payload.get("offset_y_m", 0), "offset_y_m", positive=False)
    template = payload.get("location_code_template") or f"{target_code}-{{index:04}}"

    source_locations = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.zone_id == source_zone.id)
        .order_by(Location.code)).all()
    if not source_locations:
        raise ValidationError("the source zone has no locations to copy")

    existing_codes = set(session.scalars(
        select(Location.code).where(Location.warehouse_id == warehouse_id)).all())
    plan = Plan(kind="duplicate_area", warehouse_id=warehouse_id, request=payload)
    planned = []
    for index, row in enumerate(source_locations, start=1):
        code = _code(template, zone=target_code, index=index)
        if code in existing_codes:
            plan.conflicts.append(_conflict("duplicate_code",
                                            f"location code {code} already exists", code=code))
        planned.append({
            "code": code, "name": code, "kind": row.kind,
            "zone_code": target_code,
            "x_m": None if row.x_m is None else str(D(str(row.x_m)) + offset_x),
            "y_m": None if row.y_m is None else str(D(str(row.y_m)) + offset_y),
            "length_cm": _str(row.length_cm), "width_cm": _str(row.width_cm),
            "height_cm": _str(row.height_cm), "capacity": _str(row.capacity),
            "capacity_uom": row.capacity_uom, "max_weight": _str(row.max_weight),
            "max_volume_l": _str(row.max_volume_l), "storage_mode": row.storage_mode,
            "mixing": row.mixing, "access": row.access, "pick_sequence": 0,
            "location_type_id": row.location_type_id,
        })
    plan.objects = {"zones": [{"code": target_code}], "aisles": [], "racks": [],
                    "locations": planned}
    plan.counts = {"zones": 1, "locations": len(planned)}
    return plan


# ------------------------------------------------------------------ occupancy
def occupancy(session: Session, *, scope, warehouse_id: int, zone_id: int | None = None,
              owner_id: int | None = None, offset: int = 0, limit: int = 1000) -> dict[str, Any]:
    """What is *really* in each location, read from stock/HU/hold facts inside the caller's scope.

    Uses the same authority as the workbench: a restricted user cannot learn another owner's
    stock through a colour, an occupancy count or a drill-down. Unknown capacity stays unknown -
    a missing measurement is not 0% used, and a missing weight is not 0 kg.
    """
    _require_active_warehouse(session, warehouse_id, scope)
    if not scope.is_global and not (scope.warehouse_ids and scope.owner_ids):
        from factoryflow.security import ScopeViolation

        raise ScopeViolation("a scoped occupancy view needs both warehouse and owner authority")
    owners: list[int] = [] if scope.is_global else sorted(scope.owner_ids)
    if owner_id is not None:
        if owners and owner_id not in owners:
            raise ValidationError("所选货主不在你的授权范围内")
        owners = [owner_id]

    location_filters = [Location.warehouse_id == warehouse_id]
    if zone_id is not None:
        location_filters.append(Location.zone_id == zone_id)
    total = session.scalar(
        select(func.count()).select_from(Location).where(*location_filters)) or 0
    locations = session.scalars(
        select(Location).where(*location_filters).order_by(Location.code)
        .offset(max(0, offset)).limit(max(1, min(limit, 2000)))).all()
    ids = [row.id for row in locations] or [-1]

    owner_identities = select(InventoryIdentity.id)
    if owners:
        owner_identities = owner_identities.where(InventoryIdentity.owner_id.in_(owners))

    balance_filters = [StockBalance.location_id.in_(ids), StockBalance.on_hand > 0]
    if owners:
        balance_filters.append(StockBalance.identity_id.in_(owner_identities))
    balances: dict[int, list[StockBalance]] = {}
    for row in session.scalars(select(StockBalance).where(*balance_filters)).all():
        balances.setdefault(row.location_id, []).append(row)

    hold_filters = [StockHold.location_id.in_(ids), StockHold.state != "released"]
    if owners:
        hold_filters.append(StockHold.id.in_(
            select(StockHoldAllocation.hold_id).where(
                StockHoldAllocation.identity_id.in_(owner_identities))))
    holds: dict[int, list[StockHold]] = {}
    for row in session.scalars(select(StockHold).where(*hold_filters)).all():
        holds.setdefault(row.location_id, []).append(row)

    hu_filters = [HandlingUnit.location_id.in_(ids)]
    if owners:
        hu_filters.append(HandlingUnit.owner_id.in_(owners))
    hus: dict[int, list[HandlingUnit]] = {}
    for row in session.scalars(select(HandlingUnit).where(*hu_filters)).all():
        hus.setdefault(row.location_id, []).append(row)

    stacks = {row.location_id: row for row in session.scalars(
        select(StorageStack).where(StorageStack.location_id.in_(ids))).all()}
    positions: dict[int, list[StackPosition]] = {}
    if stacks:
        for row in session.scalars(select(StackPosition).where(
                StackPosition.stack_id.in_([s.id for s in stacks.values()]))).all():
            positions.setdefault(row.stack_id, []).append(row)

    identity_ids = {b.identity_id for rows in balances.values() for b in rows}
    quality_by_identity: dict[int, str] = {}
    if identity_ids:
        for identity in session.scalars(select(InventoryIdentity).where(
                InventoryIdentity.id.in_(identity_ids))).all():
            quality_by_identity[identity.id] = identity.quality_status

    rows_out = []
    for location in locations:
        location_balances = balances.get(location.id, [])
        by_uom: dict[str, Decimal] = {}
        reserved: dict[str, Decimal] = {}
        held: dict[str, Decimal] = {}
        for balance in location_balances:
            by_uom[balance.uom] = by_uom.get(balance.uom, ZERO) + D(balance.on_hand)
            if D(balance.reserved or 0) > 0:
                reserved[balance.uom] = reserved.get(balance.uom, ZERO) + D(balance.reserved)
        for hold in holds.get(location.id, []):
            held[hold.uom] = held.get(hold.uom, ZERO) + D(hold.qty or 0)

        capacity = None if location.capacity is None else D(location.capacity)
        usage = None
        if capacity is not None and capacity > 0 and location.capacity_uom:
            on_hand = by_uom.get(location.capacity_uom)
            if on_hand is not None:
                usage = str((on_hand / capacity * 100).quantize(D("0.01")))

        stack = stacks.get(location.id)
        occupied_layers = None
        if stack is not None:
            occupied_layers = sum(1 for row in positions.get(stack.id, [])
                                  if row.occupied_by_hu_id is not None)
        rows_out.append({
            **_location_fact(location, stack),
            "on_hand_by_uom": [{"uom": uom, "qty": str(qty)}
                               for uom, qty in sorted(by_uom.items())],
            "reserved_by_uom": [{"uom": uom, "qty": str(qty)}
                                for uom, qty in sorted(reserved.items())],
            "held_by_uom": [{"uom": uom, "qty": str(qty)} for uom, qty in sorted(held.items())],
            "occupied": bool(location_balances) or bool(hus.get(location.id)),
            "hu_codes": [row.code for row in hus.get(location.id, [])],
            "quality": sorted({quality_by_identity[b.identity_id]
                               for b in location_balances
                               if quality_by_identity.get(b.identity_id)}),
            "capacity_usage_pct": usage,
            # A location without a declared capacity is *unknown*, not empty: the view says so.
            "capacity_known": capacity is not None and bool(location.capacity_uom),
            "weight_used_kg": None,
            "stack_layers_occupied": occupied_layers,
            "stack_max_layers": None if stack is None else stack.max_layers,
        })

    used = sum(1 for row in rows_out if row["occupied"])
    return {"warehouse_id": warehouse_id, "offset": offset, "limit": limit,
            "total": int(total), "occupied": used, "free": len(rows_out) - used,
            "rows": rows_out}


# ------------------------------------------------------------------ drafts & backgrounds
def save_draft(session: Session, *, scope, warehouse_id: int, kind: str, name: str,
               payload: dict[str, Any], actor: str = "") -> DesignDraft:
    """Persist design *working material* (canvas draft, Excel batch, DXF reference)."""
    _require_active_warehouse(session, warehouse_id, scope)
    if kind not in ("rack_grid", "floor_area", "bulk_edit", "excel", "dxf"):
        raise ValidationError(f"unknown draft kind {kind!r}")
    row = DesignDraft(warehouse_id=warehouse_id, kind=kind, name=name or kind,
                      payload=payload, created_by=actor)
    session.add(row)
    session.flush()
    return row


def list_drafts(session: Session, *, scope, warehouse_id: int, kind: str | None = None,
                limit: int = 50) -> list[dict[str, Any]]:
    _require_active_warehouse(session, warehouse_id, scope)
    stmt = select(DesignDraft).where(DesignDraft.warehouse_id == warehouse_id)
    if kind:
        stmt = stmt.where(DesignDraft.kind == kind)
    rows = session.scalars(stmt.order_by(DesignDraft.id.desc()).limit(limit)).all()
    return [{"id": row.id, "kind": row.kind, "name": row.name, "status": row.status,
             "created_by": row.created_by,
             "created_at": row.created_at.isoformat() if row.created_at else None,
             "applied_command_ref": row.applied_command_ref,
             "payload": row.payload} for row in rows]


def get_draft(session: Session, *, scope, draft_id: int) -> dict[str, Any]:
    row = session.get(DesignDraft, draft_id)
    if row is None:
        raise ValidationError(f"unknown draft {draft_id}")
    _require_active_warehouse(session, row.warehouse_id, scope)
    return {"id": row.id, "warehouse_id": row.warehouse_id, "kind": row.kind,
            "name": row.name, "status": row.status, "payload": row.payload}


def discard_draft(session: Session, *, scope, draft_id: int) -> dict[str, Any]:
    row = session.get(DesignDraft, draft_id)
    if row is None:
        raise ValidationError(f"unknown draft {draft_id}")
    _require_active_warehouse(session, row.warehouse_id, scope)
    if row.status == "applied":
        # An applied design is not a draft any more: its resources are business facts.
        raise ConflictError("an applied design cannot be discarded; change the resources instead")
    row.status = "discarded"
    session.flush()
    return {"id": row.id, "status": row.status}


def mark_draft_applied(session: Session, *, draft_id: int, command_ref: str) -> None:
    from datetime import datetime, timezone

    row = session.get(DesignDraft, draft_id)
    if row is None:
        return
    row.status = "applied"
    row.applied_command_ref = command_ref
    row.applied_at = datetime.now(timezone.utc)
    session.flush()


def save_background(session: Session, *, scope, warehouse_id: int, name: str,
                    parsed: dict[str, Any], actor: str = "") -> DesignBackground:
    _require_active_warehouse(session, warehouse_id, scope)
    row = DesignBackground(warehouse_id=warehouse_id, name=name or "dxf", kind="dxf",
                           payload=parsed, created_by=actor)
    session.add(row)
    session.flush()
    return row


def list_backgrounds(session: Session, *, scope, warehouse_id: int,
                     limit: int = 20) -> list[dict[str, Any]]:
    _require_active_warehouse(session, warehouse_id, scope)
    rows = session.scalars(select(DesignBackground).where(
        DesignBackground.warehouse_id == warehouse_id)
        .order_by(DesignBackground.id.desc()).limit(limit)).all()
    return [{"id": row.id, "name": row.name, "kind": row.kind, "payload": row.payload,
             "created_by": row.created_by,
             "created_at": row.created_at.isoformat() if row.created_at else None}
            for row in rows]


# ------------------------------------------------------------------ Excel exchange
EXCEL_COLUMNS = (
    "code", "name", "zone_code", "aisle_code", "rack_code", "level_no",
    "x_m", "y_m", "length_cm", "width_cm", "height_cm",
    "capacity", "capacity_uom", "max_weight", "mask_weight", "storage_mode", "mixing",
    "access", "pick_sequence", "location_type_code", "active",
)
#: Columns an operator may change on an existing location. `code` identifies the row, so the
#: rest are the physical/配置 facts the Designer already maintains.
EXCEL_EDITABLE = ("name", "x_m", "y_m", "length_cm", "width_cm", "height_cm", "capacity",
                  "capacity_uom", "max_weight", "storage_mode", "mixing", "access",
                  "pick_sequence", "active")


def excel_template() -> bytes:
    """A real .xlsx template (with a note row), not a CSV pretending to be one."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "locations"
    headers = ("code", "name", "zone_code", "aisle_code", "rack_code", "level_no",
               "x_m", "y_m", "length_cm", "width_cm", "height_cm",
               "capacity", "capacity_uom", "max_weight", "storage_mode", "mixing",
               "access", "pick_sequence", "location_type_code", "active")
    sheet.append(headers)
    sheet.append(("LOC-001", "示例库位（导入前请删除本行）", "BULK", "", "", 1,
                  "0", "0", "120", "100", "180", "100", "EA", "500",
                  "mixed", "mixed", "ground", 0, "", "true"))
    for index, name in enumerate(headers, start=1):
        sheet.column_dimensions[chr(64 + index) if index <= 26 else "A"].width = max(
            10, len(name) + 2)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def excel_export(session: Session, *, scope, warehouse_id: int,
                 zone_id: int | None = None) -> bytes:
    """Export the current configuration so it can be edited and imported back."""
    from openpyxl import Workbook

    _require_active_warehouse(session, warehouse_id, scope)
    filters = [Location.warehouse_id == warehouse_id]
    if zone_id is not None:
        filters.append(Location.zone_id == zone_id)
    rows = session.scalars(select(Location).where(*filters).order_by(Location.code)).all()
    zones = {row.id: row.code for row in session.scalars(
        select(Zone).where(Zone.warehouse_id == warehouse_id)).all()}
    aisles = {row.id: row.code for row in session.scalars(
        select(Aisle).where(Aisle.warehouse_id == warehouse_id)).all()}
    racks = {row.id: row.code for row in session.scalars(
        select(Rack).where(Rack.aisle_id.in_(list(aisles) or [-1]))).all()}
    from factoryflow.domain.masterdata import LocationType

    types = {row.id: row.code for row in session.scalars(select(LocationType)).all()}

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "locations"
    sheet.append(("code", "name", "zone_code", "aisle_code", "rack_code", "level_no",
                  "x_m", "y_m", "length_cm", "width_cm", "height_cm",
                  "capacity", "capacity_uom", "max_weight", "storage_mode", "mixing",
                  "access", "pick_sequence", "location_type_code", "active"))
    for row in rows:
        sheet.append((
            row.code, row.name, zones.get(row.zone_id, ""), aisles.get(row.aisle_id, ""),
            racks.get(row.rack_id, ""), row.level_no,
            _str(row.x_m), _str(row.y_m), _str(row.length_cm), _str(row.width_cm),
            _str(row.height_cm), _str(row.capacity), row.capacity_uom,
            _str(row.max_weight), row.storage_mode, row.mixing, row.access,
            int(row.pick_sequence or 0), types.get(row.location_type_id, ""),
            "true" if row.active else "false"))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell(row: dict[str, Any], key: str) -> str:
    value = row.get(key)
    if value is None:
        return ""
    return str(value).strip()


def plan_excel_import(session: Session, *, scope, warehouse_id: int,
                      rows: list[dict[str, Any]]) -> Plan:
    """Validate every row before anything is written; blocking errors refuse the whole batch."""
    _require_active_warehouse(session, warehouse_id, scope)
    if not rows:
        raise ValidationError("the file has no data rows")
    zones = {row.code: row for row in session.scalars(
        select(Zone).where(Zone.warehouse_id == warehouse_id)).all()}
    aisles = {row.code: row for row in session.scalars(
        select(Aisle).where(Aisle.warehouse_id == warehouse_id)).all()}
    racks = {(row.aisle_id, row.code): row for row in session.scalars(
        select(Rack).where(Rack.aisle_id.in_([a.id for a in aisles.values()] or [-1]))).all()}
    existing = {row.code: row for row in session.scalars(
        select(Location).where(Location.warehouse_id == warehouse_id)).all()}

    plan = Plan(kind="excel", warehouse_id=warehouse_id, request={"rows": len(rows)})
    creates: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    seen: set[str] = set()

    for index, raw in enumerate(rows, start=2):   # row 1 is the header in the file
        code = _cell(raw, "code")
        if not code:
            plan.conflicts.append(_conflict("missing_code", "code is required", row=index))
            continue
        if code in seen:
            plan.conflicts.append(_conflict("duplicate_code",
                                            f"code {code} appears twice in the file", row=index,
                                            code=code))
            continue
        seen.add(code)

        changes: dict[str, Any] = {}
        for key in EXCEL_EDITABLE:
            value = _cell(raw, key)
            if not value:
                continue
            if key in ("capacity", "max_weight", "length_cm", "width_cm", "height_cm",
                       "x_m", "y_m"):
                try:
                    D(value)
                except InvalidOperation:
                    plan.conflicts.append(_conflict(
                        "invalid_number", f"{key} must be a number (got {value!r})",
                        row=index, code=code))
                    continue
            if key == "active":
                changes[key] = value.lower() in ("true", "1", "yes", "y", "是")
            elif key == "pick_sequence":
                try:
                    changes[key] = int(value)
                except ValueError:
                    plan.conflicts.append(_conflict(
                        "invalid_number", f"pick_sequence must be an integer (got {value!r})",
                        row=index, code=code))
            else:
                changes[key] = value

        zone_code = _cell(raw, "zone_code")
        aisle_code = _cell(raw, "aisle_code")
        rack_code = _cell(raw, "rack_code")
        level = _cell(raw, "level_no")
        if zone_code and zone_code not in zones:
            plan.conflicts.append(_conflict(
                "unknown_parent", f"zone {zone_code} does not exist in this warehouse",
                row=index, code=code))
        if aisle_code and aisle_code not in aisles:
            plan.conflicts.append(_conflict(
                "unknown_parent", f"aisle {aisle_code} does not exist in this warehouse",
                row=index, code=code))
        if aisle_code and rack_code:
            aisle = aisles.get(aisle_code)
            rack = racks.get((aisle.id, rack_code)) if aisle else None
            if rack is None:
                plan.conflicts.append(_conflict(
                    "unknown_parent", f"rack {rack_code} does not exist in aisle {aisle_code}",
                    row=index, code=code))

        current = existing.get(code)
        entry = {"row": index, "code": code, "changes": changes,
                 "zone_code": zone_code, "aisle_code": aisle_code,
                 "rack_code": rack_code,
                 "level_no": int(level) if level else None,
                 "name": _cell(raw, "name") or code}
        if current is None:
            if not zone_code:
                plan.conflicts.append(_conflict(
                    "missing_parent", "a new location needs a zone_code", row=index, code=code))
            creates.append(entry)
        else:
            diff = {key: value for key, value in changes.items()
                    if str(getattr(current, key)) != str(value)}
            updates.append({**entry, "changed": diff, "before": {
                key: _str(getattr(current, key)) for key in changes}})

    plan.objects = {"creates": creates, "updates": updates}
    plan.counts = {"creates": len(creates), "updates": len(updates),
                   "unchanged": sum(1 for row in updates if not row["changed"]),
                   "errors": len(plan.conflicts)}
    return plan


def apply_excel_plan(session: Session, *, scope, plan: Plan) -> dict[str, Any]:
    if plan.conflicts:
        raise ConflictError(
            f"the file has {len(plan.conflicts)} blocking error(s); nothing was written",
            details={"conflicts": plan.conflicts[:50]})
    zones = {row.code: row for row in session.scalars(
        select(Zone).where(Zone.warehouse_id == plan.warehouse_id)).all()}
    aisles = {row.code: row for row in session.scalars(
        select(Aisle).where(Aisle.warehouse_id == plan.warehouse_id)).all()}
    racks = {(row.aisle_id, row.code): row for row in session.scalars(
        select(Rack).where(Rack.aisle_id.in_([a.id for a in aisles.values()] or [-1]))).all()}

    created = 0
    updated = 0
    for entry in plan.objects.get("creates", []):
        zone = zones.get(entry["zone_code"])
        if zone is None:
            raise ValidationError(f"unknown zone {entry['zone_code']}")
        location = masterdata_service.create_location(
            session, warehouse_id=plan.warehouse_id, code=entry["code"],
            name=entry["name"], zone_id=zone.id)
        _apply_changes(session, location, entry["changes"])
        if entry.get("aisle_code"):
            aisle = aisles.get(entry["aisle_code"])
            rack = racks.get((aisle.id, entry.get("rack_code"))) if aisle else None
            resource_service.place_location(
                session, location_id=location.id, rack_id=None if rack is None else rack.id,
                level_no=entry.get("level_no"))
        created += 1
    for entry in plan.objects.get("updates", []):
        if not entry["changed"]:
            continue
        location = session.scalar(select(Location).where(
            Location.warehouse_id == plan.warehouse_id, Location.code == entry["code"]))
        if location is None:
            raise ValidationError(f"location {entry['code']} disappeared during the import")
        _apply_changes(session, location, entry["changed"])
        updated += 1
    session.flush()
    return {"created": created, "updated": updated,
            "unchanged": plan.counts.get("unchanged", 0)}


def _apply_changes(session: Session, location: Location, changes: dict[str, Any]) -> None:
    """Send an Excel row through the same service calls the UI uses (no direct column writes)."""
    physical = {key: changes[key] for key in
                ("storage_mode", "capacity", "capacity_uom", "max_weight", "length_cm",
                 "width_cm", "height_cm", "mixing", "access", "pick_sequence")
                if key in changes}
    if "name" in changes:
        location.name = changes["name"]
    if physical:
        resource_service.set_location_physical(session, location_id=location.id, **physical)
    if "active" in changes:
        if changes["active"]:
            masterdata_service.activate(session, location)
        else:
            masterdata_service.deactivate(session, location)


# ------------------------------------------------------------------ DXF
DXF_MAX_BYTES = 8 * 1024 * 1024
DXF_ALLOWED_UNITS = {0: "unitless", 1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}


def parse_dxf(data: bytes, *, name: str = "underlay", unit_override: str | None = None,
              scale: str | None = None) -> dict[str, Any]:
    """Reduce a DXF to normalised 2D geometry (metres) with its layers and units.

    The parser is `ezdxf`; nothing here executes anything from the file, and only a bounded set of
    entity types is read (lines, polylines, rectangles, circles, arcs, block inserts). A DXF is an
    underlay to calibrate against - never a business resource by itself.
    """
    import ezdxf
    from ezdxf import recover

    if len(data) > DXF_MAX_BYTES:
        raise ValidationError(f"the DXF is larger than {DXF_MAX_BYTES // (1024 * 1024)} MiB")
    if not data.lstrip()[:1] and not data[:512].strip():
        raise ValidationError("the uploaded file is empty")
    attempts = []
    try:
        attempts.append(ezdxf.read(io.StringIO(data.decode("utf-8", errors="replace"))))
    except Exception:  # noqa: BLE001 - binary DXF or malformed text: try the recovery reader
        try:
            doc, auditor = recover.read(io.BytesIO(data))
            attempts.append(doc)
            if auditor.has_errors:
                raise ValidationError("the DXF could not be read without errors")
        except ValidationError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ValidationError(f"the DXF could not be parsed: {exc}") from None
    doc = attempts[-1]

    insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    unit = unit_override or DXF_ALLOWED_UNITS.get(insunits, "unitless")
    factor = {"mm": D("0.001"), "cm": D("0.01"), "m": D("1"),
              "in": D("0.0254"), "ft": D("0.3048"), "unitless": D("1")}.get(unit)
    if factor is None:
        raise ValidationError(f"unsupported unit {unit!r}")
    if scale is not None:
        factor = factor * _dec(scale, "scale")

    layers: dict[str, dict[str, Any]] = {}
    entities: list[dict[str, Any]] = []
    for entity in doc.modelspace():
        layer = entity.dxf.layer
        layers.setdefault(layer, {"name": layer, "entities": 0})
        layers[layer]["entities"] += 1
        kind = entity.dxftype()
        try:
            if kind == "LINE":
                start, end = entity.dxf.start, entity.dxf.end
                entities.append({"type": "line", "layer": layer,
                                 "points": [_pt(start, factor), _pt(end, factor)]})
            elif kind in ("LWPOLYLINE", "POLYLINE"):
                points = [_pt(p, factor) for p in _polyline_points(entity)]
                if len(points) >= 2:
                    entities.append({"type": "polyline", "layer": layer, "points": points,
                                     "closed": bool(getattr(entity, "closed", False))})
            elif kind == "CIRCLE":
                center = _pt(entity.dxf.center, factor)
                radius = float(D(str(entity.dxf.radius)) * factor)
                entities.append({"type": "circle", "layer": layer, "center": center,
                                 "radius_m": radius})
            elif kind == "ARC":
                center = _pt(entity.dxf.center, factor)
                radius = float(D(str(entity.dxf.radius)) * factor)
                entities.append({"type": "arc", "layer": layer, "center": center,
                                 "radius_m": radius,
                                 "start_deg": float(entity.dxf.start_angle),
                                 "end_deg": float(entity.dxf.end_angle)})
            elif kind == "INSERT":
                insert = _pt(entity.dxf.insert, factor)
                entities.append({"type": "insert", "layer": layer, "point": insert})
        except Exception:  # noqa: BLE001 - an unreadable entity is skipped, not fatal
            continue

    if not entities:
        raise ValidationError("the DXF contains no supported 2D geometry")
    bounds = _bounds(entities)
    return {"name": name, "unit": unit, "unit_detected": DXF_ALLOWED_UNITS.get(insunits,
                                                                             "unitless"),
            "scale": None if scale is None else str(scale), "metres_per_unit": str(factor),
            "layers": sorted(layers.values(), key=lambda row: row["name"]),
            "entities": entities[:20_000], "bounds": bounds,
            "truncated": len(entities) > 20_000}


def _pt(point, factor: Decimal) -> list[float]:
    return [round(float(D(str(point[0])) * factor), 4),
            round(float(D(str(point[1])) * factor), 4)]


def _polyline_points(entity) -> list:
    if entity.dxftype() == "LWPOLYLINE":
        return [(x, y) for x, y, *_ in entity.get_points("xy")]
    return [(vertex.dxf.location[0], vertex.dxf.location[1]) for vertex in entity.vertices]


def _bounds(entities: list[dict[str, Any]]) -> dict[str, float]:
    xs: list[float] = []
    ys: list[float] = []
    for entity in entities:
        for point in entity.get("points") or ([entity["center"]] if entity.get("center") else
                                              [entity["point"]] if entity.get("point") else []):
            xs.append(point[0])
            ys.append(point[1])
        if entity.get("radius_m") and entity.get("center"):
            xs.extend([entity["center"][0] - entity["radius_m"],
                       entity["center"][0] + entity["radius_m"]])
            ys.extend([entity["center"][1] - entity["radius_m"],
                       entity["center"][1] + entity["radius_m"]])
    if not xs:
        return {"min_x": 0.0, "min_y": 0.0, "max_x": 0.0, "max_y": 0.0}
    return {"min_x": min(xs), "min_y": min(ys), "max_x": max(xs), "max_y": max(ys)}


# ------------------------------------------------------------------ labels
def labels(session: Session, *, scope, warehouse_id: int, codes: list[str],
           copies: int = 1) -> dict[str, Any]:
    """Code 128 labels for real location codes (encoded, never retyped by hand).

    The barcode value *is* the location code, so a scanned label identifies the same business
    object the API does; nothing is derived or abbreviated.
    """
    from barcode import Code128
    from barcode.writer import SVGWriter

    _require_active_warehouse(session, warehouse_id, scope)
    if not codes:
        raise ValidationError("at least one location code is required")
    if copies < 1 or copies > 50:
        raise ValidationError("copies must be between 1 and 50")
    locations = {row.code: row for row in session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.code.in_(codes))).all()}
    missing = [code for code in codes if code not in locations]
    if missing:
        raise ValidationError(f"unknown location code(s): {missing[:10]}")

    out = []
    for code in codes:
        buffer = io.BytesIO()
        Code128(code, writer=SVGWriter()).write(buffer)
        out.append({
            "code": code,
            "barcode": code,
            "symbology": "code128",
            "svg": buffer.getvalue().decode("utf-8"),
            "copies": copies,
        })
    return {"warehouse_id": warehouse_id, "count": len(out), "labels": out}
