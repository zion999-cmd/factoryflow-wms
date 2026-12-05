"""P0005.2 — a packaging conversion must never move stock, and UoM stays authoritative."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.masterdata import PackagingSpec, UomConversion
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.services import masterdata_service, packaging_service
from factoryflow.errors import AppError

from test_p00052_masterdata_packaging import scene  # noqa: F401  (shared fixture)

D = Decimal


def test_repeated_conversions_do_not_drift(db, scene):
    """Ten package conversions of the same size leave every balance row identical."""
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code="BOX10", qty_per=D(10),
                                        uom=scene["product"].uom)
    db.commit()
    balances_before = db.scalars(select(StockBalance)).all()
    ledger_before = len(db.scalars(select(StockLedger)).all())

    totals = set()
    for _ in range(10):
        amount, uom = packaging_service.packaging_to_base(
            db, product_id=scene["product"].id, code=spec.code, packages=D(7))
        totals.add((amount, uom))
    db.commit()

    assert totals == {(D(70), scene["product"].uom)}
    assert len(db.scalars(select(StockBalance)).all()) == len(balances_before)
    assert len(db.scalars(select(StockLedger)).all()) == ledger_before


def test_conversion_round_trip_is_exact(db, scene):
    from uuid import uuid4

    unit = f"CS{uuid4().hex[:4].upper()}"
    masterdata_service.create_uom(db, code=unit, name="Case")
    packaging_service.create_conversion(db, from_uom=unit,
                                        to_uom=scene["product"].uom, factor=D(12))
    db.commit()
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code=f"SPEC-{unit}", qty_per=D(1), uom=unit)
    db.commit()
    base, _ = packaging_service.packaging_to_base(
        db, product_id=scene["product"].id, code=spec.code, packages=D(3))
    assert base == D(36)
    # Inverse conversion is the same fact, not a rounded approximation.
    back = masterdata_service.convert_qty(db, qty=base, from_uom=scene["product"].uom,
                                          to_uom=unit)
    assert back == D(3)


def test_negative_packages_are_refused(db, scene):
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code="BOXNEG", qty_per=D(5),
                                        uom=scene["product"].uom)
    db.commit()
    with pytest.raises(AppError):
        packaging_service.packaging_to_base(db, product_id=scene["product"].id,
                                            code=spec.code, packages=D(-1))
    db.rollback()


def test_unknown_spec_is_refused(db, scene):
    with pytest.raises(AppError) as refused:
        packaging_service.packaging_to_base(db, product_id=scene["product"].id,
                                            code="NO-SUCH-SPEC", packages=D(1))
    assert "unknown packaging spec" in str(
        getattr(refused.value, "internal_message", refused.value))
