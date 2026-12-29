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
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from sqlalchemy import func, or_, select, true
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
from factoryflow.domain.task import TaskLine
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


def assert_warehouse_scope(scope, warehouse_id: int) -> None:
    """Authorise the *warehouse* alone (used by reads that touch no business table)."""
    if not scope.is_global and int(warehouse_id) not in scope.warehouse_ids:
        from factoryflow.security import ScopeViolation

        raise ScopeViolation("warehouse is not available")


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
              level_no: int | None = None, search: str | None = None,
              offset: int = 0, limit: int = 500) -> dict[str, Any]:
    """The real structure of one warehouse: counts for the tree, a page of locations for canvas.

    Reading is scope-filtered in SQL. Counts come from the same predicate as the page, so the
    tree cannot claim a resource the caller may not open.

    Three numbers are reported separately and must never be conflated:
    `counts.locations` (the whole warehouse), `filtered` (what the current zone/level/search
    selects) and `loaded` (this page). A search runs in the database, so it reaches the last
    location of a 2400-location warehouse instead of searching the rows the canvas happens to
    hold.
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
    if search:
        needle = f"%{search.strip().lower()}%"
        location_filters.append(or_(func.lower(Location.code).like(needle),
                                    func.lower(Location.name).like(needle)))

    warehouse_total = session.scalar(
        select(func.count()).select_from(Location).where(
            Location.warehouse_id == warehouse_id)) or 0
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
                   "locations": int(total), "warehouse_locations": int(warehouse_total)},
        # Whole warehouse / current filter / this page - three different facts.
        "warehouse_locations": int(warehouse_total),
        "filtered": int(total),
        "loaded": len(rows),
        "has_more": (offset + len(rows)) < int(total),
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

    def digest(self) -> str:
        """Fingerprint of the confirmed plan: what the operator actually approved.

        Apply re-plans from the *request*, then refuses unless the fresh plan's digest equals the
        one the preview reported. So a changed parameter, a changed warehouse or a resource that
        appeared in between invalidates the old preview instead of silently applying something
        else.
        """
        # Control fields are not part of what was approved: the digest is sent back with the
        # apply request, so including it would make every apply mismatch itself.
        request = {key: value for key, value in self.request.items()
                   if key not in ("plan_digest", "command_ref", "draft_id")}
        payload = json.dumps(
            {"kind": self.kind, "warehouse_id": self.warehouse_id,
             "request": request,
             "counts": self.counts,
             "objects": {key: value for key, value in self.objects.items()}},
            sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    def as_dict(self) -> dict[str, Any]:
        # The echoed request never contains the source rows of an Excel batch: the preview
        # response stays bounded, and the rows only exist so the apply can re-validate them.
        request = {key: value for key, value in self.request.items()
                   if key not in ("rows_data", "row_numbers")}
        return {"kind": self.kind, "warehouse_id": self.warehouse_id,
                "objects": self.objects, "conflicts": self.conflicts,
                "counts": self.counts, "applicable": not self.conflicts,
                "request": request, "plan_digest": self.digest()}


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

    # Slot geometry must fit inside its own rack: a slot longer than the rack (or deeper than it)
    # would describe a location that physically cannot exist.
    if slot_length * slots_n > rack_length + D("0.0001"):
        raise ValidationError(
            f"{slots_n} slots of {slot_length} m do not fit in a {rack_length} m rack")
    if slot_length <= 0:
        raise ValidationError("a slot needs a positive length")
    if rack_spacing < 0:
        raise ValidationError("rack spacing cannot be negative")
    # Footprint orientation follows `direction`: along x the rack is rack_length wide and
    # rack_depth deep; along y it is rack_depth wide and rack_length deep.
    rack_width, rack_height = ((rack_length, rack_depth) if direction == "x"
                               else (rack_depth, rack_length))
    slot_width, slot_height = ((slot_length, rack_depth) if direction == "x"
                               else (rack_depth, slot_length))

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
    existing = existing_footprints(session, warehouse_id)
    boundary = payload.get("boundary")
    region = _region(boundary) if boundary else None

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
            rack_footprint = _footprint(rack_x, rack_y, rack_width, rack_height)
            if region is not None and not region.covers(rack_footprint):
                plan.conflicts.append(_conflict(
                    "outside_boundary",
                    f"rack {rack_code} extends outside the declared area", code=rack_code))
            plans_racks.append({
                "code": rack_code, "aisle_code": aisle_code, "levels": levels_n,
                "x_m": str(rack_x), "y_m": str(rack_y),
                "length_m": str(rack_width), "depth_m": str(rack_height),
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
                    # Every slot's own footprint is checked against the warehouse's existing
                    # locations *on its level*: two levels of one rack may share a footprint,
                    # two different racks may not.
                    slot_footprint = _footprint(x, y, slot_width, slot_height)
                    clashes = _conflicts_with(slot_footprint, level, existing)
                    if clashes:
                        plan.conflicts.append(_conflict(
                            "space_conflict",
                            f"location {code} overlaps existing location id(s) {clashes[:5]}",
                            code=code))
                    plans_locations.append({
                        # A rack slot is a `shelf` location: that is the kind the existing
                        # putaway rules accept, so a generated location can take stock at once.
                        "code": code, "name": code, "kind": location_kind,
                        "zone_code": zone_code,
                        "zone_id": None if zone is None else zone.id,
                        "aisle_code": aisle_code, "rack_code": rack_code,
                        "level_no": level,
                        "x_m": str(x), "y_m": str(y),
                        "length_cm": str(slot_width * 100),
                        "width_cm": str(slot_height * 100),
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
    """Ground (bulk) positions inside a drawn region, with lanes and stacking.

    The region is a **polygon**, not a bounding box: a position is only legal when its whole
    footprint lies inside the drawn area, so an L-shaped block leaves the notch empty. Lanes and
    excluded areas never receive a position, and clashes are checked against every existing
    location in the warehouse (any zone) on the same floor level. Vertical stacking is configured
    as `StorageStack` + `StackPosition`, because two pallets on top of each other are a real
    physical fact the business must know about.
    """
    warehouse_id = int(payload["warehouse_id"])
    _require_active_warehouse(session, warehouse_id, scope)

    region = _region(payload.get("boundary"))
    min_x, min_y, max_x, max_y = (D(str(value)) for value in region.bounds)

    pallet_x = _dec(payload.get("pallet_length_m", 1.2), "pallet_length_m")
    pallet_y = _dec(payload.get("pallet_width_m", 1.0), "pallet_width_m")
    gap = _dec(payload.get("gap_m", 0.1), "gap_m", positive=False)
    step_x = pallet_x + gap
    step_y = pallet_y + gap
    if step_x <= 0 or step_y <= 0:
        # A zero or negative step would loop forever; the pallet size is what makes it positive.
        raise ValidationError("the pallet footprint and gap must leave a positive step")
    lanes = payload.get("lanes") or []
    lane_area = _lane_union(lanes)
    excluded = payload.get("exclusions") or []
    excluded_area = _lane_union(excluded)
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

    existing = existing_footprints(session, warehouse_id)
    existing_codes = set(session.scalars(
        select(Location.code).where(Location.warehouse_id == warehouse_id)).all())

    plan = Plan(kind="floor_area", warehouse_id=warehouse_id,
                request={**payload, "zone_code": zone_code,
                         "boundary": [[str(p[0]), str(p[1])] for p in
                                      payload.get("boundary")]})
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
            footprint = _footprint(x, y, pallet_x, pallet_y)
            inside = region.contains(footprint) or region.covers(footprint)
            in_lane = lane_area is not None and lane_area.intersects(footprint)
            in_excluded = (excluded_area is not None and excluded_area.intersects(footprint))
            if inside and not in_lane and not in_excluded:
                code = _code(template, zone=zone_code, row=row_index, col=column_index)
                if code in existing_codes or code in seen:
                    plan.conflicts.append(_conflict(
                        "duplicate_code", f"location code {code} already exists", code=code))
                seen.add(code)
                clashes = _conflicts_with(footprint, None, existing)
                if clashes:
                    plan.conflicts.append(_conflict(
                        "space_conflict",
                        f"position {code} overlaps existing location id(s) "
                        f"{clashes[:5]}", code=code))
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
                if len(positions) > MAX_GENERATED_LOCATIONS:
                    # Enforced while planning: an oversized area is refused before it can build
                    # a list of a million rows.
                    raise ValidationError(
                        f"this area would create more than {MAX_GENERATED_LOCATIONS} "
                        f"locations; draw a smaller region or declare lanes")
            x += step_x
        y += step_y

    if not positions:
        plan.conflicts.append(_conflict(
            "empty_area", "the drawn area is too small for even one position, "
                          "or every position falls inside a lane"))

    plan.objects = {"zones": [{"code": zone_code, "name": payload.get("zone_name"),
                               "kind": payload.get("zone_kind", "bulk"),
                               "boundary": [[str(p[0]), str(p[1])] for p in
                                            payload.get("boundary")]}],
                    "aisles": [], "racks": [], "locations": positions}
    plan.counts = {"zones": 1, "aisles": 0, "racks": 0, "locations": len(positions),
                   "stacks": sum(1 for row in positions if row["stack"] is not None)}
    return plan


# ------------------------------------------------------------------ geometry
# Spatial checks use `shapely` (mature computational geometry) instead of hand-written
# point-in-polygon arithmetic. Three predicates matter, and all of them are "complete
# footprint", not "centre point":
#
#   * a position is legal when its whole rectangle is inside the real region (a polygon may be
#     L-shaped, and the bounding box of an L is not the L);
#   * two footprints conflict when their areas overlap - on the *same* floor level. Different
#     vertical levels of the same rack legitimately share one footprint;
#   * lanes and explicitly excluded areas never receive a storage position.
#
# Nothing here decides stock: geometry only decides whether a location may exist.

from shapely.geometry import Polygon, box as _shapely_box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402


def _footprint(x: Decimal, y: Decimal, dx: Decimal, dy: Decimal) -> Polygon:
    return _shapely_box(float(x), float(y), float(x + dx), float(y + dy))


def _region(boundary: list) -> Polygon:
    if not isinstance(boundary, list) or len(boundary) < 3:
        raise ValidationError("a boundary needs at least three points")
    try:
        polygon = Polygon([(float(D(str(point[0]))), float(D(str(point[1]))))
                           for point in boundary])
    except (InvalidOperation, TypeError, ValueError, IndexError):
        raise ValidationError("boundary points must be [x, y] numbers") from None
    if not polygon.is_valid or polygon.area <= 0:
        raise ValidationError("the boundary is not a valid polygon (self-intersecting?)")
    return polygon


def _lane_union(lanes: list) -> Polygon | None:
    shapes = []
    for lane in lanes or []:
        try:
            shapes.append(_shapely_box(
                float(D(str(lane["x_m"]))), float(D(str(lane["y_m"]))),
                float(D(str(lane["x_m"])) + D(str(lane["length_m"]))),
                float(D(str(lane["y_m"])) + D(str(lane["width_m"])))))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            raise ValidationError(
                "a lane needs x_m, y_m, length_m and width_m") from None
    return unary_union(shapes) if shapes else None


def existing_footprints(session: Session, warehouse_id: int, *,
                        exclude_location_ids: Iterable[int] = ()
                        ) -> list[tuple[int, int | None, Polygon]]:
    """Every existing location footprint in the warehouse, with its level.

    Cross-zone by design: a floor block must not be drawn on top of a rack in another zone.
    The level travels with the footprint so two levels of one rack are not treated as a clash.
    """
    stmt = select(Location).where(
        Location.warehouse_id == warehouse_id,
        Location.x_m.is_not(None), Location.y_m.is_not(None))
    excluded = {int(value) for value in exclude_location_ids}
    out = []
    for row in session.scalars(stmt).all():
        if row.id in excluded:
            continue
        width = D(str(row.length_cm)) / 100 if row.length_cm else D("0")
        depth = D(str(row.width_cm)) / 100 if row.width_cm else D("0")
        if width <= 0 or depth <= 0:
            # A footprint that was never declared cannot be proven to clash; it is skipped
            # rather than assumed to occupy the whole floor.
            continue
        out.append((row.id, row.level_no, _footprint(D(str(row.x_m)), D(str(row.y_m)),
                                                    width, depth)))
    return out


def _conflicts_with(footprint: Polygon, level: int | None, existing, *, tol: float = 1e-6
                    ) -> list[int]:
    hits = []
    for location_id, other_level, other in existing:
        if level is not None and other_level is not None and level != other_level:
            continue
        if footprint.intersection(other).area > tol:
            hits.append(location_id)
    return hits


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
def apply_plan(session: Session, *, scope, plan: Plan, actor: str = "",
               expected_digest: str | None = None,
               allow_unconfirmed: bool = False) -> dict[str, Any]:
    """Write the plan in the caller's transaction, re-validating every row first.

    A trusted write is **bound to a preview**. In order:

    1. **The confirmation is required.** `expected_digest` is the digest the preview returned; a
       caller that cannot present one is refused (`allow_unconfirmed` exists only for internal
       fixtures and never for the HTTP entry point).
    2. **The warehouse is locked** (advisory, exclusive) and the ORM state is refreshed, so the
       facts re-read below cannot change under the transaction.
    3. **Authority is re-checked inside the lock** - a warehouse disabled or a scope revoked
       between preview and apply is refused here.
    4. **The plan is recomputed from its own request** and compared with the confirmed digest,
       including its conflicts. The **fresh** plan is what gets written; the caller's copy is
       never trusted.
    5. Resources created after the preview are refused instead of being silently reused.

    Any failure aborts the whole application, so a rejected design leaves nothing behind.
    """
    from factoryflow.services.locks import acquire_scope_lock

    if expected_digest is None and not allow_unconfirmed:
        raise ValidationError(
            "a design must be applied with the digest of the preview it was confirmed from",
            details={"reason": "confirmation_required"})

    _require_active_warehouse(session, plan.warehouse_id, scope)
    acquire_scope_lock(session, plan.warehouse_id)
    # Drop anything cached before the lock: another transaction may have changed it while we
    # waited, and the checks below must see the facts as they are now.
    session.expire_all()
    _require_active_warehouse(session, plan.warehouse_id, scope)

    if expected_digest is not None:
        fresh = _replan(session, scope=scope, plan=plan)
        if fresh.conflicts:
            raise ConflictError(
                "the design is no longer applicable: resources changed since the preview",
                details={"conflicts": fresh.conflicts[:20]})
        if fresh.digest() != expected_digest:
            raise ConflictError(
                "the confirmed preview does not match the current facts; preview again",
                details={"expected": expected_digest, "actual": fresh.digest()})
        # Write what was just validated under the lock, not the caller's older copy.
        plan = fresh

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
            # A generated code must be new: an existing row means the plan and the database
            # disagree (it appeared after the preview), and overwriting it silently would let a
            # design change resources nobody approved.
            raise ConflictError(
                f"location {row['code']} already exists; it was not part of the confirmed plan",
                details={"code": row["code"]})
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
    """Copy one zone's *configuration* into a new zone - never its business facts.

    What travels: the aisle/rack/level structure (as new rows named after the target zone, so the
    copy is a separate physical block), every physical and business attribute of the locations,
    their relative coordinates (shifted by the offset) and their stack configuration
    (`StorageStack` + per-layer `StackPosition` limits). The zone boundary travels too.

    What does not travel: stock, holds, HU occupancy, reservations and task history. Those belong
    to the original resources; copying them would invent business facts.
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

    # Source structure: aisle/rack codes and the stacks standing on the source locations.
    aisle_codes: dict[int, str] = {}
    rack_codes: dict[int, tuple[int, str]] = {}
    for row in source_locations:
        if row.aisle_id and row.aisle_id not in aisle_codes:
            aisle = session.get(Aisle, row.aisle_id)
            if aisle is not None:
                aisle_codes[row.aisle_id] = aisle.code
        if row.rack_id and row.rack_id not in rack_codes:
            rack = session.get(Rack, row.rack_id)
            if rack is not None:
                rack_codes[row.rack_id] = (rack.aisle_id, rack.code)
    source_stacks = {row.location_id: row for row in session.scalars(select(StorageStack).where(
        StorageStack.location_id.in_([row.id for row in source_locations]))).all()}
    stack_positions: dict[int, list[StackPosition]] = {}
    for stack_id in [stack.id for stack in source_stacks.values()]:
        stack_positions[stack_id] = session.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack_id).order_by(StackPosition.layer_no)).all()

    # Core codes are limited to 32 characters, so the copy numbers its structure instead of
    # concatenating the (possibly long) source names. The mapping stays stable per source row.
    prefix = target_code[:10]
    copied_aisles: dict[str, str] = {}
    for index, (aisle_id, code) in enumerate(sorted(aisle_codes.items()), start=1):
        copied_aisles[code] = f"{prefix}-A{index:02d}"
    copied_racks: dict[tuple[str, str], str] = {}
    for index, (rack_id, (aisle_id, code)) in enumerate(sorted(rack_codes.items()), start=1):
        source_aisle = aisle_codes.get(aisle_id, "A")
        copied_racks[(source_aisle, code)] = f"{prefix}-R{index:03d}"
    for code in list(copied_aisles.values()) + list(copied_racks.values()):
        if len(code) > 32:
            raise ValidationError(
                f"copied structure code {code!r} would exceed the 32-character limit")

    existing_codes = set(session.scalars(
        select(Location.code).where(Location.warehouse_id == warehouse_id)).all())
    plan = Plan(kind="duplicate_area", warehouse_id=warehouse_id, request=payload)
    planned = []
    for index, row in enumerate(source_locations, start=1):
        code = _code(template, zone=target_code, index=index)
        if code in existing_codes:
            plan.conflicts.append(_conflict("duplicate_code",
                                            f"location code {code} already exists", code=code))
        stack = source_stacks.get(row.id)
        stack_plan = None
        if stack is not None:
            positions = stack_positions.get(stack.id, [])
            stack_plan = {
                "code": f"{target_code}-STACK-{index:04}",
                "max_layers": stack.max_layers,
                "max_total_weight": _str(stack.max_total_weight),
                "allowed_hu_types": stack.allowed_hu_types or [],
                # Per-layer limits are part of the configuration: copy the first layer's value,
                # which is what the generator writes for generated stacks.
                "layer_weight_limit": _str(positions[0].weight_limit) if positions else None,
            }
        planned.append({
            "code": code, "name": code, "kind": row.kind,
            "zone_code": target_code,
            "aisle_code": copied_aisles.get(aisle_codes.get(row.aisle_id, "")),
            "rack_code": copied_racks.get(
                (aisle_codes.get(row.aisle_id, ""), rack_codes.get(row.rack_id, (0, ""))[1])),
            "level_no": row.level_no,
            "x_m": None if row.x_m is None else str(D(str(row.x_m)) + offset_x),
            "y_m": None if row.y_m is None else str(D(str(row.y_m)) + offset_y),
            "length_cm": _str(row.length_cm), "width_cm": _str(row.width_cm),
            "height_cm": _str(row.height_cm), "capacity": _str(row.capacity),
            "capacity_uom": row.capacity_uom, "max_weight": _str(row.max_weight),
            "max_volume_l": _str(row.max_volume_l), "storage_mode": row.storage_mode,
            "mixing": row.mixing, "access": row.access, "pick_sequence": 0,
            "location_type_id": row.location_type_id,
            **({"stack": stack_plan} if stack_plan else {}),
        })

    boundary = None
    if source_zone.boundary:
        boundary = [[str(D(str(point[0])) + offset_x), str(D(str(point[1])) + offset_y)]
                    for point in source_zone.boundary]
    plan.objects = {
        "zones": [{"code": target_code, "name": target_code, "kind": source_zone.kind,
                   "boundary": boundary}],
        "aisles": [{"code": code, "name": code} for code in copied_aisles.values()],
        "racks": [{"code": code, "aisle_code": copied_aisles.get(aisle_code, ""),
                   "levels": None}
                  for (aisle_code, _source), code in copied_racks.items()],
        "locations": planned,
    }
    plan.counts = {"zones": 1, "aisles": len(copied_aisles), "racks": len(copied_racks),
                   "locations": len(planned),
                   "stacks": sum(1 for row in planned if row.get("stack"))}
    return plan


# ------------------------------------------------------------------ occupancy
def occupancy(session: Session, *, scope, warehouse_id: int, zone_id: int | None = None,
              owner_id: int | None = None, offset: int = 0, limit: int = 1000) -> dict[str, Any]:
    """Occupancy with two clearly separated answers: what the caller sees, and what is there.

    Three questions are kept apart, because conflating them produces false statements:

    * **what this caller may see** - stock, freeze, HU and quality *filtered by the owners in
      scope* (and by the selected owner, for a global principal too). This is the only thing a
      scoped caller is told.
    * **what the whole range holds for the caller** - aggregated in SQL over every location of the
      range, never extrapolated from the page. It is about *visible* facts, so it is labelled
      `visible`, not "free".
    * **whether the physical occupancy of the warehouse is knowable** - only a principal that can
      see every owner has that answer. As soon as a scope or an owner filter hides somebody else's
      stock, `physical_known` is false: `physical_occupancy`, `capacity_usage_pct` and
      `stack_layers_occupied` become `null` rather than a number the caller could use to infer
      what is hidden from it. The visible quantity and the visible stack layers stay available
      under their own names.
    """
    _require_active_warehouse(session, warehouse_id, scope)
    if not scope.is_global and not (scope.warehouse_ids and scope.owner_ids):
        from factoryflow.security import ScopeViolation

        raise ScopeViolation("a scoped occupancy view needs both warehouse and owner authority")
    authorised_owners: list[int] = [] if scope.is_global else sorted(scope.owner_ids)
    selected_owner = owner_id
    if owner_id is not None:
        if authorised_owners and owner_id not in authorised_owners:
            raise ValidationError("所选货主不在你的授权范围内")
        # The owner filter applies to *every* detail below, including for a global principal:
        # choosing an owner must narrow the stock, freeze, HU and quality facts, not just a label.
        visible_owner_ids = [owner_id]
    else:
        visible_owner_ids = list(authorised_owners)

    # Physical occupancy of the warehouse is only knowable when nothing is hidden: a global
    # principal with no owner filter. Any filter makes the remaining owners invisible.
    physical_known = scope.is_global and selected_owner is None

    location_filters = [Location.warehouse_id == warehouse_id]
    if zone_id is not None:
        location_filters.append(Location.zone_id == zone_id)
    total = session.scalar(
        select(func.count()).select_from(Location).where(*location_filters)) or 0
    locations = session.scalars(
        select(Location).where(*location_filters).order_by(Location.code)
        .offset(max(0, offset)).limit(max(1, min(limit, 2000)))).all()
    ids = [row.id for row in locations] or [-1]
    range_ids = select(Location.id).where(*location_filters)

    owner_identities = select(InventoryIdentity.id)
    if visible_owner_ids:
        owner_identities = owner_identities.where(
            InventoryIdentity.owner_id.in_(visible_owner_ids))

    # ---------------------------------------------------------------- page facts (filtered)
    balance_filters = [StockBalance.location_id.in_(ids), StockBalance.on_hand > 0,
                       StockBalance.identity_id.in_(owner_identities)]
    balances: dict[int, list[StockBalance]] = {}
    for row in session.scalars(select(StockBalance).where(*balance_filters)).all():
        balances.setdefault(row.location_id, []).append(row)

    # Remaining frozen quantity comes from the allocation slices that belong to the visible
    # owners. Summing a hold's other slices would report another owner's freeze as ours.
    hold_filters = [StockHold.location_id.in_(ids), StockHold.state != "released",
                    StockHoldAllocation.identity_id.in_(owner_identities)]
    holds: dict[int, list[dict[str, Any]]] = {}
    for hold, remaining in session.execute(
            select(StockHold, func.coalesce(func.sum(StockHoldAllocation.qty), 0))
            .join(StockHoldAllocation, StockHoldAllocation.hold_id == StockHold.id)
            .where(*hold_filters)
            .group_by(StockHold.id)).all():
        if D(str(remaining or 0)) <= 0:
            continue
        holds.setdefault(hold.location_id, []).append(
            {"uom": hold.uom, "remaining": D(str(remaining or 0))})

    hu_filters = [HandlingUnit.location_id.in_(ids)]
    if visible_owner_ids:
        hu_filters.append(HandlingUnit.owner_id.in_(visible_owner_ids))
    hus: dict[int, list[HandlingUnit]] = {}
    for row in session.scalars(select(HandlingUnit).where(*hu_filters)).all():
        hus.setdefault(row.location_id, []).append(row)
    visible_hu_ids = {row.id for rows in hus.values() for row in rows}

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
            held[hold["uom"]] = held.get(hold["uom"], ZERO) + hold["remaining"]

        capacity = None if location.capacity is None else D(location.capacity)
        capacity_declared = capacity is not None and bool(location.capacity_uom)

        def _usage(qty: Decimal | None) -> str | None:
            if not capacity_declared or capacity is None or capacity <= 0 or qty is None:
                return None
            return str((qty / capacity * 100).quantize(D("0.01")))

        # Two separate numbers: the *full* usage (only when nothing is hidden) and the usage of
        # what this caller can see. Reporting the visible one as "capacity usage" would let a
        # filtered view look like the location is half empty.
        capacity_qty = by_uom.get(location.capacity_uom) if capacity_declared else None
        capacity_usage_pct = _usage(capacity_qty) if physical_known else None
        visible_capacity_usage_pct = _usage(capacity_qty)

        stack = stacks.get(location.id)
        stack_max_layers = None if stack is None else stack.max_layers
        stack_layers_occupied: int | None = None
        visible_stack_layers_occupied: int | None = None
        if stack is not None:
            occupied_positions = [row for row in positions.get(stack.id, [])
                                  if row.occupied_by_hu_id is not None]
            visible_stack_layers_occupied = sum(
                1 for row in occupied_positions if row.occupied_by_hu_id in visible_hu_ids)
            # The full physical number is only reported when nothing can be hidden; otherwise it
            # stays null for *every* row, so a difference between rows cannot reveal that another
            # owner occupies a position.
            stack_layers_occupied = len(occupied_positions) if physical_known else None

        occupied = bool(location_balances) or bool(hus.get(location.id))
        if occupied:
            physical = "occupied"
        elif physical_known:
            physical = "free"
        else:
            physical = "unknown"

        rows_out.append({
            **_location_fact(location, stack),
            "on_hand_by_uom": [{"uom": uom, "qty": str(qty)}
                               for uom, qty in sorted(by_uom.items())],
            "reserved_by_uom": [{"uom": uom, "qty": str(qty)}
                                for uom, qty in sorted(reserved.items())],
            "held_by_uom": [{"uom": uom, "qty": str(qty)} for uom, qty in sorted(held.items())],
            # `occupied` describes what this caller can see; `physical_occupancy` describes the
            # location, and is `unknown` whenever somebody else's stock could be there.
            "occupied": occupied,
            "physical_occupancy": physical,
            "hu_codes": [row.code for row in hus.get(location.id, [])],
            "quality": sorted({quality_by_identity[b.identity_id]
                               for b in location_balances
                               if quality_by_identity.get(b.identity_id)}),
            "capacity_known": capacity_declared,
            "capacity_usage_pct": capacity_usage_pct,
            "visible_capacity_usage_pct": visible_capacity_usage_pct,
            "weight_used_kg": None,
            "stack_max_layers": stack_max_layers,
            "stack_layers_occupied": stack_layers_occupied,
            "visible_stack_layers_occupied": visible_stack_layers_occupied,
        })

    # ---------------------------------------------------------------- range facts (SQL)
    # Aggregated over the whole range from the *visible* facts, never from the page. The physical
    # occupancy is only filled in when nothing is hidden.
    page_occupied = sum(1 for row in rows_out if row["occupied"])

    # The range is aggregated over the *visible* facts only, so it is labelled `visible`: it is
    # not a claim that the other locations are empty.
    stock_in_range = select(StockBalance.location_id).where(
        StockBalance.location_id.in_(range_ids), StockBalance.on_hand > 0)
    if visible_owner_ids:
        stock_in_range = stock_in_range.where(StockBalance.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id.in_(visible_owner_ids))))
    hu_in_range = select(HandlingUnit.location_id).where(
        HandlingUnit.location_id.in_(range_ids))
    if visible_owner_ids:
        hu_in_range = hu_in_range.where(HandlingUnit.owner_id.in_(visible_owner_ids))
    visible_occupied_in_range = session.scalar(
        select(func.count()).select_from(
            stock_in_range.union(hu_in_range).subquery())) or 0

    return {
        "warehouse_id": warehouse_id,
        "offset": offset, "limit": limit, "total": int(total),
        "owner_id": selected_owner,
        "page": {"size": len(rows_out), "occupied": page_occupied,
                 "not_occupied": len(rows_out) - page_occupied},
        # Visible facts across the whole range (what this caller may see), clearly labelled.
        "visible": {"occupied": int(visible_occupied_in_range),
                    "not_occupied": int(total) - int(visible_occupied_in_range)},
        # Physical occupancy of the range: only stated when nothing is hidden.
        "physical_known": physical_known,
        "occupied": int(visible_occupied_in_range) if physical_known else None,
        "free": ((int(total) - int(visible_occupied_in_range))
                 if physical_known else None),
        "occupancy_known": physical_known,
        "scope": {"global": scope.is_global,
                  "owner_ids": [] if scope.is_global else sorted(authorised_owners),
                  "owner_filter": selected_owner},
        "rows": rows_out,
    }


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


def mark_draft_applied(session: Session, *, draft_id: int, command_ref: str,
                       scope, warehouse_id: int, plan: Plan) -> None:
    """Mark the draft a design came from as applied - after proving it is that draft.

    A `draft_id` is a claim, so every part of it is checked against facts:

    * the draft exists (an unknown id is refused, never ignored);
    * it belongs to the warehouse being applied to;
    * the caller may write there (the scope is the verified one, not the request's);
    * it is still a draft (`draft`), not already applied or discarded;
    * its stored payload is the design being applied - the payload digest must match the plan's
      request, so a draft cannot be used to bless a different design.

    Any failure raises, which aborts the caller's transaction: the application rolls back too.
    """
    from datetime import datetime, timezone

    row = session.get(DesignDraft, draft_id)
    if row is None:
        raise ValidationError(f"unknown draft {draft_id}",
                              details={"reason": "draft_not_found"})
    _require_active_warehouse(session, row.warehouse_id, scope)
    if int(row.warehouse_id) != int(warehouse_id):
        raise ConflictError(
            "the draft belongs to a different warehouse than the one being applied",
            details={"draft_warehouse_id": row.warehouse_id,
                     "warehouse_id": warehouse_id})
    if row.status != "draft":
        raise ConflictError(f"draft {draft_id} is {row.status}; it cannot be applied",
                            details={"status": row.status})
    if row.kind != plan.kind:
        raise ConflictError(
            f"draft {draft_id} is a {row.kind} design, not {plan.kind}",
            details={"draft_kind": row.kind, "plan_kind": plan.kind})
    stored = hashlib.sha256(
        json.dumps(row.payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]
    confirmed = hashlib.sha256(
        json.dumps({key: value for key, value in plan.request.items()
                    if key not in ("rows_data", "row_numbers", "plan_digest",
                                   "command_ref", "draft_id")},
                   sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]
    if stored != confirmed:
        raise ConflictError(
            "the draft does not describe the design being applied",
            details={"draft_digest": stored, "plan_digest": confirmed})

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


EXCEL_MAX_BYTES = 16 * 1024 * 1024
#: A zip bomb has a small compressed size and a huge expanded one, so the *uncompressed* total is
#: bounded as well. 100 MiB of XML covers a 20k-row sheet with room for shared strings.
EXCEL_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
#: A printable batch stays small enough to render and print in one go.
LABEL_MAX_CODES = 500
EXCEL_MAX_ROWS = 20_000


def plan_excel_import(session: Session, *, scope, warehouse_id: int,
                      rows: list[dict[str, Any]],
                      row_numbers: list[int] | None = None) -> Plan:
    """Validate every row before anything is written; blocking errors refuse the whole batch.

    `row_numbers` are the *real* worksheet rows the values came from, so an error points at the
    line the operator sees in Excel even when the sheet contains blank rows in between. The plan
    also carries a digest of the whole batch, so an apply can be bound to the exact file that was
    previewed rather than to a truncated sample.
    """
    _require_active_warehouse(session, warehouse_id, scope)
    if not rows:
        raise ValidationError("the file has no data rows")
    if len(rows) > EXCEL_MAX_ROWS:
        raise ValidationError(
            f"the file has {len(rows)} data rows; the limit for one import is {EXCEL_MAX_ROWS}")
    zones = {row.code: row for row in session.scalars(
        select(Zone).where(Zone.warehouse_id == warehouse_id)).all()}
    aisles = {row.code: row for row in session.scalars(
        select(Aisle).where(Aisle.warehouse_id == warehouse_id)).all()}
    racks = {(row.aisle_id, row.code): row for row in session.scalars(
        select(Rack).where(Rack.aisle_id.in_([a.id for a in aisles.values()] or [-1]))).all()}
    existing = {row.code: row for row in session.scalars(
        select(Location).where(Location.warehouse_id == warehouse_id)).all()}

    # The source rows travel with the plan so an apply can re-validate the *same* file against the
    # locked database; they are stripped from the preview response (see `Plan.as_dict`).
    plan = Plan(kind="excel", warehouse_id=warehouse_id,
                request={"rows": len(rows), "rows_data": rows,
                         "row_numbers": row_numbers or []})
    creates: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    seen: set[str] = set()

    for position, raw in enumerate(rows):
        # The spreadsheet row, not the position in the parsed list: blank lines in the file do
        # not renumber the errors the operator has to fix.
        index = (row_numbers[position] if row_numbers and position < len(row_numbers)
                 else position + 2)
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
    # The batch facts are set first; the digest is then computed over them plus the plan itself.
    plan.objects["batch"] = {
        "warehouse_id": warehouse_id,
        "rows": len(rows),
        "rows_digest": excel_batch_digest(rows),
    }
    # What an apply is actually bound to: the whole plan, not just the file bytes.
    plan.objects["batch"]["plan_digest"] = excel_plan_digest(plan)
    return plan


def excel_batch_digest(rows: list[dict[str, Any]]) -> str:
    """Fingerprint of the imported data (the file's content, not the plan)."""
    payload = json.dumps(rows, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def excel_plan_digest(plan: Plan) -> str:
    """Fingerprint of the *plan*: warehouse, data, objects and the facts they would change.

    Proving the file is the same is not enough - the database may have moved underneath it. This
    digest covers the warehouse, the row count and data digest, every creation, every update with
    its `before` facts, and the counts, so a preview can only be applied to the state it described.
    """
    batch = plan.objects.get("batch") or {}
    payload = json.dumps(
        {"kind": "excel",
         "warehouse_id": plan.warehouse_id,
         "rows": batch.get("rows"),
         "rows_digest": batch.get("rows_digest"),
         "creates": plan.objects.get("creates", []),
         "updates": plan.objects.get("updates", []),
         "counts": plan.counts},
        sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def apply_excel_plan(session: Session, *, scope, plan: Plan,
                     expected_digest: str | None = None,
                     allow_unconfirmed: bool = False) -> dict[str, Any]:
    """Write an Excel batch, bound to the plan the operator confirmed.

    Same rules as `apply_plan`: the confirmation digest is required, the warehouse is locked, the
    facts are re-read, the plan is recomputed and compared, and only then is anything written. A
    batch previewed in one warehouse can therefore never be applied to another, and a target whose
    configuration changed since the preview is refused instead of overwritten.
    """
    from factoryflow.services.locks import acquire_scope_lock

    if expected_digest is None and not allow_unconfirmed:
        raise ValidationError(
            "an Excel batch must be applied with the digest of the preview it was confirmed from",
            details={"reason": "confirmation_required"})

    _require_active_warehouse(session, plan.warehouse_id, scope)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    _require_active_warehouse(session, plan.warehouse_id, scope)

    if expected_digest is not None:
        request = dict(plan.request)
        rows = request.get("rows_data")
        numbers = request.get("row_numbers")
        if rows is None:
            raise ValidationError(
                "the Excel plan cannot be re-validated: it carries no source rows",
                details={"reason": "plan_without_rows"})
        fresh = plan_excel_import(session, scope=scope, warehouse_id=plan.warehouse_id,
                                  rows=rows, row_numbers=numbers)
        if fresh.conflicts:
            raise ConflictError(
                "the file is no longer applicable: the warehouse changed since the preview",
                details={"conflicts": fresh.conflicts[:50]})
        actual = (fresh.objects.get("batch") or {}).get("plan_digest")
        if actual != expected_digest:
            raise ConflictError(
                "the confirmed preview does not match the current facts; preview again",
                details={"expected": expected_digest, "actual": actual})
        plan = fresh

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


def _replan(session: Session, *, scope, plan: Plan):
    """Recompute the plan from its own request against the current database."""
    request = dict(plan.request)
    request.setdefault("kind", plan.kind)
    request["warehouse_id"] = plan.warehouse_id
    if plan.kind == "rack_grid":
        return plan_rack_grid(session, scope=scope, payload=request)
    if plan.kind == "floor_area":
        return plan_floor_area(session, scope=scope, payload=request)
    if plan.kind == "bulk_edit":
        return plan_bulk_edit(session, scope=scope, payload=request)
    if plan.kind == "duplicate_area":
        return plan_duplicate_area(session, scope=scope, payload=request)
    raise ValidationError(f"unknown design kind {plan.kind!r}")


def _occupancy(session: Session, location_id: int) -> dict[str, Any]:
    """What really sits in a location: stock, reservations, holds and HU presence."""
    balances = session.scalars(select(StockBalance).where(
        StockBalance.location_id == location_id)).all()
    on_hand = sum((D(row.on_hand) for row in balances), ZERO)
    reserved = sum((D(row.reserved or 0) for row in balances), ZERO)
    held = sum((D(row.held or 0) for row in balances), ZERO)
    holds = session.scalars(select(StockHold).where(
        StockHold.location_id == location_id, StockHold.state != "released")).all()
    held += sum((D(row.qty or 0) for row in holds), ZERO)
    hus = session.scalars(select(HandlingUnit).where(
        HandlingUnit.location_id == location_id)).all()
    stacks = session.scalars(select(StorageStack).where(
        StorageStack.location_id == location_id)).all()
    occupied_positions = 0
    for stack in stacks:
        occupied_positions += sum(
            1 for row in session.scalars(select(StackPosition).where(
                StackPosition.stack_id == stack.id)).all() if row.occupied_by_hu_id)
    tasks = session.scalar(select(func.count()).select_from(TaskLine).where(
        TaskLine.from_location_id == location_id,
        TaskLine.state.in_(("pending", "in_progress", "confirmed")))) or 0
    return {"on_hand": on_hand, "reserved": reserved, "held": held,
            "hus": [hu.code for hu in hus], "occupied_positions": occupied_positions,
            "open_task_lines": int(tasks)}


def _assert_change_is_safe(session: Session, location: Location,
                           changes: dict[str, Any]) -> None:
    """A configuration change may not undercut the stock that already sits there.

    `resource_service.set_location_physical` validates *inputs*; it does not know whether the
    location is in use. These rules close that gap, using the existing facts (and without
    inventing a second capacity model):

    * capacity may not drop below what is on hand in its own unit;
    * weight may not drop below the current load (refused when the load's weight is unknown);
    * dimensions may not shrink below the footprint of the HUs standing there;
    * storage mode / mixing may not be changed while the location holds stock or an HU, because
      that would retroactively make the current content illegal;
    * coordinates may not move a location that holds stock or an HU (that is a move, and a move
      is a task, not a configuration edit).
    """
    facts = _occupancy(session, location.id)
    has_content = facts["on_hand"] > 0 or bool(facts["hus"]) or facts["held"] > 0

    if "capacity" in changes and changes["capacity"] is not None:
        if location.capacity_uom and facts["on_hand"] > 0:
            on_hand_same_unit = session.scalar(
                select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                    StockBalance.location_id == location.id,
                    StockBalance.uom == location.capacity_uom)) or 0
            if D(str(changes["capacity"])) < D(str(on_hand_same_unit)):
                raise ConflictError(
                    f"location {location.code} holds {on_hand_same_unit} "
                    f"{location.capacity_uom}; capacity cannot drop below that")

    if "max_weight" in changes and changes["max_weight"] is not None and has_content:
        from factoryflow.services import resource_service as _res

        physical = _res.location_occupancy(session, location)
        used = physical.get("occupied_weight_kg")
        if used is None:
            raise ConflictError(
                f"location {location.code} holds stock of unknown weight; a weight limit "
                "cannot be lowered on an unprovable load")
        if D(str(changes["max_weight"])) < D(str(used)):
            raise ConflictError(
                f"location {location.code} already carries {used} kg; the weight limit "
                "cannot drop below that")

    for axis in ("length_cm", "width_cm", "height_cm"):
        if axis in changes and changes[axis] is not None and facts["hus"]:
            current = getattr(location, axis)
            if current is not None and D(str(changes[axis])) < D(str(current)):
                raise ConflictError(
                    f"location {location.code} holds a handling unit; {axis} cannot shrink")

    for field in ("storage_mode", "mixing"):
        if field in changes and changes[field] is not None and has_content:
            if str(getattr(location, field)) != str(changes[field]):
                raise ConflictError(
                    f"location {location.code} is occupied; {field} cannot be changed while "
                    "stock or a handling unit is there")

    for field in ("x_m", "y_m", "level_no"):
        if field in changes and changes[field] is not None and has_content:
            if str(getattr(location, field)) != str(changes[field]):
                raise ConflictError(
                    f"location {location.code} is occupied; moving it is a warehouse task, "
                    "not a configuration change")

    if changes.get("active") is False and has_content:
        raise ConflictError(
            f"location {location.code} holds stock or a handling unit; it cannot be disabled")


def _assert_position_is_legal(session: Session, location: Location,
                              x_m: Decimal, y_m: Decimal) -> None:
    """A coordinate change obeys the same geometry as generation.

    * the whole footprint must stay inside the zone's declared boundary, when it has one;
    * it may not overlap another location of the same warehouse **on the same level**
      (two levels of one rack legitimately share a footprint);
    * a location that holds stock or a handling unit may not be moved at all - that is a
      warehouse task, not a configuration edit (checked in `_assert_change_is_safe`).
    """
    width = D(str(location.length_cm)) / 100 if location.length_cm else D("0")
    depth = D(str(location.width_cm)) / 100 if location.width_cm else D("0")
    footprint = _footprint(x_m, y_m, width, depth)

    zone = session.get(Zone, location.zone_id) if location.zone_id else None
    if zone is not None and zone.boundary:
        region = _region(zone.boundary)
        if not (region.covers(footprint) or region.contains(footprint)):
            raise ConflictError(
                f"location {location.code} would lie outside the zone boundary")

    others = existing_footprints(session, location.warehouse_id,
                                 exclude_location_ids=[location.id])
    clashes = _conflicts_with(footprint, location.level_no, others)
    if clashes:
        raise ConflictError(
            f"location {location.code} would overlap existing location id(s) {clashes[:5]}")


def _apply_changes(session: Session, location: Location, changes: dict[str, Any]) -> None:
    """Send an Excel row through the same service calls the UI uses (no direct column writes)."""
    _assert_change_is_safe(session, location, changes)
    if "x_m" in changes or "y_m" in changes:
        current_x = D(str(location.x_m)) if location.x_m is not None else ZERO
        current_y = D(str(location.y_m)) if location.y_m is not None else ZERO
        x_m = D(str(changes.get("x_m", current_x)))
        y_m = D(str(changes.get("y_m", current_y)))
        _assert_position_is_legal(session, location, x_m, y_m)
        space_service.set_coordinates(session, location_id=location.id,
                                      x_m=x_m, y_m=y_m)
        session.flush()
        # The confirmed value is what must be stored: never accept a silent no-op.
        stored = session.get(Location, location.id)
        if D(str(stored.x_m)) != x_m or D(str(stored.y_m)) != y_m:
            raise ConflictError(
                f"location {location.code} coordinates were not persisted as confirmed")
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
def labels(session: Session, *, scope, warehouse_id: int, codes: list[str] | None = None,
           copies: int = 1, zone_id: int | None = None, rack_id: int | None = None) -> dict[str, Any]:
    """Code 128 labels for real location codes (encoded, never retyped by hand).

    The profile selects the literal code or its warehouse-qualified FF1 representation.
    """
    from barcode import Code128
    from barcode.writer import SVGWriter

    from factoryflow.services import site_profile
    site = _require_active_warehouse(session, warehouse_id, scope)
    profile = site_profile.current(session, warehouse_id)
    if codes is None:
        # Batch by region or rack: the operator selects a shelf and prints everything on it.
        filters = [Location.warehouse_id == warehouse_id]
        if zone_id is not None:
            filters.append(Location.zone_id == zone_id)
        if rack_id is not None:
            filters.append(Location.rack_id == rack_id)
        codes = list(session.scalars(
            select(Location.code).where(*filters).order_by(Location.code)).all())
    if not codes:
        raise ValidationError("at least one location code is required")
    if len(codes) > LABEL_MAX_CODES:
        raise ValidationError(
            f"at most {LABEL_MAX_CODES} labels per batch; narrow the selection")
    if copies < 1 or copies > 50:
        raise ValidationError("copies must be between 1 and 50")
    locations = {row.code: row for row in session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.code.in_(codes))).all()}
    missing = [code for code in codes if code not in locations]
    if missing:
        raise ValidationError(f"unknown location code(s): {missing[:10]}")

    values = {code: site_profile.barcode(site.code, code, profile["encoding"]) for code in codes}
    from sqlalchemy import or_
    encoded = set(values.values())
    for entry in session.scalars(select(Location).where(
            Location.warehouse_id == warehouse_id, Location.active.is_(True),
            or_(Location.code.in_(list(values.values())), Location.barcode.in_(list(values.values()))))):
        for candidate in (entry.code, entry.barcode):
            if candidate in encoded and values.get(entry.code) != candidate:
                raise ValidationError("标签与其他库位编码或登记条码冲突，请核对后生成。")
    out = []
    for code in codes:
        buffer = io.BytesIO()
        Code128(values[code], writer=SVGWriter()).write(buffer)
        out.append({
            "code": code,
            "barcode": values[code],
            "profile_version": profile["version"], "encoding": profile["encoding"],
            "symbology": "code128",
            "svg": buffer.getvalue().decode("utf-8"),
            "copies": copies,
        })
    return {"warehouse_id": warehouse_id, "count": len(out), "labels": out}


# ------------------------------------------------------------------ withdrawal
def withdraw(session: Session, *, scope, warehouse_id: int, codes: list[str],
             mode: str = "retire", reason: str = "", actor: str = "") -> dict[str, Any]:
    """Withdraw a configuration that was applied but never used.

    Distinguishes the two situations the operator actually faces:

    * **retire** - the resources exist but nothing references them (no stock, no reservations,
      no holds, no handling unit, no open task line): they are deactivated, keeping their
      identity, code and audit trail so history stays resolvable.
    * **delete** - only when the row is provably unused *and* has no history at all; the row is
      removed. A location that ever held anything is never deleted.

    Anything that has been used is refused: a design withdrawal must not erase business facts.
    """
    _require_active_warehouse(session, warehouse_id, scope)
    from factoryflow.services.locks import acquire_scope_lock

    acquire_scope_lock(session, warehouse_id)

    if not codes:
        raise ValidationError("withdrawal needs at least one location code")
    if mode not in ("retire", "delete"):
        raise ValidationError("mode must be 'retire' or 'delete'")

    rows = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.code.in_(codes))).all()
    found = {row.code for row in rows}
    missing = [code for code in codes if code not in found]
    if missing:
        raise ValidationError(f"unknown location code(s): {missing[:10]}")

    retired: list[str] = []
    deleted: list[str] = []
    refused: list[dict[str, Any]] = []
    for location in rows:
        facts = _occupancy(session, location.id)
        used = (facts["on_hand"] > 0 or facts["reserved"] > 0 or facts["held"] > 0
                or bool(facts["hus"]) or facts["occupied_positions"] > 0
                or facts["open_task_lines"] > 0)
        if used:
            refused.append({"code": location.code, "reason": "in_use", **{
                key: str(value) if isinstance(value, Decimal) else value
                for key, value in facts.items()}})
            continue
        if mode == "retire":
            masterdata_service.deactivate(session, location)
            retired.append(location.code)
            continue
        # `delete` additionally requires that no history ever pointed at this row.
        from factoryflow.domain.models import StockLedger
        from factoryflow.domain.task import TaskLine as _Line

        ever = session.scalar(select(func.count()).select_from(StockLedger).where(
            StockLedger.location_id == location.id)) or 0
        mentions = session.scalar(select(func.count()).select_from(_Line).where(
            or_(_Line.from_location_id == location.id,
                _Line.suggested_location_id == location.id,
                _Line.actual_to_location_id == location.id))) or 0
        if ever or mentions:
            refused.append({"code": location.code, "reason": "has_history",
                            "ledger_rows": int(ever), "task_lines": int(mentions)})
            continue
        for stack in session.scalars(select(StorageStack).where(
                StorageStack.location_id == location.id)).all():
            session.delete(stack)
        session.delete(location)
        deleted.append(location.code)

    if refused:
        raise ConflictError(
            f"{len(refused)} location(s) cannot be withdrawn; nothing was changed",
            details={"refused": refused[:20]})
    session.flush()
    return {"mode": mode, "withdrawn": len(retired) + len(deleted),
            "retired": retired, "deleted": deleted, "reason": reason, "actor": actor}
