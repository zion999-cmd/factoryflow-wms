"""P0005.4 rework — the review's A–G list, through real business entries."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import ReplenishmentRule, Wave, WaveOrder
from factoryflow.domain.models import (InventoryIdentity, Location, Product,
                                       StockBalance)
from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import (abc_service, hu_service, optimization_service,
                                  replenishment_service, resource_service,
                                  slotting_service, wave_service)

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00054_ops import _order, _rule_with_stock, _stage  # noqa: F401  (helpers)

D = Decimal


def _receipt(db, scene, location, qty, product=None):
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=location.id,
                       product_id=(product or scene["product"]).id,
                       qty_change=D(qty), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()


# ------------------------------------------------------------------ A
def test_a_disabled_strategy_falls_back_to_the_deterministic_rule(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    first = _shelf(db, scene, storage_mode="random")
    second = _shelf(db, scene, storage_mode="random")
    first.pick_sequence = 1
    second.pick_sequence = 9
    db.commit()
    slotting_service.set_config(db, warehouse_id=scene["wh"].id,
                                owner_id=scene["ox"].id, weights=None, enabled=False)
    db.commit()

    result = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(1), uom="EA")
    assert result["strategy"]["enabled"] is False
    assert all(not item["breakdown"] for item in result["candidates"]), \
        "a disabled strategy must not score under default weights"
    codes = sorted(item["code"] for item in result["candidates"])
    assert result["recommended"]["code"] == codes[0], "deterministic ordering by code"

    # The real putaway task follows the same fallback (no scoring applied).
    client, headers = http(db), operator(db, scene)
    from test_p00054_acceptance import _receive_task

    from factoryflow.domain.masterdata import AbcClass  # noqa: F401  (proves imports)

    task_id = _receive_task(db, client, headers, scene, 3)
    db.expire_all()
    lines = db.scalars(select(TaskLine).where(TaskLine.task_id == task_id)).all()
    # Same inputs the suggester used: the dock is excluded, the strategy is disabled.
    rec = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(3), uom="EA",
        exclude_location_ids={scene["dock"].id})
    assert rec["strategy"]["enabled"] is False
    assert {line.suggested_location_id for line in lines} == {
        rec["recommended"]["location_id"]}


# ------------------------------------------------------------------ B
def test_b_replenishment_ignores_promised_frozen_and_foreign_stock(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()
    _receipt(db, scene, reserve, 20)
    _receipt(db, scene, pickface, 2)
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(5), target_level=D(15), uom="EA",
        safety_stock=D(4))
    db.commit()

    # safety_stock stays at the source: only 16 of 20 is movable.
    first = replenishment_service.evaluate(db, rule=rule)
    assert D(first["suggested_qty"]) == D(13)
    assert first["triggered"] is True

    # Freeze the reserve stock: nothing may be promised from it.
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == reserve.id))
    balance.held = D(20)
    db.commit()
    blocked = replenishment_service.evaluate(db, rule=rule)
    assert D(blocked["suggested_qty"]) == D(0)
    assert "no_free_source_stock" in blocked["reasons"]

    # Another owner's rule with the same product does not consume this rule's promise.
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    other_rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=other.id,
        product_id=scene["product"].id, to_location_id=pickface.id,
        min_level=D(5), target_level=D(15), uom="EA")
    db.commit()
    balance.held = D(0)
    db.commit()
    task = replenishment_service.create_task(db, rule=rule, qty="13")
    db.commit()
    other_view = replenishment_service.evaluate(db, rule=other_rule)
    assert D(other_view["booked"]) == D(0)


def test_b_units_are_never_summed_across(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    _receipt(db, scene, reserve, 10)
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(2), target_level=D(6), uom="KG")
    db.commit()
    evaluation = replenishment_service.evaluate(db, rule=rule)
    # The rule is in KG while the stock is EA: the quantity is not comparable.
    assert D(evaluation["suggested_qty"]) == D(0)


# ------------------------------------------------------------------ C
def test_c_whole_pallet_replenishment_moves_the_hu(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type="pallet", warehouse_id=scene["wh"].id)
    hu.location_id = reserve.id
    hu.tare_weight_kg = D("2")
    db.commit()
    line = PostingLine(location_id=reserve.id, product_id=scene["product"].id,
                       qty_change=D(10), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(5), target_level=D(10), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=rule, qty="10")
    db.commit()
    replenishment_service.confirm_task(db, task_id=task.id)
    db.commit()
    db.expire_all()
    moved = db.get(HandlingUnit, hu.id)
    assert moved.location_id == pickface.id, "a whole pallet takes its HU with it"
    assert hu_service.content_total(db, moved) == D(10)
    content_locations = {row.location_id for row in db.execute(
        select(StockBalance.location_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.hu_id == hu.id, StockBalance.on_hand > 0)).all()}
    assert content_locations == {pickface.id}


def test_c_break_bulk_gives_the_moved_stock_its_own_hu(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    source_hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                     hu_type="pallet", warehouse_id=scene["wh"].id)
    source_hu.location_id = reserve.id
    source_hu.tare_weight_kg = D("2")
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=reserve.id, product_id=scene["product"].id,
                       qty_change=D(10), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=source_hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(2), target_level=D(4), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=rule, qty="4")
    db.commit()
    replenishment_service.confirm_task(db, task_id=task.id)
    db.commit()
    db.expire_all()
    source = db.get(HandlingUnit, source_hu.id)
    assert source.location_id == reserve.id
    assert hu_service.content_total(db, source) == D(6)
    # Every identity's HU position agrees with where its stock is (no I-B6 drift).
    for identity in db.scalars(select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene["product"].id)).all():
        content = {row.location_id for row in db.execute(
            select(StockBalance.location_id).where(
                StockBalance.identity_id == identity.id,
                StockBalance.on_hand > 0)).all()}
        if content and identity.hu_id is not None:
            hu = db.get(HandlingUnit, identity.hu_id)
            assert hu.location_id in content, (identity.id, content, hu.location_id)


def test_c_replenishment_refuses_an_overfull_or_unreachable_target(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random", capacity=D(3),
                      capacity_uom="EA")
    db.commit()
    _receipt(db, scene, reserve, 20)
    _receipt(db, scene, pickface, 1)
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(2), target_level=D(12), uom="EA")
    db.commit()
    evaluation = replenishment_service.evaluate(db, rule=rule)
    # Only 2 EA fit; the rule may not fill past the physical capacity.
    assert D(evaluation["suggested_qty"]) == D(2), evaluation


# ------------------------------------------------------------------ D/E
def test_d_wave_groups_work_and_close_requires_real_state(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from test_p00052_container_flows import _stock_in

    _stock_in(db, scene, hu_type="pallet", qty=40)
    stage = _stage(db, scene)
    first = _order(db, client, headers, scene, 5, stage)
    second = _order(db, client, headers, scene, 6, stage)

    grouped = call(client, headers, "CAP-OUT-014", {
        "action": "auto_group", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W"),
        "params": {"limit": 10}})
    assert grouped.status_code == 200, grouped.text
    wave_id = grouped.json()["result"]["wave"]["id"]
    wave_service.add_orders(db, wave_id=wave_id, order_ids=[first, second])
    db.commit()

    released = call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id, "staging_location_id": stage.id})
    assert released.status_code == 200, released.text
    assert db.get(Wave, wave_id).state == "picking"

    groups = call(client, headers, "CAP-OUT-014", {
        "action": "work_groups", "wave_id": wave_id}).json()["result"]["tasks"]
    assert groups, "shared work groups are produced"
    order_ids = {line["order_id"] for group in groups for line in group["lines"]}
    assert {first, second} <= order_ids, "every line keeps its own order"

    # Closing is refused while the picking work is still open.
    refused = call(client, headers, "CAP-OUT-014", {"action": "close",
                                                    "wave_id": wave_id})
    assert refused.status_code in (400, 409, 422), refused.text

    # Pick everything for real, then the wave closes.
    for order_id in (first, second):
        db.expire_all()
        task = db.scalar(select(WarehouseTask).where(
            WarehouseTask.kind == "pick", WarehouseTask.source_id == str(order_id),
            WarehouseTask.state.in_(("created", "assigned"))))
        call(client, headers, "CAP-TASK-008", {"task_id": task.id, "assignee": "p"})
        line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task.id))
        call(client, headers, "CAP-OUT-004", {"task_id": task.id, "line_no": line_no})
        assert call(client, headers, "CAP-OUT-004",
                    {"task_id": task.id}).status_code == 200
        db.expire_all()
        view = call(client, headers, "CAP-OUT-009",
                    {"order_id": order_id}).json()["result"]["order"]
        binding = view["lines"][0]["bindings"][0]
        from factoryflow.services import outbound_service

        shipment = outbound_service.create_shipment(
            db, order_id=order_id, shipment_no=uniq("SHP"),
            lines=[{"binding_id": binding["id"], "qty": D(binding["qty"])}],
            actor="test")
        db.commit()
        assert call(client, headers, "CAP-OUT-005",
                    {"shipment_id": shipment.id}).status_code == 200

    closed = call(client, headers, "CAP-OUT-014", {"action": "close",
                                                   "wave_id": wave_id})
    assert closed.status_code == 200, closed.text
    assert db.get(Wave, wave_id).state == "completed"


def test_e_cancel_reports_unreleased_reservations_and_keeps_history(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from test_p00052_container_flows import _stock_in

    _stock_in(db, scene, hu_type="pallet", qty=20)
    stage = _stage(db, scene)
    order_id = _order(db, client, headers, scene, 4, stage)
    wave_id = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
    call(client, headers, "CAP-OUT-014", {"action": "add_orders", "wave_id": wave_id,
                                          "order_ids": [order_id]})
    assert call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id,
        "staging_location_id": stage.id}).status_code == 200

    cancelled = call(client, headers, "CAP-OUT-014", {
        "action": "cancel", "wave_id": wave_id, "reason": "stop"})
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()["result"]
    assert "unreleased_reservations" in body
    db.expire_all()
    # Every reservation the wave had promised is really gone.
    assert body["unreleased_reservations"] == [], body
    open_reserved = sum((D(row.reserved or 0) for row in db.scalars(
        select(StockBalance).join(InventoryIdentity,
                                  InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.product_id == scene["product"].id)).all()), D(0))
    assert open_reserved == D(0)

    # The membership history survives the cancellation.
    history = call(client, headers, "CAP-OUT-014", {
        "action": "history", "wave_id": wave_id}).json()["result"]["tasks"]
    assert any(row["order_id"] == order_id for row in history)


# ------------------------------------------------------------------ F
def test_f_optimization_plan_is_idempotent_and_rechecks_before_moving(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    bulk = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()
    _receipt(db, scene, bulk, 6)
    _receipt(db, scene, pickface, 4)
    # Make the product an A-class mover through real shipment history.
    _receipt(db, scene, scene["bin"], 20)
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    shipment = PostingLine(location_id=scene["bin"].id,
                           product_id=scene["product"].id, qty_change=D(-20),
                           uom="EA", movement_type="shipment", owner_id=scene["ox"].id)
    post(db, command_ref=uniq("shp"), payload_hash=compute_payload_hash([shipment]),
         lines=[shipment])
    db.commit()
    today = date.today()
    abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                        period_start=today - timedelta(days=30), period_end=today)
    db.commit()

    plan = optimization_service.plan(db, warehouse_id=scene["wh"].id,
                                     owner_id=scene["ox"].id)
    moves = [move for move in plan["moves"] if move.get("to_location_id")]
    assert moves
    for move in moves:
        assert move["to_location_id"] != move["from_location_id"]
        assert move["uom"] == "EA"

    first = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                       owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    second = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                        owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    assert second[0].get("skipped") == "already_booked"
    assert second[0]["task_id"] == first[0]["task_id"]

    # Reserve the stock after booking: confirming must refuse, not move a promised unit.
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == moves[0]["from_location_id"],
        StockBalance.on_hand > 0))
    balance.reserved = balance.on_hand
    db.commit()
    with pytest.raises(ConflictError):
        optimization_service.confirm_task(db, task_id=first[0]["task_id"])
    db.rollback()
    assert db.get(WarehouseTask, first[0]["task_id"]).state != "posted"


def test_f_optimization_cancel_and_reanalyse(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    bulk = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()
    _receipt(db, scene, bulk, 5)
    _receipt(db, scene, pickface, 5)
    plan = optimization_service.plan(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        findings=[{"kind": "scattered_stock", "product_id": scene["product"].id,
                   "locations": [bulk.id, pickface.id]}])
    moves = [move for move in plan["moves"] if move.get("to_location_id")]
    assert moves, plan
    created = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                         owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    optimization_service.cancel_task(db, task_id=created[0]["task_id"],
                                     reason="not now")
    db.commit()
    db.expire_all()
    assert db.get(WarehouseTask, created[0]["task_id"]).state == "cancelled"
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == moves[0]["from_location_id"],
        StockBalance.on_hand > 0)) is not None


# ------------------------------------------------------------------ G
def test_g_new_operations_enforce_scope_and_permission(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    rule, reserve, pickface = _rule_with_stock(db, scene)

    reader = operator(db, scene, permissions=("stock.read",))
    denied = call(client, reader, "CAP-IE-001", {"action": "evaluate",
                                                 "rule_id": rule.id})
    assert denied.status_code in (403, 404), denied.text

    # A task from another owner's rule is not reachable through a guessed id.
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    foreign_reserve = _shelf(db, scene, storage_mode="random")
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    receipt = PostingLine(location_id=foreign_reserve.id,
                          product_id=scene["product"].id, qty_change=D(10),
                          uom="EA", movement_type="receipt", owner_id=other.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([receipt]),
         lines=[receipt])
    db.commit()
    foreign_rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=other.id,
        product_id=scene["product"].id, from_location_id=foreign_reserve.id,
        to_location_id=pickface.id, min_level=D(1), target_level=D(5), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=foreign_rule, qty="1")
    db.commit()
    refused = call(client, headers, "CAP-IE-001",
                   {"action": "confirm_task", "task_id": task.id})
    assert refused.status_code in (403, 404), refused.text

    # Wave membership of another owner's order is refused, not silently accepted.
    stage = _stage(db, scene)
    foreign_order = _order(db, client, headers, scene, 1, stage)
    foreign_wave = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": other.id, "wave_no": uniq("W")})
    if foreign_wave.status_code == 200:
        wid = foreign_wave.json()["result"]["wave"]["id"]
        refused = call(client, headers, "CAP-OUT-014", {
            "action": "add_orders", "wave_id": wid,
            "order_ids": [foreign_order]})
        assert refused.status_code in (400, 403, 404, 409, 422), refused.text


# --------------------------------------------------- cross-zone independent work
def test_zone_tasks_are_independent_and_keep_order_ownership(db, scene):
    """Two zones: each zone task is confirmed, posted and completed on its own."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from factoryflow.domain.masterdata import Zone
    from test_p00052_container_flows import _stock_in

    # Two storage zones with stock, so the wave has work in two areas.
    zone_a = Zone(warehouse_id=scene["wh"].id, code=uniq("ZA"), name="A", kind="bulk")
    zone_b = Zone(warehouse_id=scene["wh"].id, code=uniq("ZB"), name="B", kind="bulk")
    db.add_all([zone_a, zone_b])
    db.commit()
    bins = {}
    for zone in (zone_a, zone_b):
        location = Location(warehouse_id=scene["wh"].id, code=uniq("BIN"),
                            name="bin", kind="bulk", zone_id=zone.id)
        db.add(location)
        db.commit()
        bins[zone.id] = location
        _receipt(db, scene, location, 10)
    stage = _stage(db, scene)
    first = _order(db, client, headers, scene, 4, stage)
    second = _order(db, client, headers, scene, 3, stage)
    wave_id = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
    call(client, headers, "CAP-OUT-014", {"action": "add_orders", "wave_id": wave_id,
                                          "order_ids": [first, second]})
    assert call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id,
        "staging_location_id": stage.id}).status_code == 200

    created = call(client, headers, "CAP-OUT-014", {
        "action": "generate_zone_tasks", "wave_id": wave_id})
    assert created.status_code == 200, created.text
    tasks = created.json()["result"]["tasks"]
    assert len(tasks) == 2, tasks
    assert {task["zone_id"] for task in tasks} == {zone_a.id, zone_b.id}

    # Execute one zone completely; the wave is then only partly done.
    db.expire_all()
    zone_task = db.get(WarehouseTask, tasks[0]["task_id"])
    call(client, headers, "CAP-TASK-008", {"task_id": zone_task.id, "assignee": "p"})
    for line in zone_task.lines:
        assert call(client, headers, "CAP-OUT-004",
                    {"task_id": zone_task.id, "line_no": line.line_no}).status_code == 200
    assert call(client, headers, "CAP-OUT-004",
                {"task_id": zone_task.id}).status_code == 200
    db.expire_all()
    progress = call(client, headers, "CAP-OUT-014", {
        "action": "progress", "wave_id": wave_id}).json()["result"]["progress"]
    assert progress["complete"] is False, progress

    # Every posted line still belongs to its own order and allocation.
    bindings = db.scalars(select(
        __import__("factoryflow.domain.outbound",
                  fromlist=["StagingBinding"]).StagingBinding)).all()
    assert bindings
    for binding in bindings:
        allocation = db.get(OutboundAllocation, binding.allocation_id)
        assert allocation is not None
    with pytest.raises(ConflictError):
        wave_service.close(db, wave_id=wave_id)
    db.rollback()

    # The second zone completes independently and then the wave closes.
    other = db.get(WarehouseTask, tasks[1]["task_id"])
    call(client, headers, "CAP-TASK-008", {"task_id": other.id, "assignee": "p"})
    for line in other.lines:
        assert call(client, headers, "CAP-OUT-004",
                    {"task_id": other.id, "line_no": line.line_no}).status_code == 200
    assert call(client, headers, "CAP-OUT-004", {"task_id": other.id}).status_code == 200
    db.expire_all()
    assert call(client, headers, "CAP-OUT-014",
                {"action": "progress", "wave_id": wave_id}).json()["result"][
        "progress"]["complete"] is True


def test_frozen_and_quarantine_stock_is_not_replenished(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    _receipt(db, scene, reserve, 10)
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(5), target_level=D(10), uom="EA")
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    identity.quality_status = "QUARANTINE"
    db.commit()
    evaluation = replenishment_service.evaluate(db, rule=rule)
    assert D(evaluation["suggested_qty"]) == D(0)
    assert "no_free_source_stock" in evaluation["reasons"]
    with pytest.raises(ConflictError):
        replenishment_service.create_task(db, rule=rule, qty="1")
    db.rollback()


def test_capacity_change_after_booking_refuses_execution(db, scene):
    """Both replenishment and relocation re-validate the target before moving."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random", capacity=D(10),
                      capacity_uom="EA")
    db.commit()
    _receipt(db, scene, reserve, 20)
    _receipt(db, scene, pickface, 1)
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(5), target_level=D(9), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=rule, qty="8")
    db.commit()
    # The pickface fills up after booking: execution must refuse (4 + 8 > 10).
    _receipt(db, scene, pickface, 3)
    from factoryflow.domain.models import InventoryIdentity as _I

    with pytest.raises(EquipmentError):
        replenishment_service.confirm_task(db, task_id=task.id)
    db.rollback()
    assert db.get(WarehouseTask, task.id).state != "posted"

    # Same for relocation: a target that no longer fits refuses at confirmation.
    bulk = _shelf(db, scene, storage_mode="random", capacity=D(6), capacity_uom="EA")
    db.commit()
    _receipt(db, scene, bulk, 5)
    # The finding is stated explicitly: this test is about plan/apply/confirm, not
    # about the analysis heuristic (which has its own tests).
    plan = optimization_service.plan(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        findings=[{"kind": "scattered_stock", "product_id": scene["product"].id,
                   "locations": [bulk.id, pickface.id]}])
    moves = [move for move in plan["moves"] if move.get("to_location_id")]
    assert moves, plan
    created = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                         owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    target = db.get(Location, moves[0]["to_location_id"])
    target.capacity = D("1")
    target.capacity_uom = "EA"
    db.commit()
    with pytest.raises(EquipmentError):
        optimization_service.confirm_task(db, task_id=created[0]["task_id"])
    db.rollback()


# ------------------------------------------ break-bulk is a real cross-location move
def test_break_bulk_really_moves_between_locations(db, scene):
    """Split at the source, then move: source shrinks, target grows, new HU is really there."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type="pallet", warehouse_id=scene["wh"].id)
    hu.location_id = reserve.id
    hu.tare_weight_kg = D("2")
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=reserve.id, product_id=scene["product"].id,
                       qty_change=D(10), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(2), target_level=D(4), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=rule, qty="4")
    db.commit()
    result = replenishment_service.confirm_task(db, task_id=task.id)
    db.commit()
    assert D(result["moved"]) == D(4)

    db.expire_all()
    source = db.get(HandlingUnit, hu.id)
    assert source.location_id == reserve.id
    assert hu_service.content_total(db, source) == D(6)
    # The target really holds 4, in an HU that really stands there.
    target_stock = sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == pickface.id, StockBalance.on_hand > 0)).all()), D(0))
    assert target_stock == D(4)
    target_hus = [row for row in db.scalars(select(HandlingUnit).where(
        HandlingUnit.location_id == pickface.id)).all()]
    assert target_hus, "the split load has its own HU at the target"
    moved_hu = target_hus[0]
    assert hu_service.content_total(db, moved_hu) == D(4)
    assert db.scalar(select(TaskLine.posted_qty).where(
        TaskLine.task_id == task.id)) == D(4)
    # A failed replenishment leaves every balance untouched.
    blocked_target = _shelf(db, scene, storage_mode="random", capacity=D(1),
                            capacity_uom="EA")
    _receipt(db, scene, blocked_target, 1)   # already full
    rule2 = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=blocked_target.id,
        min_level=D(1), target_level=D(2), uom="EA")
    db.commit()
    before = {row.id: D(row.on_hand) for row in db.scalars(select(StockBalance)).all()}
    with pytest.raises((EquipmentError, ConflictError)):
        replenishment_service.create_task(db, rule=rule2, qty="1")
    db.rollback()
    db.expire_all()
    after = {row.id: D(row.on_hand) for row in db.scalars(select(StockBalance)).all()}
    assert after == before


def test_relocation_break_bulk_moves_and_keeps_hu_consistency(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    bulk = _shelf(db, scene, storage_mode="random")
    other = _shelf(db, scene, storage_mode="random")
    db.commit()
    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type="pallet", warehouse_id=scene["wh"].id)
    hu.location_id = bulk.id
    hu.tare_weight_kg = D("2")
    db.commit()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    line = PostingLine(location_id=bulk.id, product_id=scene["product"].id,
                       qty_change=D(9), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id, hu_id=hu.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    db.commit()
    _receipt(db, scene, other, 3)
    plan = optimization_service.plan(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        findings=[{"kind": "scattered_stock", "product_id": scene["product"].id,
                   "locations": [bulk.id, other.id]}])
    moves = [move for move in plan["moves"] if move.get("to_location_id")]
    assert moves, plan
    created = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                         owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    source_id = moves[0]["from_location_id"]
    target_id = moves[0]["to_location_id"]
    before_source = sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == source_id, StockBalance.on_hand > 0)).all()), D(0))
    before_target = sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == target_id, StockBalance.on_hand > 0)).all()), D(0))

    optimization_service.confirm_task(db, task_id=created[0]["task_id"])
    db.commit()
    db.expire_all()
    moved_qty = D(moves[0]["qty"])
    after_source = sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == source_id, StockBalance.on_hand > 0)).all()), D(0))
    after_target = sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == target_id, StockBalance.on_hand > 0)).all()), D(0))
    assert before_source - after_source == moved_qty
    assert after_target - before_target == moved_qty
    # Whatever HU moved, its position agrees with where its stock is.
    for identity in db.scalars(select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene["product"].id)).all():
        content = {row.location_id for row in db.execute(
            select(StockBalance.location_id).where(
                StockBalance.identity_id == identity.id,
                StockBalance.on_hand > 0)).all()}
        if content and identity.hu_id is not None:
            assert db.get(HandlingUnit, identity.hu_id).location_id in content


def test_wave_zone_conversion_leaves_started_work_alone(db, scene):
    """A task that already has confirmed lines is not re-planned into a zone task."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from test_p00052_container_flows import _stock_in

    _stock_in(db, scene, hu_type="pallet", qty=20)
    stage = _stage(db, scene)
    order_id = _order(db, client, headers, scene, 4, stage)
    wave_id = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
    call(client, headers, "CAP-OUT-014", {"action": "add_orders", "wave_id": wave_id,
                                          "order_ids": [order_id]})
    assert call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id,
        "staging_location_id": stage.id}).status_code == 200
    db.expire_all()
    task = db.scalar(select(WarehouseTask).where(
        WarehouseTask.kind == "pick", WarehouseTask.source_id == str(order_id)))
    call(client, headers, "CAP-TASK-008", {"task_id": task.id, "assignee": "p"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task.id))
    # Confirming a line is a recorded fact; converting must not move it.
    assert call(client, headers, "CAP-OUT-004",
                {"task_id": task.id, "line_no": line_no}).status_code == 200
    db.expire_all()
    confirmed_before = db.scalar(select(TaskLine.confirmed_qty).where(
        TaskLine.task_id == task.id))

    created = call(client, headers, "CAP-OUT-014", {
        "action": "generate_zone_tasks", "wave_id": wave_id})
    assert created.status_code == 200, created.text
    db.expire_all()
    assert db.get(WarehouseTask, task.id).state != "cancelled"
    assert db.scalar(select(TaskLine.confirmed_qty).where(
        TaskLine.task_id == task.id)) == confirmed_before
    zone_tasks = [row for row in db.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "pick")).all()
        if (row.params or {}).get("wave_id") == wave_id]
    for zone_task in zone_tasks:
        for line in zone_task.lines:
            assert line.state == "pending", (zone_task.task_no, line.state)


# ------------------------------------- shared location: other owners are not deducted
def test_committed_quantity_is_isolated_per_owner_and_unit(db, scene):
    """Two owners share one source location: only this rule's own promises count."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    shared = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    db.commit()
    # The same physical location holds both owners' stock, in the same product.
    _receipt(db, scene, shared, 10)
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    foreign = PostingLine(location_id=shared.id, product_id=scene["product"].id,
                          qty_change=D(10), uom="EA", movement_type="receipt",
                          owner_id=other.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([foreign]),
         lines=[foreign])
    db.commit()

    mine = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=shared.id,
        to_location_id=pickface.id, min_level=D(10), target_level=D(14), uom="EA")
    db.commit()
    foreign_rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=other.id,
        product_id=scene["product"].id, from_location_id=shared.id,
        to_location_id=pickface.id, min_level=D(10), target_level=D(14), uom="EA")
    db.commit()

    # The other owner books its own promise from the same shelf.
    foreign_task = replenishment_service.create_task(db, rule=foreign_rule, qty="8")
    db.commit()
    evaluation = replenishment_service.evaluate(db, rule=mine)
    # Their 8 EA promise is against *their* stock: it must not shrink my available stock
    # (which is my own 10 EA in the same physical location).
    assert D(evaluation["suggested_qty"]) == D(10), evaluation
    assert D(evaluation["booked"]) == D(0), "another owner's task is not this rule's promise"
    assert D(evaluation["present"]) == D(0), "the pickface itself is empty"

    mine_task = replenishment_service.create_task(db, rule=mine, qty="4")
    db.commit()
    # My own 4 EA promise is now a commitment against my own source, so only the remaining
    # 6 EA may be suggested - the same stock cannot be promised twice.
    again = replenishment_service.evaluate(db, rule=mine)
    assert D(again["suggested_qty"]) == D(6), again


def test_committed_quantity_uses_task_lines_and_the_rule_unit(db, scene):
    """A task in another unit is not a promise against this rule."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    source = _shelf(db, scene, storage_mode="random")
    target = _shelf(db, scene, storage_mode="random")
    db.commit()
    _receipt(db, scene, source, 10)
    kg_target = _shelf(db, scene, storage_mode="random")
    db.commit()
    kg_rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=source.id,
        to_location_id=kg_target.id, min_level=D(1), target_level=D(4), uom="KG")
    db.commit()
    # A KG rule cannot count EA stock as a promise; nothing is suggested.
    evaluation = replenishment_service.evaluate(db, rule=kg_rule)
    assert D(evaluation["suggested_qty"]) == D(0)
    ea_rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=source.id,
        to_location_id=target.id, min_level=D(1), target_level=D(4), uom="EA")
    db.commit()
    task = replenishment_service.create_task(db, rule=ea_rule, qty="4")
    db.commit()
    other = replenishment_service.evaluate(db, rule=kg_rule)
    assert D(other["suggested_qty"]) == D(0)
    assert D(other["booked"]) == D(0)


# ----------------------------------- cancelling one wave keeps the other's reservation
def test_cancelling_one_wave_keeps_another_orders_reservation(db, scene):
    """The same identity is reserved by two orders; only one wave is cancelled."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from test_p00052_container_flows import _stock_in
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup

    _stock_in(db, scene, hu_type="pallet", qty=12)
    stage = _stage(db, scene)
    first = _order(db, client, headers, scene, 4, stage)
    second = _order(db, client, headers, scene, 4, stage)

    wave_ids = {}
    for order_id in (first, second):
        wave_id = call(client, headers, "CAP-OUT-014", {
            "action": "create", "warehouse_id": scene["wh"].id,
            "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
        call(client, headers, "CAP-OUT-014", {"action": "add_orders",
                                              "wave_id": wave_id,
                                              "order_ids": [order_id]})
        assert call(client, headers, "CAP-OUT-014", {
            "action": "release", "wave_id": wave_id,
            "staging_location_id": stage.id}).status_code == 200
        wave_ids[order_id] = wave_id

    assert call(client, headers, "CAP-OUT-014", {
        "action": "cancel", "wave_id": wave_ids[first],
        "reason": "cancel only the first"}).status_code == 200
    db.expire_all()

    # The cancelled wave's group is terminal with nothing remaining.
    first_group = _group_of_order(db, first)
    assert first_group.state not in ("open", "partially_fulfilled"), first_group.state
    open_allocations = [allocation for allocation in db.scalars(
        select(ReservationAllocation).where(
            ReservationAllocation.group_id == first_group.id)).all()
        if (allocation.state or "open") in ("open", "partially_fulfilled")
        and allocation.remaining > 0]
    assert open_allocations == [], open_allocations

    # The other order's promise is untouched and still holds real quantity.
    second_group = _group_of_order(db, second)
    assert second_group.state in ("open", "partially_fulfilled")
    second_remaining = sum((allocation.remaining for allocation in db.scalars(
        select(ReservationAllocation).where(
            ReservationAllocation.group_id == second_group.id)).all()), D(0))
    assert second_remaining > 0, "another order's reservation must be preserved"
    # And it is still reflected on the balance.
    reserved_total = sum((D(row.reserved or 0) for row in db.scalars(
        select(StockBalance).join(InventoryIdentity,
                                  InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.product_id == scene["product"].id)).all()), D(0))
    assert reserved_total >= second_remaining


def _group_of_order(db, order_id):
    from factoryflow.domain.outbound import OutboundAllocation, OutboundLine
    from factoryflow.domain.reservation import ReservationGroup

    allocation = db.scalar(select(OutboundAllocation).join(
        OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id).where(
        OutboundLine.order_id == order_id,
        OutboundAllocation.reservation_group_id.is_not(None)))
    return db.get(ReservationGroup, allocation.reservation_group_id)
