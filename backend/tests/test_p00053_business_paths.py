"""P0005.3 rework §5 — physical limits through real business entries (A–D)."""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import StackPosition
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import hu_service, resource_service, stack_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00053_stacking import _hu_at, _stack_area  # noqa: F401  (helpers)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal


def _receive(db, client, headers, scene, qty, *, product_id=None):
    """Receive + putaway demand through the standard capabilities (no stock posted yet)."""
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": product_id or scene["product"].id,
                   "expected_qty": str(qty)}]}).json()["result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    assert call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt_id, "line_no": 1, "qty": str(qty),
        "command_ref": uniq("arr")}).status_code == 200
    tasks = call(client, headers, "CAP-PA-004",
                 {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"]
    return tasks[-1]["task_id"]


def _putaway(db, client, headers, task_id, location_id):
    from factoryflow.domain.task import TaskLine

    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    confirmed = call(client, headers, "CAP-TASK-010", {
        "task_id": task_id, "line_no": line_no, "to_location_id": location_id})
    if confirmed.status_code != 200:
        return confirmed
    return call(client, headers, "CAP-PA-005", {"task_id": task_id})


# ------------------------------------------------------------------ scenario A
def test_standard_shelf_receive_putaway_query_ship_releases_capacity(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    aisle = call(client, headers, "CAP-RES-008", {
        "action": "create_aisle", "warehouse_id": scene["wh"].id, "code": uniq("AIS")})
    rack = call(client, headers, "CAP-RES-008", {
        "action": "create_rack", "aisle_id": aisle.json()["result"]["id"],
        "code": uniq("RK"), "levels": 3})
    location = _shelf(db, scene)
    assert call(client, headers, "CAP-RES-008", {
        "action": "place_location", "location_id": location.id,
        "rack_id": rack.json()["result"]["id"], "level_no": 1}).status_code == 200
    # P0007 review §1: the physical change carries the digest of an impact preview.
    assert call(client, headers, "CAP-RES-008", {
        "action": "set_physical", "location_id": location.id,
        "storage_mode": "random", "capacity": "50", "capacity_uom": "EA",
        "max_weight": "500", "max_volume_l": "500"}).status_code == 422
    physical = {"storage_mode": "random", "capacity": "50", "capacity_uom": "EA",
                "max_weight": "500", "max_volume_l": "500"}
    preview = call(client, headers, "CAP-CFG-004", {
        "entity": "location", "id": location.id, "changes": physical})
    assert preview.status_code == 200, preview.text
    assert call(client, headers, "CAP-RES-008", {
        "action": "set_physical", "location_id": location.id, **physical,
        "impact_digest": preview.json()["result"]["digest"]}).status_code == 200

    task_id = _receive(db, client, headers, scene, 20)
    posted = _putaway(db, client, headers, task_id, location.id)
    assert posted.status_code == 200, posted.text

    availability = call(client, headers, "CAP-RES-009", {
        "action": "availability", "location_id": location.id})
    body = availability.json()["result"]["location"]
    assert D(body["occupied"]["EA"]) == D(20)
    assert D(body["remaining"]["quantity"]) == D(30)
    assert D(body["occupied_weight_kg"]) == D(20)

    # Ship it, then the capacity really comes back.
    stage = _shelf(db, scene)
    stage.kind = "staging"
    db.commit()
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "20"}]})
    order_id = order.json()["result"]["order_id"]
    assert call(client, headers, "CAP-OUT-002",
                {"order_id": order_id, "command_ref": uniq("a")}).status_code == 200
    assert call(client, headers, "CAP-OUT-003",
                {"order_id": order_id, "command_ref": uniq("r")}).status_code == 200
    from factoryflow.domain.task import TaskLine
    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                             staging_location_id=stage.id)
    db.commit()
    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    assert call(client, headers, "CAP-OUT-004", {
        "task_id": pick.id, "line_no": line_no}).status_code == 200
    assert call(client, headers, "CAP-OUT-004", {"task_id": pick.id}).status_code == 200
    db.expire_all()
    view = call(client, headers, "CAP-OUT-009",
                {"order_id": order_id}).json()["result"]["order"]
    binding = view["lines"][0]["bindings"][0]
    shipment = outbound_service.create_shipment(
        db, order_id=order_id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding["id"], "qty": D(20)}], actor="test")
    db.commit()
    assert call(client, headers, "CAP-OUT-005",
                {"shipment_id": shipment.id}).status_code == 200

    availability = call(client, headers, "CAP-RES-009", {
        "action": "availability", "location_id": location.id})
    body = availability.json()["result"]["location"]
    assert body["occupied"] == {}
    assert D(body["remaining"]["quantity"]) == D(50)


def test_putaway_is_refused_when_the_location_cannot_take_the_load(db, scene):
    _weigh(db, scene, weight=D("1000"), volume=D("1000"))   # 20 EA = 20t / 20 m3
    client, headers = http(db), operator(db, scene)
    location = _shelf(db, scene, storage_mode="random", capacity=D(50),
                      capacity_uom="EA", max_weight=D(100))
    task_id = _receive(db, client, headers, scene, 20)
    refused = _putaway(db, client, headers, task_id, location.id)
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    assert db.scalar(select(StockBalance).where(
        StockBalance.location_id == location.id, StockBalance.on_hand > 0)) is None
    assert db.get(Location, location.id).id == location.id


# ------------------------------------------------------------------ scenario B
def test_stacked_pick_is_blocked_then_unblocked_by_a_removal_task(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    location, stack = _stack_area(db, scene, layers=2, max_total=D(1000))
    lower = _hu_at(db, scene, location, qty=4, tare=5)
    upper = _hu_at(db, scene, location, qty=4, tare=5)
    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    stack_service.place(db, hu=upper, location_id=location.id, layer_no=2)
    db.commit()

    # Picking the lower pallet is refused while something stands on it.
    stage = _shelf(db, scene)
    stage.kind = "staging"
    db.commit()
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "4"}]})
    order_id = order.json()["result"]["order_id"]
    call(client, headers, "CAP-OUT-002", {"order_id": order_id, "command_ref": uniq("a")})
    call(client, headers, "CAP-OUT-003", {"order_id": order_id, "command_ref": uniq("r")})
    from factoryflow.services import outbound_service

    pick = outbound_service.create_pick_task(db, order_id=order_id,
                                             staging_location_id=stage.id)
    db.commit()
    from factoryflow.domain.task import TaskLine

    call(client, headers, "CAP-TASK-008", {"task_id": pick.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == pick.id))
    refused = call(client, headers, "CAP-OUT-004", {"task_id": pick.id,
                                                   "line_no": line_no})
    if refused.status_code == 200:
        # The pick chose the upper pallet (reachable) - that is legal; make it pick the
        # blocked one explicitly and expect a refusal.
        task_line = db.scalar(select(TaskLine).where(TaskLine.task_id == pick.id,
                                                     TaskLine.line_no == line_no))
        task_line.hu_id = lower.id
        db.commit()
        refused = call(client, headers, "CAP-OUT-004", {"task_id": pick.id,
                                                       "line_no": line_no})
    assert refused.status_code in (400, 409, 422), refused.text

    # Unblock it through the API, then the same pick succeeds.
    plan = call(client, headers, "CAP-RES-011", {"action": "plan",
                                                 "hu_code": lower.code}).json()["result"][
        "plan"]
    task = call(client, headers, "CAP-RES-011", {
        "action": "create_removal_task", "hu_code": upper.code,
        "to_location_id": plan["candidates"][0]["location_id"]})
    assert task.status_code == 200, task.text
    confirmed = call(client, headers, "CAP-RES-011", {
        "action": "confirm_removal_task",
        "task_id": task.json()["result"]["task"]["task_id"]})
    assert confirmed.status_code == 200, confirmed.text

    picked = call(client, headers, "CAP-OUT-004", {"task_id": pick.id,
                                                   "line_no": line_no})
    assert picked.status_code == 200, picked.text


# ------------------------------------------------------------------ scenario C
def test_non_standard_container_limits_apply_in_the_business_path(db, scene):
    """An IBC's own capacity, dimensions and weight take part in the business checks."""
    _weigh(db, scene, weight=D("50"), volume=D("60"))
    client, headers = http(db), operator(db, scene)
    type_code = uniq("IBC")
    created = call(client, headers, "CAP-HU-008", {
        "action": "create", "code": type_code, "name": "IBC 1000L",
        "mixing_policy": "MIXED_PRODUCT", "tare_weight_kg": "60",
        "max_weight_kg": "1200", "max_bearing_weight_kg": "800",
        "capacity_l": "1000",
        "length_cm": "120", "width_cm": "100", "height_cm": "150"})
    assert created.status_code == 200, created.text

    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    def load_into(hu, qty):
        line = PostingLine(location_id=scene["bin"].id,
                           product_id=scene["product"].id, qty_change=D(qty),
                           uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id, hu_id=hu.id)
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
        hu.location_id = scene["bin"].id
        db.commit()
        return hu

    # 20 × 60 l = 1200 l does not fit a 1000 l container: the container itself refuses.
    oversized = load_into(hu_service.create_hu(
        db, code=uniq("HU"), owner_id=scene["ox"].id, hu_type=type_code,
        warehouse_id=scene["wh"].id), 20)
    roomy_location = _shelf(db, scene, storage_mode="random",
                            max_volume_l=D(9000), height_cm=D(200))
    verdict = resource_service.evaluate(db, location=roomy_location, hu=oversized)
    assert "container_volume_exceeded" in verdict["reasons"]

    # A load that fits the container is refused by a location that is too low.
    fitting = load_into(hu_service.create_hu(
        db, code=uniq("HU"), owner_id=scene["ox"].id, hu_type=type_code,
        warehouse_id=scene["wh"].id), 10)
    low = _shelf(db, scene, height_cm=D(100))
    verdict = resource_service.evaluate(db, location=low, hu=fitting)
    assert "dimension_exceeded:height_cm" in verdict["reasons"]

    hu_service.move(db, hu=fitting, to_location_id=roomy_location.id,
                    command_ref=uniq("mv"))
    db.commit()
    db.expire_all()
    assert db.get(HandlingUnit, fitting.id).location_id == roomy_location.id
    assert hu_service.content_total(db, db.get(HandlingUnit, fitting.id)) == D(10)
    physical = resource_service.hu_physical(db, db.get(HandlingUnit, fitting.id))
    assert physical["weight_known"] is True
    assert D(physical["gross_weight_kg"]) == D(10 * 50 + 60)


# ------------------------------------------------------------ scenario D (異常)
def test_capacity_change_between_suggestion_and_confirmation(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    location = _shelf(db, scene, storage_mode="random", capacity=D(30),
                      capacity_uom="EA")
    task_id = _receive(db, client, headers, scene, 20)
    # Someone else fills the location first.
    _stock_in(db, scene, hu_type="pallet", qty=25, hu=None) if False else None
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                       qty_change=D(25), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    before = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))

    refused = _putaway(db, client, headers, task_id, location.id)
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    after = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))
    assert after == before, "a refused confirmation posts nothing"


def test_volume_and_weight_limits_reject_a_second_load(db, scene):
    _weigh(db, scene, weight=D("10"), volume=D("10"))
    location = _shelf(db, scene, storage_mode="random", max_weight=D(150),
                      max_volume_l=D(120), capacity=D(100), capacity_uom="EA")
    first = _hu_at(db, scene, location, qty=5, tare=10)     # 60 kg / 50 l
    verdict = resource_service.evaluate(db, location=location, hu=first)
    assert verdict["allowed"], verdict["reasons"]
    _stock_in(db, scene, hu_type="pallet", qty=5, hu=first) if False else None

    roomy = _hu_at(db, scene, location, qty=8, tare=10)     # 90 kg / 80 l
    verdict = resource_service.evaluate(db, location=location, hu=roomy)
    assert verdict["allowed"] is False
    assert {"weight_exceeded", "volume_exceeded"} & set(verdict["reasons"])


def test_moving_into_a_full_stack_is_refused_with_an_existing_position(db, scene):
    _weigh(db, scene, weight=D("1"))
    full_location, full_stack = _stack_area(db, scene, layers=2)
    occupant = _hu_at(db, scene, full_location, qty=1, tare=1)
    stack_service.place(db, hu=occupant, location_id=full_location.id, layer_no=1)
    db.commit()
    # Only layer 2 is "free", but it has no bearing limit configured on the type:
    # configure one so the refusal is about capacity, not configuration.
    hu_type = db.scalar(select(HuType).where(HuType.code == "pallet"))
    hu_type.max_bearing_weight_kg = D("1000")
    db.commit()

    other_location, other_stack = _stack_area(db, scene, layers=1)
    mover = _hu_at(db, scene, other_location, qty=1, tare=1)
    stack_service.place(db, hu=mover, location_id=other_location.id, layer_no=1)
    db.commit()

    # Fill the target completely, then try to move an HU that already has a position.
    stack_service.place(db, hu=mover, location_id=full_location.id, layer_no=2) if False \
        else None
    filler = _hu_at(db, scene, full_location, qty=1, tare=1)
    stack_service.place(db, hu=filler, location_id=full_location.id, layer_no=2)
    db.commit()
    with pytest.raises(EquipmentError):
        hu_service.move(db, hu=mover, to_location_id=full_location.id,
                        command_ref=uniq("mv"))
    db.rollback()
    db.expire_all()
    assert db.get(HandlingUnit, mover.id).location_id == other_location.id


def test_two_transactions_cannot_take_the_same_stack_position(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, stack = _stack_area(db, scene, layers=2)
    hu_type = db.scalar(select(HuType).where(HuType.code == "pallet"))
    hu_type.max_bearing_weight_kg = D("1000")
    db.commit()
    lower = _hu_at(db, scene, location, qty=1, tare=1)
    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    db.commit()
    first = _hu_at(db, scene, location, qty=1, tare=1)
    second = _hu_at(db, scene, location, qty=1, tare=1)

    results: list[str] = []
    lock = threading.Lock()

    def worker(hu, code):
        from sqlalchemy.orm import Session as _Session

        local = _Session(db.get_bind())
        try:
            stack_service.place(local, hu=local.merge(hu), location_id=location.id,
                                layer_no=2)
            local.commit()
            with lock:
                results.append("placed")
        except Exception as exc:  # noqa: BLE001 - any refusal is a valid outcome
            local.rollback()
            with lock:
                results.append(type(exc).__name__)
        finally:
            local.close()

    threads = [threading.Thread(target=worker, args=(hu, hu.code))
               for hu in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("placed") == 1, results
    db.expire_all()
    occupied = db.scalars(select(StackPosition).where(
        StackPosition.stack_id == stack.id,
        StackPosition.layer_no == 2,
        StackPosition.occupied_by_hu_id.is_not(None))).all()
    assert len(occupied) == 1


def test_removal_task_refuses_when_the_plan_no_longer_holds(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, stack = _stack_area(db, scene, layers=2)
    lower = _hu_at(db, scene, location, qty=2, tare=1)
    upper = _hu_at(db, scene, location, qty=2, tare=1)
    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    stack_service.place(db, hu=upper, location_id=location.id, layer_no=2)
    db.commit()
    plan = stack_service.plan_removal(db, hu=lower)
    task = stack_service.create_removal_task(
        db, hu=upper, to_location_id=plan["candidates"][0]["location_id"])
    db.commit()

    # The content changes after booking: confirming must refuse, not move something else.
    extra = _hu_at(db, scene, location, qty=1, tare=1)
    hu_service.merge_hus(db, sources=[extra], target=upper, command_ref=uniq("m"))
    db.commit()
    with pytest.raises(ConflictError):
        stack_service.confirm_removal_task(db, task_id=task.id)
    db.rollback()
    db.expire_all()
    assert db.get(HandlingUnit, upper.id).location_id == location.id
    assert stack_service.reachability(db, db.get(HandlingUnit, lower.id))["state"] == \
        "BLOCKED_BY_ABOVE"
