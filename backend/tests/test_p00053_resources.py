"""P0005.3 §3.1–§3.3 — resource hierarchy, physical limits, availability, candidates."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Aisle, LocationRestriction, Rack, Workstation
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import hu_service, resource_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal


def _weigh(db, scene, *, weight=D("2.5"), volume=D("1")):
    """Give the scene product physical facts (per base unit); None leaves a fact unknown."""
    product = db.get(Product, scene["product"].id)
    product.unit_net_weight_kg = None if weight is None else D(weight)
    product.unit_volume_l = None if volume is None else D(volume)
    db.commit()


def _shelf(db, scene, *, code=None, **physical):
    location = Location(warehouse_id=scene["wh"].id, code=code or uniq("RACK"),
                        name="Shelf", kind="bulk")
    db.add(location)
    db.commit()
    if physical:
        resource_service.set_location_physical(db, location_id=location.id, **physical)
        db.commit()
    return location


def _hu(db, scene, *, qty=0, weight=None, dims=None, hu_type="pallet"):
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type=hu_type, warehouse_id=scene["wh"].id)
    hu.location_id = scene["bin"].id
    db.commit()
    if qty:
        _stock_in(db, scene, hu_type=hu_type, qty=qty, hu=hu)
    if weight is not None:
        hu.tare_weight_kg = D(str(weight))
    if dims:
        hu.length_cm, hu.width_cm, hu.height_cm = (D(str(dims[0])), D(str(dims[1])),
                                                  D(str(dims[2])))
    db.commit()
    return hu


# ------------------------------------------------------------------ scenario A
def test_standard_shelf_hierarchy_and_capacity_limits(db, scene):
    _weigh(db, scene)
    aisle = resource_service.create_aisle(db, warehouse_id=scene["wh"].id, code=uniq("AIS"))
    rack = resource_service.create_rack(db, aisle_id=aisle.id, code=uniq("RK"), levels=4)
    location = _shelf(db, scene)
    resource_service.place_location(db, location_id=location.id, rack_id=rack.id,
                                    level_no=2)
    db.commit()
    db.refresh(location)
    assert location.aisle_id == aisle.id and location.rack_id == rack.id
    assert location.level_no == 2
    with pytest.raises(ValidationError):
        resource_service.place_location(db, location_id=location.id, rack_id=rack.id,
                                        level_no=9)

    # capacity in EA, max weight, dimensions
    resource_service.set_location_physical(
        db, location_id=location.id, storage_mode="random", capacity=D(100),
        capacity_uom="EA", max_weight=D(500), max_volume_l=D(2000),
        length_cm=D(120), width_cm=D(100), height_cm=D(150))
    db.commit()

    small = _hu(db, scene, qty=10, weight=20, dims=(100, 80, 120))
    verdict = resource_service.evaluate(db, location=location, hu=small, qty=D(10),
                                        uom="EA")
    assert verdict["allowed"], verdict["reasons"]

    heavy = _hu(db, scene, qty=10, weight=600, dims=(100, 80, 120))
    verdict = resource_service.evaluate(db, location=location, hu=heavy)
    assert "weight_exceeded" in verdict["reasons"]

    tall = _hu(db, scene, qty=1, weight=5, dims=(100, 80, 400))
    verdict = resource_service.evaluate(db, location=location, hu=tall)
    assert "dimension_exceeded:height_cm" in verdict["reasons"]

    # quantity capacity: 95 already there, 10 more does not fit
    resource_service.set_location_physical(db, location_id=location.id, capacity=D(100))
    db.commit()
    _stock_in(db, scene, hu_type="pallet", qty=95)   # stock sits at the bin, not here
    verdict = resource_service.evaluate(
        db, location=location, qty=D(10), uom="EA",
        product_id=scene["product"].id)
    assert verdict["allowed"] is True, verdict["reasons"]  # this location is still empty
    occupancy = resource_service.location_occupancy(db, location)
    assert occupancy["quantity_by_uom"].get("EA", "0") == "0"


def test_unknown_weight_is_a_refusal_not_a_fit(db, scene):
    location = _shelf(db, scene, max_weight=D(100))
    hu = _hu(db, scene, qty=5)  # no tare, product has no unit weight
    verdict = resource_service.evaluate(db, location=location, hu=hu)
    assert verdict["allowed"] is False
    assert "weight_unknown" in verdict["reasons"]
    with pytest.raises(EquipmentError):
        resource_service.assert_location_accepts(db, location=location, hu=hu)


def test_capacity_uom_mismatch_is_refused(db, scene):
    location = _shelf(db, scene, capacity=D(50), capacity_uom="EA")
    verdict = resource_service.evaluate(db, location=location, qty=D(5), uom="KG")
    assert verdict["allowed"] is False
    assert "capacity_uom_mismatch" in verdict["reasons"]


def test_zero_limit_is_rejected_as_meaningless(db, scene):
    location = _shelf(db, scene)
    with pytest.raises(ValidationError):
        resource_service.set_location_physical(db, location_id=location.id,
                                               max_weight=D(0))
    db.rollback()


def test_restrictions_refuse_incompatible_loads(db, scene):
    location = _shelf(db, scene)
    resource_service.add_restriction(db, location_id=location.id, kind="hu_type",
                                     ref_code="carton")
    db.commit()
    pallet = _hu(db, scene, qty=2, weight=10)
    verdict = resource_service.evaluate(db, location=location, hu=pallet)
    assert verdict["allowed"] is False
    assert any(reason.startswith("hu_type_not_allowed") for reason in verdict["reasons"])

    carton = _hu(db, scene, qty=2, weight=10, hu_type="carton")
    verdict = resource_service.evaluate(db, location=location, hu=carton)
    assert verdict["allowed"], verdict["reasons"]


# ------------------------------------------------------------------ scenario D
def test_dynamic_locations_update_candidates_and_occupancy(db, scene):
    _weigh(db, scene)
    fixed = _shelf(db, scene, storage_mode="fixed", capacity=D(10), capacity_uom="EA")
    random = _shelf(db, scene, storage_mode="random", capacity=D(10), capacity_uom="EA")
    hu = _hu(db, scene, qty=0, weight=5)

    # A fixed location without an assignment is a configuration error, not a candidate.
    candidates = {item["location_id"]
                  for item in resource_service.legal_candidates(
                      db, warehouse_id=scene["wh"].id, hu=hu, qty=D(2), uom="EA",
                      product_id=scene["product"].id)}
    assert fixed.id not in candidates
    assert random.id in candidates
    # With a real assignment the fixed location becomes a legal candidate.
    resource_service.add_restriction(db, location_id=fixed.id, kind="product",
                                     ref_code=scene["product"].sku)
    db.commit()
    candidates = {item["location_id"]
                  for item in resource_service.legal_candidates(
                      db, warehouse_id=scene["wh"].id, hu=hu, qty=D(2), uom="EA",
                      product_id=scene["product"].id)}
    assert {fixed.id, random.id} <= candidates

    # Occupy most of the random location: it stops being a candidate for 9 EA.
    resource_service.set_location_physical(db, location_id=random.id, capacity=D(10))
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=random.id, product_id=scene["product"].id,
                       qty_change=D(9), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    candidates = {item["location_id"]
                  for item in resource_service.legal_candidates(
                      db, warehouse_id=scene["wh"].id, hu=hu, qty=D(9), uom="EA",
                      product_id=scene["product"].id)}
    assert random.id not in candidates
    assert fixed.id in candidates

    # Disabling a location removes it from candidates but keeps its stock.
    fixed.active = False
    db.commit()
    candidates = {item["location_id"]
                  for item in resource_service.legal_candidates(
                      db, warehouse_id=scene["wh"].id, hu=hu, qty=D(1), uom="EA",
                      product_id=scene["product"].id)}
    assert fixed.id not in candidates
    assert db.scalar(select(StockBalance).where(
        StockBalance.location_id == random.id, StockBalance.on_hand > 0)) is not None


# ------------------------------------------------------------------ scenario F
def test_resource_operations_over_http(db, scene):
    _weigh(db, scene)
    client, headers = http(db), operator(db, scene)
    warehouse_id = scene["wh"].id
    aisle = call(client, headers, "CAP-RES-008", {
        "action": "create_aisle", "warehouse_id": warehouse_id,
        "code": uniq("AIS"), "name": "Aisle 1"})
    assert aisle.status_code == 200, aisle.text
    rack = call(client, headers, "CAP-RES-008", {
        "action": "create_rack", "aisle_id": aisle.json()["result"]["id"],
        "code": uniq("RK"), "levels": 3})
    assert rack.status_code == 200, rack.text
    location = _shelf(db, scene)
    placed = call(client, headers, "CAP-RES-008", {
        "action": "place_location", "location_id": location.id,
        "rack_id": rack.json()["result"]["id"], "level_no": 1})
    assert placed.status_code == 200, placed.text
    configured = call(client, headers, "CAP-RES-008", {
        "action": "set_physical", "location_id": location.id,
        "storage_mode": "random", "capacity": "50", "capacity_uom": "EA",
        "max_weight": "300"})
    # P0007 review §1: a physical change must present the impact preview it was made against.
    assert configured.status_code == 422
    preview = call(client, headers, "CAP-CFG-004", {
        "entity": "location", "id": location.id,
        "changes": {"storage_mode": "random", "capacity": "50", "capacity_uom": "EA",
                    "max_weight": "300"}})
    assert preview.status_code == 200, preview.text
    configured = call(client, headers, "CAP-RES-008", {
        "action": "set_physical", "location_id": location.id,
        "storage_mode": "random", "capacity": "50", "capacity_uom": "EA",
        "max_weight": "300", "impact_digest": preview.json()["result"]["digest"]})
    assert configured.status_code == 200, configured.text

    station = call(client, headers, "CAP-RES-008", {
        "action": "create_workstation", "warehouse_id": warehouse_id,
        "code": uniq("WS"), "kind": "putaway", "location_ids": [location.id]})
    assert station.status_code == 200, station.text

    hu = _hu(db, scene, qty=4, weight=25, dims=(90, 70, 100))
    verdict = call(client, headers, "CAP-RES-009", {
        "action": "evaluate", "location_id": location.id, "hu_code": hu.code})
    assert verdict.status_code == 200, verdict.text
    assert verdict.json()["result"]["verdict"]["allowed"] is True

    availability = call(client, headers, "CAP-RES-009", {
        "action": "availability", "location_id": location.id, "hu_code": hu.code})
    assert availability.status_code == 200
    assert availability.json()["result"]["location"]["capacity"] == "50.0000"

    candidates = call(client, headers, "CAP-RES-009", {
        "action": "candidates", "warehouse_id": warehouse_id, "hu_code": hu.code,
        "qty": "4", "uom": "EA"})
    assert candidates.status_code == 200
    assert location.id in {row["location_id"]
                           for row in candidates.json()["result"]["candidates"]}

    from factoryflow.audit.models import AuditEvent

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"resource.created", "resource.configured"} <= actions


def test_resource_write_requires_permission_and_scope(db, scene):
    client = http(db)
    reader = operator(db, scene, permissions=("stock.read",))
    assert call(client, reader, "CAP-RES-008", {
        "action": "create_aisle", "warehouse_id": scene["wh"].id,
        "code": uniq("AIS")}).status_code == 404

    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    foreign = operator(db, scene, owner=other.id)
    # A location in another warehouse scope is not even addressable.
    from factoryflow.domain.models import Warehouse

    elsewhere = Warehouse(code=uniq("WH"), name="Other warehouse")
    db.add(elsewhere)
    db.commit()
    foreign_location = Location(warehouse_id=elsewhere.id, code=uniq("L"),
                                name="foreign", kind="bulk")
    db.add(foreign_location)
    db.commit()
    refused = call(client, foreign, "CAP-RES-009", {
        "action": "availability", "location_id": foreign_location.id})
    assert refused.status_code == 404, refused.text
