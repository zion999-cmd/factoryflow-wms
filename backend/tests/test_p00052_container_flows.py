"""P0005.2 §3.6 — pallet and non-standard container flows, end to end.

Every step is a business entry point: receiving goes through the inbound capabilities,
putaway through the putaway capability, the container is a registered HU type used by
`hu_service.create_hu`, the carrier is attached by `CAP-HU-009`, stock is loaded by
`hu_service.load` (conserving), the container is moved by `hu_service.move`, and shipping
goes through `CAP-OUT-005`. Nothing here mutates a type field to simulate a container.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import Carrier, HandlingUnit
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.errors import ValidationError
from factoryflow.services import equipment_service, hu_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00051_http_outbound import _stage  # noqa: F401  (fixture)

D = Decimal


def _weigh(db, scene, *, weight="2", volume="1"):
    """Give the scene product physical facts so container limits can be evaluated."""
    from decimal import Decimal as _D

    product = db.scalar(select(__import__("factoryflow.domain.models",
                                          fromlist=["Product"]).Product).where(
        __import__("factoryflow.domain.models", fromlist=["Product"]).Product.id
        == scene["product"].id))
    product.unit_net_weight_kg = _D(str(weight))
    product.unit_volume_l = _D(str(volume))
    db.commit()


def _received_at_bin(db, client, headers, scene, qty):
    """Receive → putaway to a bin through the standard capabilities."""
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id,
                   "expected_qty": str(qty)}]}).json()["result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                        "qty": str(qty), "command_ref": uniq("arr")})
    from factoryflow.domain.task import TaskLine

    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0][
                       "task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                          "to_location_id": scene["bin"].id})
    assert call(client, headers, "CAP-PA-005",
                {"task_id": task_id}).status_code == 200
    db.expire_all()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))


def _stock_in(db, scene, *, hu_type, qty, hu=None):
    """Any HU with stock, for tests that exercise one behaviour rather than the flow."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    container = hu or hu_service.create_hu(
        db, code=uniq("HU"), owner_id=scene["ox"].id, hu_type=hu_type,
        warehouse_id=scene["wh"].id)
    db.commit()
    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=container.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    container.location_id = scene["bin"].id
    db.commit()
    assert hu_service.content_total(db, container, include_nested=True) == D(qty)
    return container


def _total(db) -> Decimal:
    from sqlalchemy import func

    return D(db.scalar(select(func.coalesce(func.sum(StockBalance.on_hand), 0))) or 0)


def _second_location(db, scene):
    from factoryflow.domain.models import Location

    location = Location(warehouse_id=scene["wh"].id, code=uniq("B2"), name="Bin 2",
                        kind="bulk")
    db.add(location)
    db.commit()
    return location


def test_ibc_container_completes_the_whole_warehouse_flow(db, scene):
    """IBC: receive → load → bind carrier → move → pick → pack → ship → carrier departed."""
    _weigh(db, scene)
    client, headers = http(db), operator(db, scene)

    type_code = uniq("IBC")
    created = call(client, headers, "CAP-HU-008", {
        "action": "create", "code": type_code, "name": "IBC 1000L",
        "mixing_policy": "MIXED_PRODUCT", "capacity_l": "1000",
        "allowed_carrier_types": ["ibc"]})
    assert created.status_code == 200, created.text

    carrier_code = uniq("IBCU")
    registered = call(client, headers, "CAP-HU-009", {
        "action": "register", "carrier_code": carrier_code, "carrier_type": "ibc",
        "model": "IBC-1000"})
    assert registered.status_code == 200, registered.text

    identity = _received_at_bin(db, client, headers, scene, 40)
    container = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                    hu_type=type_code, warehouse_id=scene["wh"].id)
    container.location_id = scene["bin"].id
    db.commit()
    hu_service.load(db, hu=container, location_id=scene["bin"].id,
                    identity_id=identity.id, qty=D(40), command_ref=uniq("load"))
    db.commit()
    assert hu_service.content_total(db, container) == D(40)

    bound = call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code, "hu_code": container.code})
    assert bound.status_code == 200, bound.text
    db.expire_all()
    assert db.scalar(select(Carrier).where(
        Carrier.code == carrier_code)).current_hu_id == container.id

    total_before = _total(db)
    second = _second_location(db, scene)
    hu_service.move(db, hu=container, to_location_id=second.id,
                    command_ref=uniq("mv"), actor="test")
    db.commit()
    db.expire_all()
    assert _total(db) == total_before, "moving the container conserves the stock"
    assert db.get(HandlingUnit, container.id).location_id == second.id
    assert db.scalar(select(Carrier).where(
        Carrier.code == carrier_code)).current_hu_id == container.id

    # Outbound: allocate, reserve, pick to the stage, pack the container, ship it.
    stage = _stage(db, scene)
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "40"}]})
    order_id = order.json()["result"]["order_id"]
    assert call(client, headers, "CAP-OUT-002", {"order_id": order_id,
                                                "command_ref": uniq("a")}).status_code == 200
    assert call(client, headers, "CAP-OUT-003", {"order_id": order_id,
                                                "command_ref": uniq("r")}).status_code == 200
    from factoryflow.domain.task import TaskLine
    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                            staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "picker"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    call(client, headers, "CAP-OUT-004", {"task_id": pick.id, "line_no": line_no})
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200
    db.expire_all()

    unit_code = uniq("PU")
    opened = call(client, headers, "CAP-OUT-012",
                  {"action": "open", "code": unit_code, "hu_id": container.id})
    assert opened.status_code == 200, opened.text
    sealed = call(client, headers, "CAP-OUT-012", {"action": "seal", "code": unit_code})
    assert sealed.status_code == 200, sealed.text
    assert D(sealed.json()["result"]["content"]) == D(40)

    view = call(client, headers, "CAP-OUT-009",
                {"order_id": order_id}).json()["result"]["order"]
    binding = view["lines"][0]["bindings"][0]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(40)}], actor="test")
    db.commit()
    linked = call(client, headers, "CAP-OUT-012", {
        "action": "link_shipment", "code": unit_code, "shipment_id": shipment.id})
    assert linked.status_code == 200, linked.text

    shipped = call(client, headers, "CAP-OUT-005", {"shipment_id": shipment.id})
    assert shipped.status_code == 200, shipped.text

    db.expire_all()
    assert hu_service.content_total(db, db.get(HandlingUnit, container.id),
                                    include_nested=True) == D(0)
    carrier = db.scalar(select(Carrier).where(Carrier.code == carrier_code))
    assert carrier.carrier_status == "departed", \
        "the IBC left the warehouse with its goods"
    recovered = call(client, headers, "CAP-HU-009",
                     {"action": "recover", "carrier_code": carrier_code})
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["result"]["carrier"]["carrier_status"] == "available"


def test_pallet_flow_releases_the_carrier_as_departed(db, scene):
    _weigh(db, scene)
    client, headers = http(db), operator(db, scene)
    pallet = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                 hu_type="pallet", warehouse_id=scene["wh"].id)
    pallet.location_id = scene["bin"].id
    db.commit()
    identity = _received_at_bin(db, client, headers, scene, 12)
    hu_service.load(db, hu=pallet, location_id=scene["bin"].id,
                    identity_id=identity.id, qty=D(12), command_ref=uniq("load"))
    db.commit()
    carrier_code = uniq("PLT")
    assert call(client, headers, "CAP-HU-009", {
        "action": "register", "carrier_code": carrier_code,
        "carrier_type": "pallet", "model": "EUR-1200"}).status_code == 200
    assert call(client, headers, "CAP-HU-009", {
        "action": "bind", "carrier_code": carrier_code,
        "hu_code": pallet.code}).status_code == 200

    stage = _stage(db, scene)
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "12"}]})
    order_id = order.json()["result"]["order_id"]
    call(client, headers, "CAP-OUT-002", {"order_id": order_id, "command_ref": uniq("a")})
    call(client, headers, "CAP-OUT-003", {"order_id": order_id, "command_ref": uniq("r")})
    from factoryflow.domain.task import TaskLine
    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                            staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    call(client, headers, "CAP-OUT-004", {"task_id": pick.id, "line_no": line_no})
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200
    db.expire_all()

    code = uniq("PU")
    assert call(client, headers, "CAP-OUT-012",
                {"action": "open", "code": code, "hu_id": pallet.id}).status_code == 200
    assert call(client, headers, "CAP-OUT-012",
                {"action": "seal", "code": code}).status_code == 200
    view = call(client, headers, "CAP-OUT-009",
                {"order_id": order_id}).json()["result"]["order"]
    binding = view["lines"][0]["bindings"][0]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(12)}], actor="test")
    db.commit()
    assert call(client, headers, "CAP-OUT-012", {
        "action": "link_shipment", "code": code,
        "shipment_id": shipment.id}).status_code == 200
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200
    db.expire_all()
    carrier = db.scalar(select(Carrier).where(Carrier.code == carrier_code))
    assert carrier.carrier_status == "departed"
    assert carrier.active is True, "departed is not retired"
    assert db.get(HandlingUnit, pallet.id).carrier_id is None


def test_single_identity_container_refuses_a_second_product(db, scene):
    """A drum carries one identity: mixing is refused before any posting."""
    from factoryflow.domain.models import Product

    type_code = uniq("DRUM")
    equipment_service.create_hu_type(db, code=type_code, name="Drum 200L",
                                     mixing_policy="SINGLE_IDENTITY")
    other = Product(sku=uniq("SKU"), name="Second", uom="EA", owner_id=scene["ox"].id)
    db.add(other)
    db.commit()
    first_hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                    hu_type=type_code, warehouse_id=scene["wh"].id)
    second_hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                     hu_type=type_code, warehouse_id=scene["wh"].id)
    first_hu.location_id = second_hu.location_id = scene["bin"].id
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    for hu, product in ((first_hu, scene["product"]), (second_hu, other)):
        line = PostingLine(location_id=scene["bin"].id, product_id=product.id,
                           qty_change=D(1), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id, hu_id=hu.id)
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    from factoryflow.errors import EquipmentError

    # Two drums each hold one identity; merging them would make one drum hold two.
    with pytest.raises(EquipmentError):
        hu_service.merge_hus(db, sources=[second_hu], target=first_hu,
                             command_ref=uniq("mg"))
    db.rollback()
