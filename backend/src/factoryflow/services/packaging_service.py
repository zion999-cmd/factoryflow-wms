"""Packaging specs, unit conversion and lot/serial master data (P0005.2 §3.1 / §3.4).

Existing `PackagingSpec`, `UomConversion`, `Lot` and `Serial` models are kept as they are;
this module adds the maintenance surface the business needs (create, list, retire) and the
one conversion rule that matters: **stock always posts in the product's base unit**, and a
conversion that cannot be proven exact is refused rather than rounded.

Nothing here is a second measurement system: `convert_qty` and `create_uom_conversion` are
the existing service functions, re-used.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import Lot, PackagingSpec, Serial, UomConversion
from factoryflow.domain.models import Product
from factoryflow.services import masterdata_service

ZERO = Decimal(0)


def create_spec(
    session: Session, *, product_id: int, code: str, qty_per: Decimal | str, uom: str
) -> PackagingSpec:
    product = session.get(Product, product_id)
    if product is None:
        raise ValidationError(f"unknown product {product_id}")
    if not code or len(code) > 32:
        raise ValidationError("a packaging spec needs a code of at most 32 characters")
    # The spec's unit must be convertible to the product's base unit, otherwise a
    # conversion in the field would fail at the worst possible moment.
    if uom != product.uom:
        masterdata_service.convert_qty(session, qty=Decimal(1), from_uom=uom,
                                       to_uom=product.uom)
    return masterdata_service.create_packaging_spec(
        session, product_id=product_id, code=code, qty_per=qty_per, uom=uom
    )


def list_specs(session: Session, *, product_id: int | None = None) -> list[dict[str, Any]]:
    stmt = select(PackagingSpec).order_by(PackagingSpec.product_id, PackagingSpec.code)
    if product_id is not None:
        stmt = stmt.where(PackagingSpec.product_id == product_id)
    return [
        {
            "id": row.id,
            "product_id": row.product_id,
            "code": row.code,
            "qty_per": str(row.qty_per),
            "uom": row.uom,
            "active": row.active,
        }
        for row in session.scalars(stmt).all()
    ]


def retire_spec(session: Session, *, code: str, product_id: int) -> PackagingSpec:
    spec = _spec(session, code=code, product_id=product_id)
    if not spec.active:
        return spec
    spec.active = False
    session.flush()
    return spec


def packaging_to_base(
    session: Session, *, product_id: int, code: str, packages: Decimal | str
) -> tuple[Decimal, str]:
    """How much base-unit stock a number of packages is.

    Refused for a retired spec (new business use stops) and for anything that does not
    convert exactly.
    """
    spec = _spec(session, code=code, product_id=product_id)
    if not spec.active:
        raise ValidationError(f"packaging spec {code!r} of product {product_id} is retired")
    product = session.get(Product, product_id)
    if product is None:
        raise ValidationError(f"unknown product {product_id}")
    count = Decimal(str(packages))
    if count < 0:
        raise ValidationError("packages cannot be negative")
    amount = count * Decimal(spec.qty_per)
    if spec.uom == product.uom:
        return amount, product.uom
    # Otherwise the spec's unit must convert exactly into the base unit.
    return masterdata_service.convert_qty(
        session, qty=amount, from_uom=spec.uom, to_uom=product.uom
    ), product.uom


def create_conversion(
    session: Session, *, from_uom: str, to_uom: str, factor: Decimal | str
) -> UomConversion:
    return masterdata_service.create_uom_conversion(
        session, from_uom=from_uom, to_uom=to_uom, factor=factor, exact=True
    )


def list_conversions(session: Session) -> list[dict[str, Any]]:
    return [
        {
            "from_uom": row.from_uom,
            "to_uom": row.to_uom,
            "factor": str(row.factor),
            "exact": row.exact,
            "active": row.active,
        }
        for row in session.scalars(
            select(UomConversion).order_by(UomConversion.from_uom, UomConversion.to_uom)
        ).all()
    ]


def register_lot(
    session: Session,
    *,
    product_id: int,
    code: str,
    expiry_date=None,
    manufactured_on=None,
    supplier_lot: str | None = None,
) -> Lot:
    product = session.get(Product, product_id)
    if product is None:
        raise ValidationError(f"unknown product {product_id}")
    if not getattr(product, "batch_tracked", True):
        raise ValidationError(f"product {product.sku} is not batch tracked")
    from factoryflow.services.shelf_life import validate_dates
    validate_dates(manufactured_on, expiry_date)
    existing = session.scalar(
        select(Lot).where(Lot.product_id == product_id, Lot.code == code)
    )
    if existing is not None:
        raise ConflictError(f"lot {code!r} already exists for product {product_id}")
    lot = Lot(product_id=product_id, code=code, expiry_date=expiry_date,
              manufactured_on=manufactured_on, supplier_lot=supplier_lot)
    session.add(lot)
    session.flush()
    return lot


def register_serial(session: Session, *, product_id: int, serial_no: str) -> Serial:
    product = session.get(Product, product_id)
    if product is None:
        raise ValidationError(f"unknown product {product_id}")
    if not getattr(product, "serial_controlled", False):
        raise ValidationError(f"product {product.sku} is not serial controlled")
    existing = session.scalar(
        select(Serial).where(Serial.product_id == product_id, Serial.serial_no == serial_no)
    )
    if existing is not None:
        raise ConflictError(f"serial {serial_no!r} already exists for product {product_id}")
    serial = Serial(product_id=product_id, serial_no=serial_no)
    session.add(serial)
    session.flush()
    return serial


def list_lots(session: Session, *, product_id: int | None = None, scope=None) -> list[dict[str, Any]]:
    stmt = select(Lot).order_by(Lot.product_id, Lot.code)
    if scope is not None and not scope.is_global:
        stmt = stmt.where(Lot.product_id.in_(
            select(Product.id).where(Product.owner_id.in_(scope.owner_ids))))
    if product_id is not None:
        stmt = stmt.where(Lot.product_id == product_id)
    return [
        {"id": row.id, "product_id": row.product_id, "code": row.code,
         "supplier_lot": row.supplier_lot, "batch_blocked": row.batch_blocked,
         "manufactured_on": row.manufactured_on.isoformat() if row.manufactured_on else None,
         "expiry_date": None if row.expiry_date is None else row.expiry_date.isoformat(),
         "active": row.active}
        for row in session.scalars(stmt).all()
    ]


def _spec(session: Session, *, code: str, product_id: int) -> PackagingSpec:
    spec = session.scalar(
        select(PackagingSpec).where(
            PackagingSpec.product_id == product_id, PackagingSpec.code == code
        )
    )
    if spec is None:
        raise ValidationError(
            f"unknown packaging spec {code!r} for product {product_id}"
        )
    return spec
