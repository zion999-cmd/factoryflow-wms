"""P0005.3 §3.4–§3.5 — physical stacking, reachability and removal tasks."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import StackPosition, StorageStack
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import hu_service, resource_service, stack_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)
from test_p00053_resources import _weigh  # noqa: F401  (helper)

D = Decimal


def _stack_area(db, scene, *, layers=2, max_total=None, layer_limit=None,
                allowed_types=None):
    location = Location(warehouse_id=scene["wh"].id, code=uniq("STK"), name="Stack area",
                        kind="bulk")
    db.add(location)
    db.commit()
    stack = stack_service.create_stack(
        db, location_id=location.id, code=uniq("S"), max_layers=layers,
        max_total_weight=max_total if max_total is not None else D("1000"),
        allowed_hu_types=allowed_types)
    db.commit()
    # A stack with layers must state what each layer can carry; tests default to a
    # generous limit so the bearing rule is explicit rather than assumed.
    limit = layer_limit if layer_limit is not None else D("1000")
    for layer in range(1, layers + 1):
        stack_service.set_position(db, stack_id=stack.id, layer_no=layer,
                                   weight_limit=limit)
    # A lower container must state what it can bear; that is a property of the container,
    # not of the stack (P0005.3 second review §3).
    from factoryflow.domain.hu import HuType

    for code in ("pallet", "carton"):
        row = db.scalar(select(HuType).where(HuType.code == code))
        if row is not None and row.max_bearing_weight_kg is None:
            row.max_bearing_weight_kg = D("500")
    db.commit()
    return location, stack


def _hu_at(db, scene, location, *, qty=5, tare=10):
    """An HU standing at `location` with its stock really there (no stray balance)."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type="pallet", warehouse_id=scene["wh"].id)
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


def _bins(db, scene, count=1, **physical):
    out = []
    for _ in range(count):
        location = Location(warehouse_id=scene["wh"].id, code=uniq("TMP"), name="Temp",
                            kind="bulk")
        db.add(location)
        db.commit()
        if physical:
            resource_service.set_location_physical(db, location_id=location.id,
                                                   **physical)
            db.commit()
        out.append(location)
    return out


# ------------------------------------------------------------------ scenario B
def test_two_layer_stack_reachability_and_removal(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("0.5"))
    location, stack = _stack_area(db, scene, layers=2, max_total=D(1000),
                                  layer_limit=D(500))
    lower = _hu_at(db, scene, location, qty=5, tare=10)   # 15 kg
    upper = _hu_at(db, scene, location, qty=5, tare=10)   # 15 kg

    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    stack_service.place(db, hu=upper, location_id=location.id, layer_no=2)
    db.commit()

    assert stack_service.reachability(db, upper)["state"] == "DIRECT"
    verdict = stack_service.reachability(db, lower)
    assert verdict["state"] == "BLOCKED_BY_ABOVE"
    assert upper.code in verdict["blocker_codes"]
    with pytest.raises(EquipmentError):
        stack_service.assert_reachable(db, lower)

    # The stack occupancy is visible as data.
    rows = {row["layer_no"]: row for row in stack_service.positions(db, stack_id=stack.id)}
    assert rows[1]["occupied_by_hu_id"] == lower.id
    assert rows[1]["accessibility"] == "BLOCKED_BY_ABOVE"
    assert rows[2]["accessibility"] == "DIRECT"

    # Plan + book + confirm: nothing is reachable until the task actually completes.
    plan = stack_service.plan_removal(db, hu=lower)
    assert plan["state"] == "BLOCKED_BY_ABOVE"
    assert plan["blockers"] == [upper.code]
    assert plan["candidates"], "a temporary location must be proposed"
    target_id = plan["candidates"][0]["location_id"]
    task = stack_service.create_removal_task(db, hu=upper, to_location_id=target_id)
    db.commit()
    assert task.kind == "removal" and task.state == "created"
    assert stack_service.reachability(db, lower)["state"] == "BLOCKED_BY_ABOVE"
    assert hu_service.content_total(db, upper) == D(5), "booking moves no stock"

    result = stack_service.confirm_removal_task(db, task_id=task.id)
    db.commit()
    assert result["state"] == "posted"
    db.expire_all()
    assert stack_service.reachability(db, db.get(HandlingUnit, lower.id))["state"] == "DIRECT"
    moved = db.get(HandlingUnit, upper.id)
    assert moved.location_id == target_id
    assert hu_service.content_total(db, moved) == D(5), "the move conserves quantity"
    assert db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == lower.id)).layer_no == 1
    assert db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == upper.id)) is None
    # This test's own facts: the lower HU still holds layer 1, the moved blocker holds no
    # position and sits where the task sent it.
    assert db.get(HandlingUnit, upper.id).location_id == target_id
    assert db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == upper.id)) is None


def test_layer_and_weight_limits_are_enforced(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, stack = _stack_area(db, scene, layers=2, max_total=D(30), layer_limit=D(20))
    heavy = _hu_at(db, scene, location, qty=15, tare=10)   # 25 kg
    with pytest.raises(EquipmentError):
        stack_service.place(db, hu=heavy, location_id=location.id, layer_no=1)
    db.rollback()

    # Third layer does not exist.
    light = _hu_at(db, scene, location, qty=1, tare=1)
    with pytest.raises(ValidationError):
        stack_service.place(db, hu=light, location_id=location.id, layer_no=3)
    db.rollback()

    # No floating: layer 2 needs layer 1.
    with pytest.raises(EquipmentError) as refused:
        stack_service.place(db, hu=light, location_id=location.id, layer_no=2)
    db.rollback()
    assert "no floating" in refused.value.internal_message

    # Two loads that fit individually but exceed the stack total.
    first = _hu_at(db, scene, location, qty=10, tare=5)    # 15 kg
    second = _hu_at(db, scene, location, qty=10, tare=10)  # 20 kg → 35 > 30
    stack_service.place(db, hu=first, location_id=location.id, layer_no=1)
    db.commit()
    with pytest.raises(EquipmentError):
        stack_service.place(db, hu=second, location_id=location.id, layer_no=2)
    db.rollback()


def test_one_hu_one_position_and_type_restrictions(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, stack = _stack_area(db, scene, layers=2, allowed_types=["pallet"])
    hu = _hu_at(db, scene, location, qty=1, tare=1)
    stack_service.place(db, hu=hu, location_id=location.id, layer_no=1)
    db.commit()
    with pytest.raises(ConflictError):
        stack_service.place(db, hu=hu, location_id=location.id, layer_no=1,
                            position_no=1) if False else stack_service.place(
            db, hu=hu, location_id=location.id, layer_no=2)
    db.rollback()

    carton = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                  hu_type="carton", warehouse_id=scene["wh"].id)
    carton.location_id = location.id
    db.commit()
    with pytest.raises(EquipmentError):
        stack_service.place(db, hu=carton, location_id=location.id, layer_no=2)
    db.rollback()


def test_moving_into_a_full_stack_is_refused_and_positions_follow(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, stack = _stack_area(db, scene, layers=1)
    first = _hu_at(db, scene, location, qty=1, tare=1)
    stack_service.place(db, hu=first, location_id=location.id, layer_no=1)
    db.commit()
    other_location, _ = _stack_area(db, scene, layers=1)
    second = _hu_at(db, scene, other_location, qty=1, tare=1)
    with pytest.raises(EquipmentError):
        hu_service.move(db, hu=second, to_location_id=location.id,
                        command_ref=uniq("mv"))
    db.rollback()

    # A legal move releases the old position and occupies the new one.
    before_total = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))
    target, target_stack = _stack_area(db, scene, layers=2)
    hu_service.move(db, hu=first, to_location_id=target.id, command_ref=uniq("mv"))
    db.commit()
    db.expire_all()
    position = db.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == first.id))
    assert position is not None and position.stack_id == target_stack.id
    assert db.scalar(select(StackPosition).where(
        StackPosition.stack_id == stack.id,
        StackPosition.occupied_by_hu_id == first.id)) is None
    total = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))
    assert total == before_total, "moving between stack locations conserves quantity"


def test_removal_task_cancel_changes_nothing(db, scene):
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
    stack_service.cancel_removal_task(db, task_id=task.id, reason="not now")
    db.commit()
    db.expire_all()
    assert db.get(WarehouseTask, task.id).state == "cancelled"
    assert db.get(HandlingUnit, upper.id).location_id == location.id
    assert stack_service.reachability(db, db.get(HandlingUnit, lower.id))["state"] == \
        "BLOCKED_BY_ABOVE"


def test_no_legal_temporary_location_is_refused(db, scene):
    _weigh(db, scene, weight=D("1"))
    location, _ = _stack_area(db, scene, layers=2)
    lower = _hu_at(db, scene, location, qty=2, tare=1)
    upper = _hu_at(db, scene, location, qty=2, tare=1)
    stack_service.place(db, hu=lower, location_id=location.id, layer_no=1)
    stack_service.place(db, hu=upper, location_id=location.id, layer_no=2)
    db.commit()
    plan = stack_service.plan_removal(db, hu=lower)
    # Force the only candidate to refuse the load: a tiny weight limit.
    for candidate in plan["candidates"]:
        resource_service.set_location_physical(
            db, location_id=candidate["location_id"], max_weight=D("1"))
    db.commit()
    with pytest.raises(EquipmentError):
        stack_service.create_removal_task(
            db, hu=upper, to_location_id=plan["candidates"][0]["location_id"])
    db.rollback()


# ------------------------------------------------------------------ scenario F
def test_stacking_and_accessibility_over_http(db, scene):
    _weigh(db, scene, weight=D("1"))
    client, headers = http(db), operator(db, scene)
    location = Location(warehouse_id=scene["wh"].id, code=uniq("STK"), name="Stack",
                        kind="bulk")
    db.add(location)
    db.commit()
    created = call(client, headers, "CAP-RES-010", {
        "action": "create_stack", "location_id": location.id,
        "code": uniq("S"), "max_layers": 2, "max_total_weight": "1000"})
    assert created.status_code == 200, created.text
    stack = db.scalar(select(StorageStack).where(
        StorageStack.location_id == location.id))
    lower = _hu_at(db, scene, location, qty=3, tare=5)
    upper = _hu_at(db, scene, location, qty=3, tare=5)

    placed = call(client, headers, "CAP-RES-010", {
        "action": "place", "hu_code": lower.code, "location_id": location.id,
        "layer_no": 1})
    assert placed.status_code == 200, placed.text
    placed = call(client, headers, "CAP-RES-010", {
        "action": "place", "hu_code": upper.code, "location_id": location.id,
        "layer_no": 2})
    assert placed.status_code == 200, placed.text

    verdict = call(client, headers, "CAP-RES-011", {
        "action": "reachability", "hu_code": lower.code})
    assert verdict.status_code == 200
    assert verdict.json()["result"]["reachability"]["state"] == "BLOCKED_BY_ABOVE"

    plan = call(client, headers, "CAP-RES-011", {"action": "plan",
                                                 "hu_code": lower.code})
    assert plan.status_code == 200
    candidates = plan.json()["result"]["plan"]["candidates"]
    assert candidates

    task = call(client, headers, "CAP-RES-011", {
        "action": "create_removal_task", "hu_code": upper.code,
        "to_location_id": candidates[0]["location_id"]})
    assert task.status_code == 200, task.text
    task_id = task.json()["result"]["task"]["task_id"]
    before = call(client, headers, "CAP-RES-011",
                  {"action": "reachability", "hu_code": lower.code})
    assert before.json()["result"]["reachability"]["state"] == "BLOCKED_BY_ABOVE"

    confirmed = call(client, headers, "CAP-RES-011", {
        "action": "confirm_removal_task", "task_id": task_id})
    assert confirmed.status_code == 200, confirmed.text
    after = call(client, headers, "CAP-RES-011",
                 {"action": "reachability", "hu_code": lower.code})
    assert after.json()["result"]["reachability"]["state"] == "DIRECT"

    from factoryflow.audit.models import AuditEvent

    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert {"stack.created", "stack.placed", "removal.task_created",
            "removal.task_confirmed"} <= actions


def test_accessibility_requires_scope(db, scene):
    from factoryflow.domain.masterdata import Owner

    _weigh(db, scene, weight=D("1"))
    owner = Owner(code=uniq("OW"), name="Other")
    db.add(owner)
    db.commit()
    foreign_hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=owner.id,
                                      hu_type="pallet", warehouse_id=scene["wh"].id)
    db.commit()
    client = http(db)
    insider = operator(db, scene)   # scope = scene owner, not the foreign owner
    refused = call(client, insider, "CAP-RES-011", {
        "action": "reachability", "hu_code": foreign_hu.code})
    assert refused.status_code in (403, 404), refused.text
