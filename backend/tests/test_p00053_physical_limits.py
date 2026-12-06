"""P0005.3 second review — independent known/unknown states and load-time limits."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit, HuType
from factoryflow.domain.masterdata import StackPosition
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import (equipment_service, hu_service, resource_service,
                                  stack_service)

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in, _weigh  # noqa: F401  (helpers)
from test_p00053_resources import _shelf  # noqa: F401  (helper)
from test_p00053_stacking import _stack_area  # noqa: F401  (helper)

D = Decimal


def _hu_at_loc(db, scene, location, *, qty=1, tare=1, hu_type="pallet"):
    """An HU whose stock really sits at `location` (no stray balance elsewhere)."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type=hu_type, warehouse_id=scene["wh"].id)
    hu.location_id = location.id
    hu.tare_weight_kg = D(str(tare))
    db.commit()
    line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    return hu


def _hu(db, scene, *, qty=5, tare=10, hu_type="pallet", weight=None, volume=None):
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type=hu_type, warehouse_id=scene["wh"].id)
    hu.location_id = scene["bin"].id
    hu.tare_weight_kg = D(str(tare))
    db.commit()
    if qty:
        _stock_in(db, scene, hu_type=hu_type, qty=qty, hu=hu)
    return hu


# ------------------------------------------------ 1. known / unknown states
def test_weight_and_volume_unknown_are_independent(db, scene):
    product = db.get(Product, scene["product"].id)
    product.unit_net_weight_kg = D("2")   # weight known
    product.unit_volume_l = None          # volume unknown
    db.commit()
    hu = _hu(db, scene, qty=5, tare=5)
    physical = resource_service.hu_physical(db, hu)
    assert physical["weight_known"] is True
    assert D(physical["gross_weight_kg"]) == D(15)
    assert physical["volume_known"] is False
    assert physical["net_volume_l"] is None, "an unknown volume is never a partial sum"

    # The two constraints are judged separately.
    weighted = _shelf(db, scene, max_weight=D(100))
    assert resource_service.evaluate(db, location=weighted, hu=hu)["allowed"] is True
    volumetric = _shelf(db, scene, max_volume_l=D(100))
    verdict = resource_service.evaluate(db, location=volumetric, hu=hu)
    assert "volume_unknown" in verdict["reasons"]


def test_unknown_carrier_tare_makes_gross_unknown(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    carrier = equipment_service.register_carrier(db, code=uniq("PLT"),
                                                 carrier_type="pallet",
                                                 owner_id=scene["ox"].id)
    db.commit()
    hu = _hu(db, scene, qty=5, tare=5)
    equipment_service.bind_carrier(db, carrier_code=carrier.code, hu=hu)
    db.commit()
    physical = resource_service.hu_physical(db, hu)
    assert physical["weight_known"] is False, "a carrier cannot be assumed weightless"
    assert physical["gross_weight_kg"] is None

    location = _shelf(db, scene, max_weight=D(1000))
    verdict = resource_service.evaluate(db, location=location, hu=hu)
    assert verdict["allowed"] is False and "weight_unknown" in verdict["reasons"]

    # Declaring the carrier weight makes the same load provable.
    carrier.tare_weight_kg = D("25")
    db.commit()
    physical = resource_service.hu_physical(db, hu)
    assert physical["weight_known"] is True
    assert D(physical["gross_weight_kg"]) == D(5 * 2 + 5 + 25)


def test_unknown_nested_child_propagates(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    parent = _hu(db, scene, qty=2, tare=5)
    child = _hu(db, scene, qty=2, tare=5, hu_type="carton")
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()
    assert resource_service.hu_physical(db, parent)["weight_known"] is True

    # A child whose product volume is unknown makes the parent's volume unknown too.
    other = Product(sku=uniq("SKU"), name="Bulk", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=scene["bin"].id, product_id=other.id,
                       qty_change=D(1), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=child.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    physical = resource_service.hu_physical(db, parent)
    assert physical["weight_known"] is False
    assert physical["volume_known"] is False


def test_measurement_is_ignored_once_the_content_changed(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    hu = _hu(db, scene, qty=5, tare=5)
    hu.net_weight_kg = D(100)   # a measurement that does not match the goods
    db.commit()
    physical = resource_service.hu_physical(db, hu)
    assert physical["measurement_stale"] is True
    assert D(physical["gross_weight_kg"]) == D(5 * 2 + 5)

    hu.net_weight_digest = resource_service.content_digest(db, hu)
    db.commit()
    physical = resource_service.hu_physical(db, hu)
    assert physical["measurement_stale"] is False
    assert D(physical["gross_weight_kg"]) == D(100 + 5)


def test_rechecking_the_same_location_excludes_itself_consistently(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    location = _shelf(db, scene, storage_mode="random", capacity=D(10),
                      capacity_uom="EA", max_weight=D(100), max_volume_l=D(100))
    # Move the load properly: assigning a location without a posting would create the very
    # inconsistency the invariant checks exist to catch.
    hu = _hu_at_loc(db, scene, location, qty=4, tare=6)
    before = resource_service.location_occupancy(db, location)
    verdict = resource_service.evaluate(db, location=location, hu=hu,
                                        exclude_hu_id=hu.id)
    assert verdict["allowed"] is True
    assert D(verdict["facts"].get("occupied_qty", "0")) == D(0)
    with_self = resource_service.location_occupancy(db, location)
    assert D(with_self["quantity_by_uom"].get("EA", "0")) == D(
        before["quantity_by_uom"].get("EA", "0"))


def test_mixed_hu_cannot_bypass_a_product_restriction(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    other = Product(sku=uniq("SKU"), name="Other", uom="EA", owner_id=scene["ox"].id,
                    unit_net_weight_kg=D("1"), unit_volume_l=D("1"))
    db.add(other)
    db.commit()
    location = _shelf(db, scene, storage_mode="random")
    resource_service.add_restriction(db, location_id=location.id, kind="product",
                                     ref_code=scene["product"].sku)
    db.commit()

    hu = _hu(db, scene, qty=2, tare=5)
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=scene["bin"].id, product_id=other.id,
                       qty_change=D(1), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    verdict = resource_service.evaluate(db, location=location, hu=hu)
    assert verdict["allowed"] is False
    assert any(reason.startswith("product_not_allowed") for reason in verdict["reasons"])


# ------------------------------------------- 2. load / repack constraints
def test_load_is_refused_when_the_container_limit_is_exceeded(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    code = uniq("BIN")
    equipment_service.create_hu_type(db, code=code, mixing_policy="MIXED_PRODUCT",
                                     capacity_l=D("10"), max_weight_kg=D("50"))
    db.commit()
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type=code, warehouse_id=scene["wh"].id)
    hu.location_id = scene["bin"].id
    hu.tare_weight_kg = D("5")
    db.commit()
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(24), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.hu_id.is_(None),
        InventoryIdentity.product_id == scene["product"].id))
    hu_service.load(db, hu=hu, location_id=scene["bin"].id, identity_id=identity.id,
                    qty=D(4), command_ref=uniq("l"))
    db.commit()
    assert hu_service.content_total(db, hu) == D(4)

    # 20 EA = 40 kg / 20 l: the container allows 50 kg and 10 l, so volume/gross refuse.
    with pytest.raises(EquipmentError):
        hu_service.load(db, hu=hu, location_id=scene["bin"].id,
                        identity_id=identity.id, qty=D(20), command_ref=uniq("l2"))
    db.rollback()
    assert hu_service.content_total(db, hu) == D(4), "a refused load changes nothing"


def test_repack_into_a_tighter_container_is_refused(db, scene):
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    small = uniq("SM")
    equipment_service.create_hu_type(db, code=small, mixing_policy="MIXED_PRODUCT",
                                     capacity_l=D("5"))
    db.commit()
    loose = _stock_in(db, scene, hu_type="pallet", qty=10)
    from factoryflow.domain.models import InventoryIdentity

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.hu_id == loose.id))
    target = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                  hu_type=small, warehouse_id=scene["wh"].id)
    target.location_id = loose.location_id
    db.commit()
    with pytest.raises(EquipmentError):
        hu_service.repack(db, from_hu=loose, to_hu=target, identity_id=identity.id,
                          qty=D(10), command_ref=uniq("rp"))
    db.rollback()
    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, loose.id)) == D(10)
    assert hu_service.content_total(db, db.get(HandlingUnit, target.id)) == D(0)


# ------------------------------------------------- 3. bearing is per container
def test_lower_container_bearing_is_refused_even_when_the_stack_is_light(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    weak = uniq("WEAK")
    equipment_service.create_hu_type(db, code=weak, mixing_policy="MIXED_PRODUCT",
                                     max_bearing_weight_kg=D("20"))
    db.commit()
    location, stack = _stack_area(db, scene, layers=2, max_total=D("10000"))
    lower = _hu_at_loc(db, scene, location, qty=1, tare=1, hu_type=weak)
    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    db.commit()

    upper = _hu_at_loc(db, scene, location, qty=1, tare=30)   # 31 kg > 20 kg bearing
    with pytest.raises(EquipmentError) as refused:
        stack_service.place(db, hu=upper, location_id=location.id, layer_no=2)
    db.rollback()
    assert "bear" in refused.value.internal_message
    db.expire_all()
    assert db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == upper.id)) is None
    assert db.get(HandlingUnit, lower.id).location_id == location.id


def test_three_layers_use_the_whole_load_above(db, scene):
    """Adjacent-layer weight passes but the whole load above the base does not."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    base_type = uniq("BASE")
    equipment_service.create_hu_type(db, code=base_type, mixing_policy="MIXED_PRODUCT",
                                     max_bearing_weight_kg=D("25"))
    db.commit()
    location, stack = _stack_area(db, scene, layers=3, max_total=D("10000"))
    base = _hu_at_loc(db, scene, location, qty=1, tare=5, hu_type=base_type)   # 6 kg
    middle = _hu_at_loc(db, scene, location, qty=1, tare=2)                    # 3 kg
    stack_service.place(db, hu=base, location_id=location.id, layer_no=1)
    stack_service.place(db, hu=middle, location_id=location.id, layer_no=2)
    db.commit()

    # 24 kg on layer 3: the middle pallet (bearing 500) is fine, but the base bears
    # 3 + 25 = 28 kg > 25 kg even though the stack total (34 kg) is far below 10 000 kg.
    top = _hu_at_loc(db, scene, location, qty=1, tare=24)
    with pytest.raises(EquipmentError) as refused:
        stack_service.place(db, hu=top, location_id=location.id, layer_no=3)
    db.rollback()
    assert "bear" in refused.value.internal_message
    db.expire_all()
    assert db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == top.id)) is None
    # The same placement fits when the container really can bear it.
    stronger = db.scalar(select(HuType).where(HuType.code == base_type))
    stronger.max_bearing_weight_kg = D("60")
    db.commit()
    stack_service.place(db, hu=top, location_id=location.id, layer_no=3)
    db.commit()


# ------------------------------------------------------- carrier maintenance
def test_carrier_limits_are_maintained_through_the_api(db, scene):
    client, headers = http(db), operator(db, scene)
    code = uniq("PLT")
    created = call(client, headers, "CAP-HU-009", {
        "action": "register", "carrier_code": code, "carrier_type": "pallet",
        "tare_weight_kg": "20", "max_weight_kg": "800", "max_capacity_l": "1500"})
    assert created.status_code == 200, created.text
    db.expire_all()
    carrier = db.scalar(select(Carrier).where(Carrier.code == code))
    assert D(carrier.tare_weight_kg) == D(20)
    assert D(carrier.max_weight_kg) == D(800)
    assert D(carrier.max_capacity_l) == D(1500)
