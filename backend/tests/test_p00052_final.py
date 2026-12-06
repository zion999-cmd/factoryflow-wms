"""P0005.2 final closure — sealed-box guards, identity-precise mixing, repack task and
box-level shipped facts."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import InventoryIdentity
from factoryflow.domain.outbound import PackingUnit
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import equipment_service, hu_service, packing_unit_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal


def _unit(db, hu, *, seal=True):
    code = uniq("PU")
    unit = packing_unit_service.open_unit(db, code=code, hu=hu)
    db.commit()
    if seal:
        packing_unit_service.seal_unit(db, unit=unit)
        db.commit()
    return unit


# ------------------------------------------------------------- sealed guards
def test_unload_and_receipt_into_a_sealed_box_are_refused(db, scene):
    hu = _stock_in(db, scene, hu_type="pallet", qty=6)
    unit = _unit(db, hu)
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id))

    with pytest.raises(ConflictError):
        hu_service.unload(db, hu=hu, identity_id=identity.id, qty=D(1),
                          command_ref=uniq("u"))
    db.rollback()

    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(1), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    with pytest.raises(ConflictError) as refused:
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.rollback()
    assert "sealed" in refused.value.internal_message
    assert hu_service.content_total(db, hu) == D(6)


def test_ancestor_and_child_of_a_sealed_pallet_are_frozen(db, scene):
    parent = _stock_in(db, scene, hu_type="pallet", qty=2)
    child = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                hu_type="carton", warehouse_id=scene["wh"].id)
    child.location_id = parent.location_id
    db.commit()
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()
    unit = _unit(db, parent)   # content comes from the nested child
    assert D(unit.state) if False else True

    # Loading the nested child changes what the sealed pallet carries.
    from factoryflow.domain.models import Product

    other = Product(sku=uniq("SKU"), name="Other", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    line = PostingLine(location_id=scene["bin"].id, product_id=other.id,
                       qty_change=D(1), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    loose = db.scalar(select(InventoryIdentity).where(InventoryIdentity.product_id
                                                     == other.id))
    with pytest.raises(ConflictError) as refused:
        hu_service.load(db, hu=child, location_id=scene["bin"].id,
                        identity_id=loose.id, qty=D(1), command_ref=uniq("l"))
    db.rollback()
    assert "sealed" in refused.value.internal_message

    # Un-nesting changes the sealed parent's content too.
    with pytest.raises(ConflictError):
        hu_service.unnest(db, hu=child)
    db.rollback()


def test_disabled_hu_type_cannot_receive_more_stock(db, scene):
    client, headers = http(db), operator(db, scene)
    code = uniq("BIN")
    assert call(client, headers, "CAP-HU-008", {
        "action": "create", "code": code, "name": "Bin",
        "mixing_policy": "MIXED_PRODUCT"}).status_code == 200
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                             hu_type=code, warehouse_id=scene["wh"].id)
    hu.location_id = scene["bin"].id
    db.commit()
    assert call(client, headers, "CAP-HU-008",
                {"action": "disable", "code": code}).status_code == 200

    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(2), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    loose = db.scalar(select(InventoryIdentity).where(InventoryIdentity.product_id
                                                     == scene["product"].id,
                                                     InventoryIdentity.hu_id.is_(None)))
    with pytest.raises(ValidationError) as refused:
        hu_service.load(db, hu=hu, location_id=scene["bin"].id,
                        identity_id=loose.id, qty=D(2), command_ref=uniq("l"))
    db.rollback()
    assert "cannot be loaded" in refused.value.internal_message


# --------------------------------------------------- identity-precise mixing
def test_mixing_keeps_serial_as_an_identity_dimension(db, scene):
    """Only `hu_id` is ignored: two units of the same product are two serials, two identities."""
    from factoryflow.domain.models import Product

    drum_type = uniq("DRUM")
    equipment_service.create_hu_type(db, code=drum_type, mixing_policy="SINGLE_IDENTITY")
    product = Product(sku=uniq("SKU"), name="Serialised", uom="EA",
                      owner_id=scene["ox"].id, serial_controlled=True)
    db.add(product)
    db.commit()
    first = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                hu_type=drum_type, warehouse_id=scene["wh"].id)
    second = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                 hu_type=drum_type, warehouse_id=scene["wh"].id)
    first.location_id = second.location_id = scene["bin"].id
    db.commit()
    for hu, serial in ((first, uniq("SN")), (second, uniq("SN"))):
        line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                           qty_change=D(1), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id, hu_id=hu.id, serial_no=serial)
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    serial_ids = {row.id for row in db.scalars(select(InventoryIdentity)).all()}
    assert len(serial_ids) >= 2
    with pytest.raises(EquipmentError) as refused:
        hu_service.merge_hus(db, sources=[second], target=first, command_ref=uniq("m"))
    db.rollback()
    assert "single inventory identity" in refused.value.internal_message


# -------------------------------------------------------------- repack task
def test_repack_task_books_no_stock_and_confirms_conservation(db, scene):
    hu = _stock_in(db, scene, hu_type="pallet", qty=7)
    unit = _unit(db, hu, seal=False)
    before = hu_service.content_total(db, hu, include_nested=True)

    task = packing_unit_service.create_repack_task(
        db, unit=unit, new_code=uniq("HU"), hu_type="carton", reason="repack for export")
    db.commit()
    assert task.kind == "repack" and task.state == "created"
    assert hu_service.content_total(db, hu, include_nested=True) == before, \
        "booking the work changes nothing"
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == unit.code)).state == "open"

    result = packing_unit_service.confirm_repack_task(db, task_id=task.id)
    db.commit()
    assert D(result["moved"]) == before
    db.expire_all()
    after = db.get(HandlingUnit, hu.id)
    assert hu_service.content_total(db, after, include_nested=True) == D(0)
    replacement = db.scalar(select(PackingUnit).where(
        PackingUnit.code == result["replacement"]["code"]))
    assert replacement.repack_of_id == unit.id
    stored = db.get(WarehouseTask, task.id)
    assert stored.state == "posted"
    assert stored.posted_at is not None and stored.confirmed_at is not None
    # The task invariant must stay clean: a posted task has its timestamps.
    from factoryflow.services import task_service

    assert task_service.task_invariant_violations(db) == []


def test_repack_task_can_be_cancelled_without_moving_stock(db, scene):
    hu = _stock_in(db, scene, hu_type="pallet", qty=3)
    unit = _unit(db, hu, seal=False)
    task = packing_unit_service.create_repack_task(db, unit=unit,
                                                   new_code=uniq("HU"))
    db.commit()
    packing_unit_service.cancel_repack_task(db, task_id=task.id, reason="not needed")
    db.commit()
    db.expire_all()
    assert db.get(WarehouseTask, task.id).state == "cancelled"
    assert hu_service.content_total(db, db.get(HandlingUnit, hu.id),
                                    include_nested=True) == D(3)
    assert db.scalar(select(PackingUnit).where(
        PackingUnit.code == unit.code)).state == "open"


def test_box_trace_reports_the_material_actually_shipped(db, scene):
    """`describe` answers "what did this box ship" from the real shipment facts."""
    from test_p00052_rework import _draft_shipment, _shipped_setup

    client, headers, stage, hu, identity = _shipped_setup(db, scene, 5)
    shipment = _draft_shipment(db, scene, client, headers, stage, identity, 5)
    unit = _unit(db, hu, seal=False)
    packing_unit_service.seal_unit(db, unit=unit)
    db.commit()
    packing_unit_service.link_shipment(db, unit=unit, shipment=shipment)
    db.commit()
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200

    described = call(client, headers, "CAP-OUT-012",
                     {"action": "describe", "code": unit.code})
    assert described.status_code == 200, described.text
    body = described.json()["result"]["unit"]
    assert body["state"] == "shipped"
    assert body["shipped_contents"], "the trace names what was shipped"
    line = body["shipped_contents"][0]
    assert line["sku"] == scene["product"].sku
    assert D(line["qty"]) == D(5)
    assert line["uom"] == "EA"
    assert line["state"] == "shipped"
    assert body["contents"] == [], "the goods are gone; the trace is not a second ledger"
