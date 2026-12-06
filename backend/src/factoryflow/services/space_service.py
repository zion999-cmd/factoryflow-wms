"""Warehouse space model: coordinates, layout versions and honest distances (P0005.4 §3.1).

Coordinates are *additions* to `Location`/`Zone`/`Workstation` - there is no second location
ledger. Three rules keep the data honest:

* a distance is only a distance if its kind is stated: `geometric` (straight line),
  `travel` (a real route length) or `unknown`. A straight line is never presented as a travel
  distance;
* a warehouse without coordinates keeps working: callers fall back to `pick_sequence`, and a
  missing distance is `None`, never a guess;
* layout versions are recorded, so an import can say which layout it produced.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import LocationDistance, WarehouseLayout
from factoryflow.domain.models import Location, Warehouse

DISTANCE_KINDS = ("geometric", "travel", "unknown")
REF_KINDS = ("location", "workstation", "zone")
D = Decimal


# ------------------------------------------------------------------ layout
def create_layout_version(session: Session, *, warehouse_id: int, version: int,
                          note: str | None = None) -> WarehouseLayout:
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if version < 1:
        raise ValidationError("layout versions start at 1")
    if session.scalar(select(WarehouseLayout).where(
            WarehouseLayout.warehouse_id == warehouse_id,
            WarehouseLayout.version == version)):
        raise ConflictError(f"layout version {version} already exists")
    row = WarehouseLayout(warehouse_id=warehouse_id, version=version, note=note)
    session.add(row)
    session.flush()
    return row


def active_layout(session: Session, *, warehouse_id: int) -> WarehouseLayout | None:
    return session.scalar(select(WarehouseLayout).where(
        WarehouseLayout.warehouse_id == warehouse_id,
        WarehouseLayout.active.is_(True)).order_by(WarehouseLayout.version.desc()))


def set_layout_active(session: Session, *, warehouse_id: int, version: int) -> WarehouseLayout:
    rows = session.scalars(select(WarehouseLayout).where(
        WarehouseLayout.warehouse_id == warehouse_id)).all()
    target = None
    for row in rows:
        row.active = row.version == version
        if row.active:
            target = row
    if target is None:
        raise ValidationError(f"unknown layout version {version}")
    session.flush()
    return target


def set_origin(session: Session, *, warehouse_id: int, origin_x_m: Decimal | str | None,
               origin_y_m: Decimal | str | None,
               rotation_deg: Decimal | str | None = None) -> Warehouse:
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    warehouse.origin_x_m = None if origin_x_m is None else D(str(origin_x_m))
    warehouse.origin_y_m = None if origin_y_m is None else D(str(origin_y_m))
    if rotation_deg is not None:
        rotation = D(str(rotation_deg))
        if not (D(-360) <= rotation <= D(360)):
            raise ValidationError("rotation must be between -360 and 360 degrees")
        warehouse.rotation_deg = rotation
    session.flush()
    return warehouse


# -------------------------------------------------------------- coordinates
def set_coordinates(session: Session, *, location_id: int,
                    x_m: Decimal | str | None = None,
                    y_m: Decimal | str | None = None,
                    z_m: Decimal | str | None = None) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    for name, value in (("x_m", x_m), ("y_m", y_m), ("z_m", z_m)):
        if value is None:
            continue
        number = D(str(value))
        setattr(location, name, number)
    session.flush()
    return location


def set_zone_space(session: Session, *, zone_id: int,
                   x_m: Decimal | str | None = None,
                   y_m: Decimal | str | None = None,
                   boundary: list | None = None):
    from factoryflow.domain.masterdata import Zone

    zone = session.get(Zone, zone_id)
    if zone is None:
        raise ValidationError(f"unknown zone {zone_id}")
    if x_m is not None:
        zone.x_m = D(str(x_m))
    if y_m is not None:
        zone.y_m = D(str(y_m))
    if boundary is not None:
        _validate_boundary(boundary)
        zone.boundary = boundary
    session.flush()
    return zone


def _validate_boundary(boundary: list) -> None:
    if not isinstance(boundary, list) or len(boundary) < 3:
        raise ValidationError("a boundary needs at least three points")
    for point in boundary:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValidationError("each boundary point is [x, y] in metres")
        try:
            D(str(point[0])), D(str(point[1]))
        except Exception:  # noqa: BLE001 - any non-number is a bad point
            raise ValidationError("boundary coordinates must be numbers") from None


def spatial_model(session: Session, *, warehouse_id: int) -> dict[str, Any]:
    """The layout facts of one warehouse, including how complete they are."""
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    locations = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id).order_by(Location.code)).all()
    with_coords = [row for row in locations
                   if None not in (row.x_m, row.y_m)]
    layout = active_layout(session, warehouse_id=warehouse_id)
    return {
        "warehouse_id": warehouse_id,
        "origin": {"x_m": None if warehouse.origin_x_m is None else str(warehouse.origin_x_m),
                   "y_m": None if warehouse.origin_y_m is None else str(warehouse.origin_y_m),
                   "rotation_deg": (None if warehouse.rotation_deg is None
                                    else str(warehouse.rotation_deg))},
        "layout_version": None if layout is None else layout.version,
        "locations": [
            {"id": row.id, "code": row.code,
             "x_m": None if row.x_m is None else str(row.x_m),
             "y_m": None if row.y_m is None else str(row.y_m),
             "z_m": None if row.z_m is None else str(row.z_m),
             "kind": row.kind, "storage_mode": row.storage_mode}
            for row in locations
        ],
        "coverage": {"total": len(locations), "with_coordinates": len(with_coords),
                     "complete": len(with_coords) == len(locations) and bool(locations)},
    }


# ----------------------------------------------------------------- distance
def set_distance(session: Session, *, warehouse_id: int, from_ref: str, to_ref: str,
                 from_kind: str = "location", to_kind: str = "location",
                 distance_m: Decimal | str, distance_kind: str = "travel",
                 source: str | None = None) -> LocationDistance:
    if from_kind not in REF_KINDS or to_kind not in REF_KINDS:
        raise ValidationError(f"distance endpoints must be one of {list(REF_KINDS)}")
    if distance_kind not in DISTANCE_KINDS:
        raise ValidationError(f"unknown distance kind {distance_kind!r}")
    value = D(str(distance_m))
    if value < 0:
        raise ValidationError("a distance cannot be negative")
    if distance_kind == "unknown":
        raise ValidationError(
            "an unknown distance is expressed by absence, not by a row claiming unknown"
        )
    row = session.scalar(select(LocationDistance).where(
        LocationDistance.warehouse_id == warehouse_id,
        LocationDistance.from_kind == from_kind, LocationDistance.from_ref == from_ref,
        LocationDistance.to_kind == to_kind, LocationDistance.to_ref == to_ref))
    if row is None:
        row = LocationDistance(warehouse_id=warehouse_id, from_kind=from_kind,
                               from_ref=from_ref, to_kind=to_kind, to_ref=to_ref,
                               distance_m=value, distance_kind=distance_kind,
                               source=source)
        session.add(row)
    else:
        row.distance_m = value
        row.distance_kind = distance_kind
        row.source = source
    session.flush()
    return row


def distance(session: Session, *, warehouse_id: int, from_ref: str, to_ref: str,
             from_kind: str = "location",
             to_kind: str = "location") -> dict[str, Any]:
    """A distance and its kind, or `unknown` when nothing is configured.

    A geometric distance is returned *labelled* as such: a caller that needs a travel route
    must not treat a straight line as one.
    """
    for kind in ("travel", "geometric"):
        row = session.scalar(select(LocationDistance).where(
            LocationDistance.warehouse_id == warehouse_id,
            LocationDistance.from_kind == from_kind,
            LocationDistance.from_ref == from_ref,
            LocationDistance.to_kind == to_kind,
            LocationDistance.to_ref == to_ref,
            LocationDistance.distance_kind == kind))
        if row is not None:
            return {"distance_m": str(row.distance_m), "kind": row.distance_kind,
                    "source": row.source, "known": True}
    return {"distance_m": None, "kind": "unknown", "source": None, "known": False}


def distances_from(session: Session, *, warehouse_id: int, from_ref: str,
                   to_kind: str = "location") -> dict[str, dict[str, Any]]:
    rows = session.scalars(select(LocationDistance).where(
        LocationDistance.warehouse_id == warehouse_id,
        LocationDistance.from_kind == "location",
        LocationDistance.from_ref == from_ref,
        LocationDistance.to_kind == to_kind)).all()
    return {row.to_ref: {"distance_m": str(row.distance_m),
                         "kind": row.distance_kind, "known": True} for row in rows}


def euclidean_m(session: Session, *, warehouse_id: int, from_ref: str,
                to_ref: str) -> dict[str, Any]:
    """Straight-line distance between two located resources, labelled as geometric."""
    rows = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id,
        Location.code.in_([from_ref, to_ref]))).all()
    if len(rows) != 2:
        return {"distance_m": None, "kind": "unknown", "known": False}
    a, b = rows
    if None in (a.x_m, a.y_m, b.x_m, b.y_m):
        return {"distance_m": None, "kind": "unknown", "known": False}
    dx = D(a.x_m) - D(b.x_m)
    dy = D(a.y_m) - D(b.y_m)
    return {"distance_m": str(((dx * dx + dy * dy).sqrt()).quantize(D("0.001"))),
            "kind": "geometric", "known": True}


def batch_set_coordinates(session: Session, *, warehouse_id: int,
                          rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bulk coordinate update for import tooling; every row is validated first."""
    prepared = []
    for row in rows:
        location = session.scalar(select(Location).where(
            Location.warehouse_id == warehouse_id, Location.code == row["code"]))
        if location is None:
            raise ValidationError(f"unknown location {row['code']!r}")
        prepared.append((location, row))
    out = []
    for location, row in prepared:
        if row.get("x_m") is not None:
            location.x_m = D(str(row["x_m"]))
        if row.get("y_m") is not None:
            location.y_m = D(str(row["y_m"]))
        if row.get("z_m") is not None:
            location.z_m = D(str(row["z_m"]))
        out.append({"code": location.code,
                    "x_m": None if location.x_m is None else str(location.x_m),
                    "y_m": None if location.y_m is None else str(location.y_m)})
    session.flush()
    return out
