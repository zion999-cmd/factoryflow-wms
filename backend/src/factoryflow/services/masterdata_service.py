"""Master data application services: create/query/update/deactivate + guards.

Reference implementation: Q7 `api/wms/models/structure.py` (MIT, commit
d0b1cbe) for the Site/Warehouse/Zone/Location shape, InvenTree MPTT location
tree for hierarchy, `users/models.py:Owner` for owner inheritance.

Guards implemented here (P0004.1 §4.1):
  * codes are unique per scope (DB constraints + explicit errors);
  * referenced entities cannot be deleted, only deactivated;
  * `in_transit` zones can never be made promisable;
  * UOM conversions must be positive and exact;
  * capacity / mixing / access values are validated against the vocabulary.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import (
    LOCATION_TYPES,
    NON_PROMISABLE_ZONE_KINDS,
    ZONE_KINDS,
    LocationType,
    Lot,
    Owner,
    PackagingSpec,
    Site,
    Uom,
    UomConversion,
    Zone,
)
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, Warehouse
from factoryflow.errors import ConflictError, ValidationError

MIXING_POLICIES = ("mixed", "single_sku", "single_batch")
ACCESS_MODES = ("ground", "step", "forklift")


# ---------------------------------------------------------------- structure
def create_site(session: Session, *, code: str, name: str, timezone: str = "Asia/Shanghai") -> Site:
    if session.execute(select(Site).where(Site.code == code)).scalar_one_or_none():
        raise ConflictError(f"site code {code!r} already exists")
    site = Site(code=code, name=name, timezone=timezone)
    session.add(site)
    session.flush()
    return site


def create_warehouse(session: Session, *, code: str, name: str, site_id: int | None = None) -> Warehouse:
    """Create a warehouse under the configuration management lock.

    A new warehouse must not appear while a shared configuration change is being validated
    against "every existing warehouse": the two take the same transaction lock, so the change
    sees either the warehouse before it exists or after it is complete (P0007 §3.4).
    """
    from factoryflow.services.locks import acquire_config_lock

    acquire_config_lock(session)
    if session.execute(select(Warehouse).where(Warehouse.code == code)).scalar_one_or_none():
        raise ConflictError(f"warehouse code {code!r} already exists")
    if site_id is not None and session.get(Site, site_id) is None:
        raise ValidationError(f"unknown site {site_id}")
    wh = Warehouse(code=code, name=name, site_id=site_id)
    session.add(wh)
    session.flush()
    return wh


def create_zone(
    session: Session, *, warehouse_id: int, code: str, name: str, kind: str = "bulk"
) -> Zone:
    """A zone's kind decides whether its locations may be promised to an order."""
    if kind not in ZONE_KINDS:
        raise ValidationError(f"unknown zone kind {kind!r}", details={"allowed": list(ZONE_KINDS)})
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    dup = session.execute(
        select(Zone).where(Zone.warehouse_id == warehouse_id, Zone.code == code)
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"zone code {code!r} already exists in warehouse {warehouse_id}")
    zone = Zone(warehouse_id=warehouse_id, code=code, name=name, kind=kind)
    session.add(zone)
    session.flush()
    return zone


def override_zone_promisable(
    session: Session, *, zone_id: int, promisable: bool, reason: str, approved_by: str
) -> Zone:
    """Controlled override (F03): requires a reason and an approver."""
    zone = session.get(Zone, zone_id)
    if zone is None:
        raise ValidationError(f"unknown zone {zone_id}")
    if promisable and zone.kind in NON_PROMISABLE_ZONE_KINDS and zone.kind == "in_transit":
        raise ValidationError("in_transit zone must never be promisable")
    if not reason or not approved_by:
        raise ValidationError("override requires reason and approved_by")
    zone.promisable_override = promisable
    zone.override_reason = reason
    zone.override_approved_by = approved_by
    session.flush()
    return zone


def assert_zone_kind(kind: str, *, field: str = "kind") -> str:
    """A zone kind decides what the area is for; it is a fixed vocabulary, not free text."""
    if kind not in ZONE_KINDS:
        raise ValidationError(f"unknown zone kind {kind!r}",
                             details={"allowed": list(ZONE_KINDS)})
    return kind


def assert_location_kind(kind: str, *, field: str = "kind") -> str:
    """One validation for every path that names a location kind.

    The Designer, the console, the import and the receiving service all create locations; before
    P0007 each carried its own idea of the accepted values, so a typo became a live bulk
    location. The set lives in the domain module and is checked here.
    """
    from factoryflow.domain.masterdata import LOCATION_KINDS

    value = str(kind or "").strip()
    if value not in LOCATION_KINDS:
        raise ValidationError(f"unknown {field} {value!r}",
                              details={"allowed": list(LOCATION_KINDS)})
    return value


def create_location_type(session: Session, *, code: str, name: str, kind: str = "shelf",
                          allocatable: bool = True) -> LocationType:
    assert_location_kind(kind)
    if session.execute(
        select(LocationType).where(LocationType.code == code)
    ).scalar_one_or_none():
        raise ConflictError(f"location type {code!r} already exists")
    lt = LocationType(code=code, name=name, kind=kind, allocatable=allocatable)
    session.add(lt)
    session.flush()
    return lt


def create_location(
    session: Session,
    *,
    warehouse_id: int,
    code: str,
    name: str,
    zone_id: int | None = None,
    location_type_id: int | None = None,
    kind: str = "bulk",
    access: str = "ground",
    mixing: str = "mixed",
    capacity: Decimal | str | None = None,
    capacity_uom: str | None = None,
    max_weight: Decimal | str | None = None,
    pick_sequence: int = 0,
    barcode: str | None = None,
) -> Location:
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    kind = assert_location_kind(kind)
    if access not in ACCESS_MODES:
        raise ValidationError(f"unknown access {access!r}")
    if mixing not in MIXING_POLICIES:
        raise ValidationError(f"unknown mixing policy {mixing!r}")
    if location_type_id is not None:
        location_type = session.get(LocationType, location_type_id)
        if location_type is None:
            raise ValidationError(f"unknown location type {location_type_id}")
        if (location_type.kind or "").lower() != kind:
            # A type carries the physical form; a location that disagrees with its type would
            # make capacity and access rules read two different facts.
            raise ValidationError(
                f"location kind {kind!r} does not match its type "
                f"{location_type.code!r} ({location_type.kind})",
                details={"kind": kind, "location_type_kind": location_type.kind})
    if zone_id is not None:
        zone = session.get(Zone, zone_id)
        if zone is None:
            raise ValidationError(f"unknown zone {zone_id}")
        if zone.warehouse_id != warehouse_id:
            raise ValidationError("zone belongs to a different warehouse")
    dup = session.execute(
        select(Location).where(Location.warehouse_id == warehouse_id, Location.code == code)
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"location code {code!r} already exists in warehouse {warehouse_id}")
    loc = Location(
        warehouse_id=warehouse_id,
        code=code,
        name=name,
        kind=kind,
        zone_id=zone_id,
        location_type_id=location_type_id,
        access=access,
        mixing=mixing,
        capacity=None if capacity is None else Decimal(str(capacity)),
        capacity_uom=capacity_uom,
        max_weight=None if max_weight is None else Decimal(str(max_weight)),
        pick_sequence=pick_sequence,
        barcode=barcode,
    )
    session.add(loc)
    session.flush()
    return loc


def location_is_allocatable(session: Session, location: Location) -> bool:
    """Resolve allocatability: location override → location type → zone → kind."""
    if location.allocatable_override is not None:
        return location.allocatable_override
    if location.location_type_id is not None:
        lt = session.get(LocationType, location.location_type_id)
        if lt is not None:
            return lt.allocatable
    if location.zone_id is not None:
        zone = session.get(Zone, location.zone_id)
        if zone is not None:
            return zone.promisable
    return location.kind not in NON_PROMISABLE_ZONE_KINDS


# -------------------------------------------------------------------- owner
def create_owner(session: Session, *, code: str, name: str) -> Owner:
    if session.execute(select(Owner).where(Owner.code == code)).scalar_one_or_none():
        raise ConflictError(f"owner code {code!r} already exists")
    owner = Owner(code=code, name=name)
    session.add(owner)
    session.flush()
    return owner


def default_owner(session: Session) -> Owner:
    owner = session.execute(select(Owner).where(Owner.code == "DEFAULT")).scalar_one_or_none()
    if owner is None:
        owner = Owner(code="DEFAULT", name="Default owner")
        session.add(owner)
        session.flush()
    return owner


# --------------------------------------------------------------- uom / pkg
def create_uom(session: Session, *, code: str, name: str, decimals_allowed: bool = False) -> Uom:
    if session.execute(select(Uom).where(Uom.code == code)).scalar_one_or_none():
        raise ConflictError(f"uom {code!r} already exists")
    uom = Uom(code=code, name=name, decimals_allowed=decimals_allowed)
    session.add(uom)
    session.flush()
    return uom


def create_uom_conversion(
    session: Session, *, from_uom: str, to_uom: str, factor: Decimal | str, exact: bool = True
) -> UomConversion:
    """Exact conversions only — an approximate chain must never post stock."""
    if from_uom == to_uom:
        raise ValidationError("conversion must be between different uoms")
    value = Decimal(str(factor))
    if value <= 0:
        raise ValidationError("conversion factor must be positive")
    if not exact:
        raise ValidationError(
            "only exact conversions are allowed for stock posting",
            details={"from": from_uom, "to": to_uom, "factor": str(value)},
        )
    dup = session.execute(
        select(UomConversion).where(
            UomConversion.from_uom == from_uom, UomConversion.to_uom == to_uom
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"conversion {from_uom}->{to_uom} already exists")
    conv = UomConversion(from_uom=from_uom, to_uom=to_uom, factor=value, exact=True)
    session.add(conv)
    session.flush()
    return conv


def convert_qty(session: Session, *, qty: Decimal, from_uom: str, to_uom: str) -> Decimal:
    """Convert exactly, or raise. No silent rounding (D0007 / §4.1)."""
    if from_uom == to_uom:
        return qty
    direct = session.execute(
        select(UomConversion).where(
            UomConversion.from_uom == from_uom, UomConversion.to_uom == to_uom
        )
    ).scalar_one_or_none()
    if direct:
        return qty * direct.factor
    inverse = session.execute(
        select(UomConversion).where(
            UomConversion.from_uom == to_uom, UomConversion.to_uom == from_uom
        )
    ).scalar_one_or_none()
    if inverse:
        return qty / inverse.factor
    raise ValidationError(
        f"no exact conversion {from_uom}->{to_uom}",
        details={"from": from_uom, "to": to_uom},
    )


def create_packaging_spec(
    session: Session, *, product_id: int, code: str, qty_per: Decimal | str, uom: str
) -> PackagingSpec:
    if session.get(Product, product_id) is None:
        raise ValidationError(f"unknown product {product_id}")
    value = Decimal(str(qty_per))
    if value <= 0:
        raise ValidationError("qty_per must be positive")
    dup = session.execute(
        select(PackagingSpec).where(
            PackagingSpec.product_id == product_id, PackagingSpec.code == code
        )
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"packaging spec {code!r} already exists for product {product_id}")
    spec = PackagingSpec(product_id=product_id, code=code, qty_per=value, uom=uom)
    session.add(spec)
    session.flush()
    return spec


# ------------------------------------------------------------------ product
def create_product(
    session: Session,
    *,
    sku: str,
    name: str,
    uom: str = "EA",
    owner_id: int | None = None,
    batch_tracked: bool = False,
    serial_controlled: bool = False,
    decimals_allowed: bool = False,
    unit_net_weight_kg=None,
    unit_volume_l=None,
) -> Product:
    if session.execute(select(Product).where(Product.sku == sku)).scalar_one_or_none():
        raise ConflictError(f"product sku {sku!r} already exists")
    # A unit that does not exist as master data would make every later quantity ambiguous;
    # refuse with a business error instead of failing deep inside the identity resolution.
    if session.scalar(select(Uom).where(Uom.code == uom)) is None:
        raise ValidationError(f"unknown unit of measure {uom!r}")
    if serial_controlled and batch_tracked:
        raise ValidationError("serial-controlled products are tracked individually, not by batch")
    if serial_controlled and decimals_allowed:
        raise ValidationError("serial-controlled products cannot allow decimals")
    product = Product(
        sku=sku,
        name=name,
        uom=uom,
        owner_id=owner_id if owner_id is not None else default_owner(session).id,
        batch_tracked=batch_tracked,
        serial_controlled=serial_controlled,
        decimals_allowed=decimals_allowed,
        # Physical facts are what placement rules need; leaving them NULL means "unknown",
        # which is refused rather than guessed when a location has a limit.
        unit_net_weight_kg=None if unit_net_weight_kg is None
        else Decimal(str(unit_net_weight_kg)),
        unit_volume_l=None if unit_volume_l is None else Decimal(str(unit_volume_l)),
    )
    session.add(product)
    session.flush()
    return product


def create_lot(
    session: Session,
    *,
    product_id: int,
    code: str,
    expiry_date=None,
    manufactured_on=None,
    supplier_lot: str | None = None,
) -> Lot:
    if session.get(Product, product_id) is None:
        raise ValidationError(f"unknown product {product_id}")
    dup = session.execute(
        select(Lot).where(Lot.product_id == product_id, Lot.code == code)
    ).scalar_one_or_none()
    if dup:
        raise ConflictError(f"lot {code!r} already exists for product {product_id}")
    lot = Lot(
        product_id=product_id,
        code=code,
        expiry_date=expiry_date,
        manufactured_on=manufactured_on,
        supplier_lot=supplier_lot,
    )
    session.add(lot)
    session.flush()
    return lot


# ------------------------------------------------------------ deactivation
def activate(session: Session, entity) -> None:
    """Re-enable master data without resurrecting anything it changed.

    Stopping a row never deletes it, so re-enabling is the inverse operation on the same row:
    history keeps its reference either way. A child whose parent is still inactive is refused -
    activating a location under a retired zone would create an unusable hierarchy.
    """
    active = getattr(entity, "active", None)
    if active is None:
        raise ValidationError(f"{type(entity).__name__} has no active flag")
    if active:
        return
    for attribute in ("site_id", "warehouse_id", "zone_id"):
        parent_id = getattr(entity, attribute, None)
        if parent_id is None:
            continue
        model = {"site_id": "Site", "warehouse_id": "Warehouse",
                 "zone_id": "Zone"}.get(attribute)
        if model is None:
            continue
        from factoryflow.domain import masterdata as _md
        from factoryflow.domain.models import Warehouse as _Warehouse

        cls = _Warehouse if model == "Warehouse" else getattr(_md, model)
        parent = session.get(cls, parent_id)
        if parent is not None and getattr(parent, "active", True) is False:
            raise ValidationError(
                f"cannot activate {getattr(entity, 'code', entity)} while its parent "
                f"{getattr(parent, 'code', parent_id)} is inactive")
    entity.active = True
    session.flush()


def deactivate(session: Session, entity) -> None:
    """Mark an entity inactive. Never deletes: history must stay resolvable."""
    if not hasattr(entity, "active"):
        raise ValidationError(f"{type(entity).__name__} cannot be deactivated")
    entity.active = False
    session.flush()


def assert_referenced_entities_not_deleted(session: Session, model) -> None:
    """Guard used by callers before attempting a destructive operation."""
    raise ValidationError(
        f"{model.__name__} rows are never deleted; deactivate instead",
        details={"entity": model.__name__},
    )


def referenced_by_stock(session: Session, *, product_id: int) -> bool:
    """True when the product already participates in stock (identity/balance)."""
    has_identity = session.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.product_id == product_id).limit(1)
    ).scalar_one_or_none()
    return has_identity is not None


def location_has_stock(session: Session, *, location_id: int) -> bool:
    row = session.execute(
        select(StockBalance.id).where(
            StockBalance.location_id == location_id, StockBalance.on_hand != 0
        ).limit(1)
    ).scalar_one_or_none()
    return row is not None
