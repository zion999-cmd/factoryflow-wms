"""P0005.2 — packaging conversion, UoM conversion and batch/serial master data."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.masterdata import Lot, PackagingSpec, Serial, UomConversion
from factoryflow.domain.models import InventoryIdentity, Product, StockBalance, StockLedger
from factoryflow.services import masterdata_service, packaging_service
from factoryflow.errors import AppError

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
PERMISSIONS = ("masterdata.write", "stock.read")


# --------------------------------------------------------------- packaging specs
def test_package_conversion_uses_the_base_unit(db, scene):
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code=uniq("BOX"), qty_per=D(12),
                                        uom=scene["product"].uom)
    db.commit()
    amount, uom = packaging_service.packaging_to_base(
        db, product_id=scene["product"].id, code=spec.code, packages=D(3))
    assert amount == D(36) and uom == scene["product"].uom
    # The spec itself is persisted with the base unit; no parallel unit system appears.
    row = db.scalar(select(PackagingSpec).where(PackagingSpec.id == spec.id))
    assert row.uom == scene["product"].uom and row.qty_per == D(12)


def test_conversion_across_units_requires_an_exact_factor(db, scene):
    base = scene["product"].uom
    with pytest.raises(AppError):
        packaging_service.create_spec(db, product_id=scene["product"].id,
                                      code=uniq("BOX"), qty_per=D(10), uom="CASE")
    db.rollback()
    # With the factor configured it is accepted and converts exactly.
    masterdata_service.create_uom(db, code="CASE", name="Case")
    packaging_service.create_conversion(db, from_uom="CASE", to_uom=base, factor=D(10))
    db.commit()
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                         code=uniq("BOX"), qty_per=D(2), uom="CASE")
    db.commit()
    amount, uom = packaging_service.packaging_to_base(
        db, product_id=scene["product"].id, code=spec.code, packages=D(2))
    assert amount == D(40) and uom == base


def test_retired_spec_stops_new_use_but_history_stays(db, scene):
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code=uniq("BOX"), qty_per=D(6),
                                        uom=scene["product"].uom)
    db.commit()
    packaging_service.retire_spec(db, code=spec.code, product_id=scene["product"].id)
    db.commit()
    with pytest.raises(AppError) as refused:
        packaging_service.packaging_to_base(db, product_id=scene["product"].id,
                                            code=spec.code, packages=D(1))
    assert "retired" in str(getattr(refused.value, "internal_message", refused.value))
    # The row itself is still there, unchanged except for the flag.
    row = db.scalar(select(PackagingSpec).where(PackagingSpec.id == spec.id))
    assert row is not None and row.active is False and row.qty_per == D(6)


def test_illegal_uom_conversions_are_refused(db, scene):
    with pytest.raises(AppError):
        masterdata_service.create_uom_conversion(db, from_uom="EA", to_uom="EA",
                                                 factor=D(1))
    db.rollback()
    with pytest.raises(AppError):
        masterdata_service.create_uom_conversion(db, from_uom="KG", to_uom="EA",
                                                 factor=D(0))
    db.rollback()
    with pytest.raises(AppError):
        masterdata_service.create_uom_conversion(db, from_uom="KG", to_uom="M",
                                                 factor=D("2.5"), exact=False)
    db.rollback()
    masterdata_service.create_uom_conversion(db, from_uom="KG", to_uom="G",
                                             factor=D(1000))
    db.commit()
    assert masterdata_service.convert_qty(db, qty=D(2), from_uom="KG",
                                          to_uom="G") == D(2000)
    with pytest.raises(AppError):
        masterdata_service.convert_qty(db, qty=D(1), from_uom="KG", to_uom="M")


# ---------------------------------------------------------------- lot and serial
def test_lot_and_serial_master_data(db, scene):
    tracked = Product(sku=uniq("SKU"), name="Batch", uom="EA", batch_tracked=True,
                      serial_controlled=False)
    serialised = Product(sku=uniq("SKU"), name="Serial", uom="EA", batch_tracked=False,
                         serial_controlled=True)
    plain = Product(sku=uniq("SKU"), name="Plain", uom="EA")
    db.add_all([tracked, serialised, plain])
    db.commit()

    lot = packaging_service.register_lot(db, product_id=tracked.id, code=uniq("LOT"),
                                         expiry_date=None, supplier_lot="SUP-1")
    db.commit()
    assert db.scalar(select(Lot).where(Lot.id == lot.id)) is not None
    with pytest.raises(AppError):
        packaging_service.register_lot(db, product_id=tracked.id, code=lot.code)
    db.rollback()
    with pytest.raises(AppError):
        packaging_service.register_lot(db, product_id=plain.id, code=uniq("LOT"))
    db.rollback()

    serial = packaging_service.register_serial(db, product_id=serialised.id,
                                              serial_no=uniq("SN"))
    db.commit()
    assert db.scalar(select(Serial).where(Serial.id == serial.id)) is not None
    with pytest.raises(AppError):
        packaging_service.register_serial(db, product_id=serialised.id,
                                          serial_no=serial.serial_no)
    db.rollback()
    with pytest.raises(AppError):
        packaging_service.register_serial(db, product_id=plain.id, serial_no=uniq("SN"))


def test_posting_still_uses_the_base_unit(db, scene):
    """A packaging conversion must never change how stock is booked."""
    before = len(db.scalars(select(StockLedger)).all())
    spec = packaging_service.create_spec(db, product_id=scene["product"].id,
                                        code=uniq("BOX"), qty_per=D(10),
                                        uom=scene["product"].uom)
    db.commit()
    amount, uom = packaging_service.packaging_to_base(
        db, product_id=scene["product"].id, code=spec.code, packages=D(2))
    db.commit()
    assert amount == D(20) and uom == "EA"
    # Converting is a read: no ledger row, no balance row appears.
    assert len(db.scalars(select(StockLedger)).all()) == before
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))
    assert identity is None or identity.uom == "EA"


# ------------------------------------------------------------------ HTTP layer
def test_masterdata_operations_over_http(db, scene):
    client = http(db)
    headers = operator(db, scene, permissions=PERMISSIONS)
    code = uniq("BOX")

    created = call(client, headers, "CAP-MD-009", {
        "action": "create", "product_id": scene["product"].id, "code": code,
        "qty_per": "12", "uom": scene["product"].uom})
    assert created.status_code == 200, created.text
    assert db.scalar(select(PackagingSpec).where(
        PackagingSpec.product_id == scene["product"].id,
        PackagingSpec.code == code)) is not None

    converted = call(client, headers, "CAP-MD-009", {
        "action": "convert", "product_id": scene["product"].id, "code": code,
        "packages": "3"})
    assert converted.status_code == 200, converted.text
    assert D(converted.json()["result"]["amount"]) == D(36)

    listed = call(client, headers, "CAP-MD-009",
                  {"action": "list", "product_id": scene["product"].id})
    assert listed.status_code == 200
    assert code in {item["code"] for item in listed.json()["result"]["specs"]}

    retired = call(client, headers, "CAP-MD-009", {
        "action": "retire", "product_id": scene["product"].id, "code": code})
    assert retired.status_code == 200
    refused = call(client, headers, "CAP-MD-009", {
        "action": "convert", "product_id": scene["product"].id, "code": code,
        "packages": "1"})
    assert refused.status_code in (400, 422), refused.text

    masterdata_service.create_uom(db, code=uniq("U"), name="U")
    db.commit()
    conversion = call(client, headers, "CAP-MD-010", {
        "action": "create", "from_uom": "EA", "to_uom": "DZ", "factor": "12"})
    # DZ must exist as a UoM; otherwise the conversion is refused (exactness needs both).
    assert conversion.status_code in (200, 400, 422), conversion.text

    from factoryflow.audit.models import AuditEvent

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"packaging_spec.created", "packaging_spec.retired",
            "packaging_spec.converted"} <= actions


def test_masterdata_write_requires_permission(db, scene):
    client = http(db)
    reader = operator(db, scene, permissions=("stock.read",))
    assert call(client, reader, "CAP-MD-009", {"action": "list"}).status_code == 404
    assert call(client, reader, "CAP-MD-011", {"action": "list_lots"}).status_code == 404


def test_warehouse_structure_and_product_over_http(db, scene):
    """Site → warehouse → zone → location → product, all through the standard API."""
    client = http(db)
    headers = operator(db, scene, permissions=("masterdata.write", "stock.read"))
    suffix = uniq("Z")

    site = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "site", "code": f"S-{suffix}", "name": "Plant"})
    assert site.status_code == 200, site.text
    site_id = site.json()["result"]["id"]

    warehouse = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "warehouse", "code": f"W-{suffix}",
        "name": "Warehouse", "site_id": site_id})
    assert warehouse.status_code == 200, warehouse.text
    warehouse_id = warehouse.json()["result"]["id"]

    # Zones and locations live inside the caller's warehouse scope; the new warehouse is
    # therefore created but not used for stock-bearing structure here.
    foreign_zone = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "zone", "warehouse_id": warehouse_id,
        "code": f"Z-{suffix}", "name": "Bulk", "kind": "bulk"})
    assert foreign_zone.status_code in (403, 404), foreign_zone.text

    # A product may only reference a unit that really exists, so the unit is created here
    # rather than assumed to exist from another test's side effects.
    unit_code = f"U-{suffix}"
    unit = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "uom", "code": unit_code, "name": "Piece"})
    assert unit.status_code == 200, unit.text

    zone = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "zone", "warehouse_id": scene["wh"].id,
        "code": f"Z-{suffix}", "name": "Bulk", "kind": "bulk"})
    assert zone.status_code == 200, zone.text

    location = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "location", "warehouse_id": scene["wh"].id,
        "zone_id": zone.json()["result"]["id"], "code": f"L-{suffix}", "name": "Bin",
        "kind": "bulk", "capacity": "100", "capacity_uom": unit_code})
    assert location.status_code == 200, location.text

    listed = call(client, headers, "CAP-MD-012", {"action": "list",
                                                 "entity": "location"})
    assert listed.status_code == 200
    assert f"L-{suffix}" in {row["code"] for row in listed.json()["result"]["rows"]}

    duplicate = call(client, headers, "CAP-MD-012", {
        "action": "create", "entity": "zone", "warehouse_id": scene["wh"].id,
        "code": f"Z-{suffix}", "name": "again"})
    assert duplicate.status_code in (400, 409, 422), duplicate.text

    product = call(client, headers, "CAP-MD-013", {
        "action": "create", "sku": f"SKU-{suffix}", "name": "Widget", "uom": unit_code})
    assert product.status_code == 200, product.text
    product_id = product.json()["result"]["product"]["id"]

    no_stock = call(client, headers, "CAP-MD-013", {
        "action": "set_flags", "product_id": product_id, "batch_tracked": True})
    assert no_stock.status_code == 200, no_stock.text

    disabled = call(client, headers, "CAP-MD-013", {"action": "disable",
                                                    "product_id": product_id})
    assert disabled.status_code == 200
    assert disabled.json()["result"]["product"]["active"] is False

    from factoryflow.audit.models import AuditEvent

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"masterdata.created", "product.created", "product.flags_changed",
            "product.disabled"} <= actions


def test_tracking_flags_are_frozen_once_the_product_has_stock(db, scene):
    client = http(db)
    headers = operator(db, scene, permissions=("masterdata.write", "stock.read"))
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    product = scene["product"]
    lines = [PostingLine(location_id=scene["bin"].id,
                         product_id=product.id, qty_change=D(5), uom="EA",
                         movement_type="receipt", owner_id=scene["ox"].id)]
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash(lines),
         lines=lines)
    db.commit()
    refused = call(client, headers, "CAP-MD-013", {
        "action": "set_flags", "product_id": product.id, "batch_tracked": True})
    assert refused.status_code in (400, 422), refused.text
    assert "frozen" in refused.text
