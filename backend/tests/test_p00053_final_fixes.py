"""P0005.3 final fixes — occupancy propagation, nested exclusion and the full load chain."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import StackPosition
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.errors import EquipmentError
from factoryflow.services import equipment_service, hu_service, resource_service, stack_service

from test_p00051_capability_http_matrix import scene  # noqa: F401  (fixture)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00053_stacking import _stack_area  # noqa: F401  (helper)

D = Decimal


def _nested_types(db, *, prefix):
    """Three custom container types that are explicitly allowed to nest in each other."""
    codes = [f"{prefix}{index}" for index in (1, 2, 3)]
    # Innermost holds nothing; each outer one holds exactly the next level.
    equipment_service.create_hu_type(db, code=codes[2], mixing_policy="MIXED_PRODUCT",
                                     can_hold=[])
    equipment_service.create_hu_type(db, code=codes[1], mixing_policy="MIXED_PRODUCT",
                                     can_hold=[codes[2]])
    equipment_service.create_hu_type(db, code=codes[0], mixing_policy="MIXED_PRODUCT",
                                     can_hold=[codes[1]])
    db.commit()
    return codes


def _hu_at(db, scene, location, *, qty=2, tare=2, hu_type="pallet"):
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    hu = hu_service.create_hu(db, code=f"HU{__import__('uuid').uuid4().hex[:8]}",
                              owner_id=scene["ox"].id, hu_type=hu_type,
                              warehouse_id=scene["wh"].id)
    hu.location_id = location.id
    hu.tare_weight_kg = D(str(tare))
    db.commit()
    if qty:
        line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id, hu_id=hu.id)
        post(db, command_ref=f"rcv-{__import__('uuid').uuid4().hex[:8]}",
             payload_hash=compute_payload_hash([line]), lines=[line])
    db.commit()
    return hu


# ------------------------------------------- 1. occupancy propagation
def test_existing_unknown_volume_refuses_a_new_load(db, scene):
    _weigh(db, scene, weight=D("1"), volume=None)   # volume unknown
    location = _shelf(db, scene, storage_mode="random", max_volume_l=D("100"))
    sitting = _hu_at(db, scene, location, qty=3, tare=1)
    occupancy = resource_service.location_occupancy(db, location)
    assert occupancy["volume_known"] is False
    assert occupancy["occupied_volume_l"] is None, "unknown is not zero"

    newcomer = _hu_at(db, scene, location, qty=1, tare=1)
    verdict = resource_service.evaluate(db, location=location, hu=newcomer)
    assert verdict["allowed"] is False
    assert "volume_unknown" in verdict["reasons"]
    with pytest.raises(EquipmentError):
        resource_service.assert_location_accepts(db, location=location, hu=newcomer)
    db.rollback()
    assert db.get(HandlingUnit, sitting.id).location_id == location.id


def test_full_nested_subtree_is_excluded_from_occupancy(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    location = _shelf(db, scene, storage_mode="random", capacity=D("100"),
                      capacity_uom="EA", max_weight=D("1000"))
    outer, middle, inner = _nested_types(db, prefix="NST")
    root = _hu_at(db, scene, location, qty=0, tare=1, hu_type=outer)
    child = _hu_at(db, scene, location, qty=0, tare=1, hu_type=middle)
    grandchild = _hu_at(db, scene, location, qty=0, tare=1, hu_type=inner)
    hu_service.nest(db, hu=child, parent=root)
    hu_service.nest(db, hu=grandchild, parent=child)
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                       qty_change=D(10), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=grandchild.id)
    post(db, command_ref="occ-nested", payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()

    full = resource_service.location_occupancy(db, location)
    assert D(full["quantity_by_uom"]["EA"]) == D(10)
    excluded = resource_service.location_occupancy(db, location, exclude_hu_id=root.id)
    assert excluded["quantity_by_uom"].get("EA", "0") == "0"
    assert D(excluded["occupied_weight_kg"]) == D(0)
    assert D(excluded["occupied_volume_l"]) == D(0)
    # Excluding the middle container drops the grandchild with it.
    middle = resource_service.location_occupancy(db, location, exclude_hu_id=child.id)
    assert middle["quantity_by_uom"].get("EA", "0") == "0"


# -------------------------------- 2. load chain: ancestors, layer, relief
def test_loading_a_child_beyond_its_ancestor_is_refused(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("10"))
    parent_type = f"PB{__import__('uuid').uuid4().hex[:6]}"
    inner_type = f"IB{__import__('uuid').uuid4().hex[:6]}"
    equipment_service.create_hu_type(db, code=inner_type, mixing_policy="MIXED_PRODUCT",
                                     can_hold=[])
    equipment_service.create_hu_type(db, code=parent_type,
                                     mixing_policy="MIXED_PRODUCT",
                                     capacity_l=D("50"), can_hold=[inner_type])
    db.commit()
    location = _shelf(db, scene, storage_mode="random")
    parent = _hu_at(db, scene, location, qty=0, tare=1, hu_type=parent_type)
    child = _hu_at(db, scene, location, qty=0, tare=1, hu_type=inner_type)
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()

    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                       qty_change=D(20), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref="chain-seed", payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.hu_id.is_(None),
        InventoryIdentity.product_id == scene["product"].id))
    # 10 EA × 10 l = 100 l in a 50 l parent: the *ancestor* refuses.
    with pytest.raises(EquipmentError):
        hu_service.load(db, hu=child, location_id=location.id,
                        identity_id=identity.id, qty=D(10), command_ref="chain-load")
    db.rollback()
    assert hu_service.content_total(db, child) == D(0)
    assert hu_service.content_total(db, parent) == D(0)


def test_nest_is_refused_when_the_parent_container_is_too_small(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("10"))
    tight = f"T{__import__('uuid').uuid4().hex[:6]}"
    equipment_service.create_hu_type(db, code=tight, mixing_policy="MIXED_PRODUCT",
                                     capacity_l=D("20"), can_hold=[])
    db.commit()
    location = _shelf(db, scene, storage_mode="random")
    inner = f"I{__import__('uuid').uuid4().hex[:6]}"
    equipment_service.create_hu_type(db, code=inner, mixing_policy="MIXED_PRODUCT",
                                     can_hold=[])
    db.commit()
    parent = _hu_at(db, scene, location, qty=0, tare=1, hu_type=tight)
    child = _hu_at(db, scene, location, qty=5, tare=1, hu_type=inner)  # 50 l
    with pytest.raises(EquipmentError):
        hu_service.nest(db, hu=child, parent=parent)
    db.rollback()
    db.expire_all()
    assert db.get(HandlingUnit, child.id).parent_hu_id is None
    assert hu_service.content_total(db, child) == D(5)


def test_loading_beyond_the_stack_layer_limit_is_refused(db, scene):
    _weigh(db, scene, weight=D("5"), volume=D("1"))
    location, stack = _stack_area(db, scene, layers=1, layer_limit=D("30"))
    hu_type = db.scalar(select(HuType).where(HuType.code == "pallet"))
    hu_type.max_bearing_weight_kg = D("500")
    db.commit()
    hu = _hu_at(db, scene, location, qty=2, tare=0)   # 10 kg
    stack_service.place(db, hu=hu, location_id=location.id, layer_no=1)
    db.commit()

    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                       qty_change=D(10), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref="layer-seed", payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.hu_id.is_(None),
        InventoryIdentity.product_id == scene["product"].id))
    # 2 + 10 EA × 5 kg = 60 kg on a 30 kg layer: refused at load time.
    with pytest.raises(EquipmentError):
        hu_service.load(db, hu=hu, location_id=location.id,
                        identity_id=identity.id, qty=D(6), command_ref="layer-load")
    db.rollback()
    assert hu_service.content_total(db, hu) == D(2)


def test_reducing_a_load_still_works_when_already_over_a_limit(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    # A dedicated type, so the over-limit configuration cannot leak into other tests.
    tight = f"RL{__import__('uuid').uuid4().hex[:6]}"
    equipment_service.create_hu_type(db, code=tight, mixing_policy="MIXED_PRODUCT",
                                     capacity_l=D("2"))
    db.commit()
    location = _shelf(db, scene, storage_mode="random")
    hu = _hu_at(db, scene, location, qty=10, tare=1, hu_type=tight)
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id))

    # Recovery must remain possible: unloading is allowed even though the HU is over limit.
    hu_service.unload(db, hu=hu, identity_id=identity.id, qty=D(2),
                      command_ref="relief-1")
    db.commit()
    assert hu_service.content_total(db, hu) == D(8)


# --------------------------------------- 3. posting keeps position consistent
def test_posting_keeps_position_and_stack_consistent(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    source, source_stack = _stack_area(db, scene, layers=1)
    target, target_stack = _stack_area(db, scene, layers=1)
    hu = _hu_at(db, scene, source, qty=3, tare=1)
    stack_service.place(db, hu=hu, location_id=source.id, layer_no=1)
    db.commit()

    try:
        hu_service.move(db, hu=hu, to_location_id=target.id, command_ref="pos-move")
    except Exception as exc:  # pragma: no cover - diagnostic
        from factoryflow.services import resource_service as _rs
        print("MOVE REFUSED:", getattr(exc, "internal_message", exc))
        print("EVAL:", _rs.evaluate(db, location=target, hu=hu))
        raise
    db.commit()
    db.expire_all()
    content_locations = {row.location_id for row in db.execute(
        select(StockBalance.location_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.hu_id == hu.id, StockBalance.on_hand > 0)).all()}
    assert content_locations == {target.id}
    assert db.get(HandlingUnit, hu.id).location_id == target.id
    assert db.scalar(select(StackPosition).where(
        StackPosition.stack_id == source_stack.id,
        StackPosition.occupied_by_hu_id == hu.id)) is None
    position = db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == hu.id))
    assert position is not None and position.stack_id == target_stack.id
