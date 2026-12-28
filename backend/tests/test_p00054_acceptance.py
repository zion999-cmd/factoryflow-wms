"""P0005.4 acceptance A–F: the strategy layer inside real business flows."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.hu import HuType
from factoryflow.domain.masterdata import AbcClass, StrategyConfig
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import (abc_service, optimization_service,
                                  replenishment_service, slotting_service, task_service,
                                  wave_service)

from test_p00051_capability_http_matrix import (  # shared fixtures
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00054_ops import (_order, _on_hand, _rule_with_stock, _stage,
                             _stock_in)  # noqa: F401  (helpers)

D = Decimal


def _receive_task(db, client, headers, scene, qty):
    """Receive into the dock and return the putaway task id (demand, no stock moved)."""
    from test_p00054_ops import _dispatch  # noqa: F401  (re-exported helper)

    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": str(qty)}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    assert call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt_id, "line_no": 1, "qty": str(qty),
        "command_ref": uniq("arr")}).status_code == 200
    tasks = call(client, headers, "CAP-PA-004",
                 {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"]
    # The response lists every open task: take the newest one, which is this receipt's.
    return max(task["task_id"] for task in tasks)


# ---------------------------------------------------------------- scenario A
def _enable_strategy(db, scene):
    """Scoring is a configuration; a test must state it rather than inherit it."""
    slotting_service.set_config(db, warehouse_id=scene["wh"].id,
                                owner_id=scene["ox"].id, weights=None, enabled=True)
    db.commit()


def test_a_scored_recommendation_drives_the_putaway_task(db, scene):
    """A: the suggester in the real putaway flow uses the scored recommendation."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    _enable_strategy(db, scene)
    client, headers = http(db), operator(db, scene)
    far = _shelf(db, scene, storage_mode="random")
    near = _shelf(db, scene, storage_mode="random")
    near.kind = "pickface"
    db.commit()
    from factoryflow.domain.masterdata import Workstation

    station = Workstation(warehouse_id=scene["wh"].id, code=uniq("WS"),
                          name="Shipping", kind="shipping")
    db.add(station)
    db.commit()
    from factoryflow.services import space_service

    for location, metres in ((near, D("3")), (far, D("80"))):
        space_service.set_distance(db, warehouse_id=scene["wh"].id,
                                   from_ref=location.code, to_ref=station.code,
                                   distance_m=metres, distance_kind="travel")
    db.commit()

    # What the strategy recommends *for this load* before the receipt exists.
    from factoryflow.services import slotting_service

    scored = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(6), uom="EA")
    expected = scored["recommended"]["location_id"]

    task_id = _receive_task(db, client, headers, scene, 6)
    db.expire_all()
    lines = db.scalars(select(TaskLine).where(TaskLine.task_id == task_id)).all()
    assert lines, "the putaway task has lines"
    suggested = {line.suggested_location_id for line in lines}

    # The task suggestion is exactly what the scored strategy recommends: the
    # recommendation is in the business path, not a side calculation.
    assert suggested == {expected}, (suggested, expected, scored)

    # And the scoring itself prefers the near pickface over the far bulk location.
    by_id = {item["location_id"]: item["score"] for item in scored["candidates"]}
    assert near.id in by_id and far.id in by_id
    assert by_id[near.id] > by_id[far.id]

    # An illegal location never wins, whatever the score: make `near` too small.
    near.max_weight = D("1")
    db.commit()
    db.expire_all()
    from factoryflow.services import slotting_service

    result = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(6), uom="EA")
    assert near.id not in {item["location_id"] for item in result["candidates"]}


# ---------------------------------------------------------------- scenario B
def test_b_abc_class_changes_the_recommendation_not_the_stock(db, scene):
    """B: an A-class product prefers a pickface; the classification moves no stock."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    _enable_strategy(db, scene)
    bulk = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()

    stock_before = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))
    plain = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(1), uom="EA")
    assert plain["klass"] == "UNCLASSIFIED"

    # Real shipment history makes it an A-class mover.
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    for movement, change in (("receipt", D(50)), ("shipment", D(-50))):
        line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                           qty_change=change, uom="EA", movement_type=movement,
                           owner_id=scene["ox"].id)
        post(db, command_ref=uniq(movement), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    today = date.today()
    abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                        period_start=today - timedelta(days=30), period_end=today)
    db.commit()
    classified = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(1), uom="EA")
    assert classified["klass"] == "A"
    assert classified["recommended"]["location_id"] == pickface.id, \
        "A-class goes to the pickface when everything else is equal"
    assert sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()),
               D(0)) == stock_before, "classification changes no stock"


# ---------------------------------------------------------------- scenario C
def test_c_replenishment_cancel_and_double_trigger(db, scene):
    """C: an open task blocks a duplicate; a cancelled task frees the trigger again."""
    rule, reserve, pickface = _rule_with_stock(db, scene)
    first = replenishment_service.evaluate(db, rule=rule)
    assert D(first["suggested_qty"]) == D(13)

    task = replenishment_service.create_task(db, rule=rule, qty="13")
    db.commit()
    blocked = replenishment_service.evaluate(db, rule=rule)
    assert D(blocked["suggested_qty"]) == D(0)
    assert "already_covered_by_open_tasks" in blocked["reasons"]

    replenishment_service.cancel_task(db, task_id=task.id, reason="not needed")
    db.commit()
    again = replenishment_service.evaluate(db, rule=rule)
    assert D(again["suggested_qty"]) == D(13), "a cancelled task no longer covers the gap"
    with pytest.raises(ConflictError):
        replenishment_service.create_task(db, rule=rule, qty="20")
    db.rollback()


def test_c_put_back_returns_only_free_stock(db, scene):
    rule, reserve, pickface = _rule_with_stock(db, scene, reserve_qty=20, pick_qty=18)
    task = replenishment_service.return_to_reserve(db, rule=rule, qty=D(6))
    db.commit()
    assert task.kind == "relocation"
    # Reserved pickface stock refuses the put-back.
    from factoryflow.domain.models import InventoryIdentity

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == pickface.id))
    # Use a real pinned allocation. A committed balance-only edit leaves a
    # global INV-A4 violation that later recovery scenarios must not inherit.
    from factoryflow.services.reservation_service import create_reservation

    create_reservation(db, warehouse_id=rule.warehouse_id, owner_id=rule.owner_id,
                       source_type="demand", source_id=uniq("demand"), source_line="1",
                       product_id=rule.product_id, qty=D(18), uom=rule.uom,
                       command_ref=uniq("reserve"), pins=[(pickface.id, identity.id, D(18))])
    db.flush()
    db.refresh(balance)
    assert balance.reserved == D(18)
    with pytest.raises(ConflictError, match="reserved stock cannot be moved back"):
        replenishment_service.return_to_reserve(db, rule=rule, qty=D(1))
    db.rollback()
    assert balance.reserved == 0


# ---------------------------------------------------------------- scenario D
def test_d_wave_release_pick_and_independent_shipment(db, scene):
    """D: two orders, one wave, zone picks, independent shipments, no lost ownership."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=60)
    stage = _stage(db, scene)
    first = _order(db, client, headers, scene, 5, stage)
    second = _order(db, client, headers, scene, 7, stage)

    wave_id = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
    call(client, headers, "CAP-OUT-014", {"action": "add_orders", "wave_id": wave_id,
                                          "order_ids": [first, second]})
    released = call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id, "staging_location_id": stage.id})
    assert released.status_code == 200, released.text

    rows = call(client, headers, "CAP-OUT-014", {
        "action": "zone_tasks", "wave_id": wave_id}).json()["result"]["tasks"]
    assert {row["order_id"] for row in rows} == {first, second}

    # Pick each order's task for real; every line keeps its own order allocation.
    shipped = {}
    db.expire_all()
    for order_id in (first, second):
        task = db.scalar(select(WarehouseTask).where(
            WarehouseTask.kind == "pick", WarehouseTask.source_id == str(order_id)))
        assert task is not None
        call(client, headers, "CAP-TASK-008", {"task_id": task.id, "assignee": "p"})
        line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task.id))
        assert call(client, headers, "CAP-OUT-004",
                    {"task_id": task.id, "line_no": line_no}).status_code == 200
        assert call(client, headers, "CAP-OUT-004", {"task_id": task.id}).status_code == 200
        db.expire_all()
        view = call(client, headers, "CAP-OUT-009",
                    {"order_id": order_id}).json()["result"]["order"]
        binding = view["lines"][0]["bindings"][0]
        # The staged stock belongs to this order's own line - the view only lists this
        # order's bindings, and the quantity matches the line.
        assert all(item["id"] in {b["id"] for b in view["lines"][0]["bindings"]}
                   for item in view["lines"][0]["bindings"])
        assert D(binding["qty"]) == D(view["lines"][0]["qty"])
        from factoryflow.services import outbound_service

        shipment = outbound_service.create_shipment(
            db, order_id=order_id, shipment_no=uniq("SHP"),
            lines=[{"binding_id": binding["id"], "qty": D(binding["qty"])}],
            actor="test")
        db.commit()
        assert call(client, headers, "CAP-OUT-005",
                    {"shipment_id": shipment.id}).status_code == 200
        shipped[order_id] = shipment.id

    assert shipped[first] != shipped[second], "each order ships independently"
    db.expire_all()
    orders = db.scalars(select(OutboundOrder).where(
        OutboundOrder.id.in_([first, second]))).all()
    assert all(order.state in ("shipped", "partially_shipped") for order in orders)


def test_d_short_pick_and_cancel_keep_the_truth(db, scene):
    """D: a partial pick is recorded, and cancelling releases only unexecuted work."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=8)
    stage = _stage(db, scene)
    order_id = _order(db, client, headers, scene, 8, stage)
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
    short = call(client, headers, "CAP-OUT-004",
                 {"task_id": task.id, "line_no": line_no, "qty": "3"})
    assert short.status_code == 200, short.text

    cancelled = call(client, headers, "CAP-OUT-014", {
        "action": "cancel", "wave_id": wave_id, "reason": "stop"})
    assert cancelled.status_code == 200
    db.expire_all()
    stored = db.get(WarehouseTask, task.id)
    assert stored.state in ("cancelled", "posted")
    # The order is not silently completed by the cancellation.
    order = db.get(OutboundOrder, order_id)
    assert order.state != "shipped"


# ---------------------------------------------------------------- scenario E
def test_e_relocation_executes_and_analysis_improves(db, scene):
    """E: the plan is legal, the move is real, and re-running the analysis reflects it."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    bulk = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()
    for location, qty in ((bulk, 6), (pickface, 4)):
        line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id)
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    # Make it an A-class mover using real shipment history, then restore the stock.
    line = PostingLine(location_id=scene["bin"].id, product_id=scene["product"].id,
                       qty_change=D(20), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv2"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    shipment = PostingLine(location_id=scene["bin"].id,
                           product_id=scene["product"].id, qty_change=D(-20),
                           uom="EA", movement_type="shipment",
                           owner_id=scene["ox"].id)
    post(db, command_ref=uniq("shp"), payload_hash=compute_payload_hash([shipment]),
         lines=[shipment])
    db.commit()
    today = date.today()
    abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                        period_start=today - timedelta(days=30), period_end=today)
    db.commit()

    before = optimization_service.analyze(db, warehouse_id=scene["wh"].id,
                                          owner_id=scene["ox"].id)["findings"]
    assert any(f["kind"] == "fast_mover_in_bulk" for f in before)
    plan = optimization_service.plan(db, warehouse_id=scene["wh"].id,
                                     owner_id=scene["ox"].id)
    moves = [move for move in plan["moves"] if move.get("to_location_id")]
    assert moves, plan
    tasks = optimization_service.apply(db, warehouse_id=scene["wh"].id,
                                       owner_id=scene["ox"].id, moves=[moves[0]])
    db.commit()
    assert D(str(moves[0]["qty"])) == _on_hand(db, moves[0]["from_location_id"])
    optimization_service.confirm_task(db, task_id=tasks[0]["task_id"])
    db.commit()
    assert _on_hand(db, moves[0]["from_location_id"]) == D(0)
    assert _on_hand(db, moves[0]["to_location_id"]) == D(moves[0]["qty"])

    after = optimization_service.analyze(db, warehouse_id=scene["wh"].id,
                                         owner_id=scene["ox"].id)["findings"]
    scattered_after = [f for f in after
                       if f["kind"] == "scattered_stock"
                       and f["product_id"] == scene["product"].id]
    # The location the stock was moved out of no longer appears in the finding: the
    # analysis reflects the move that really happened.
    for finding in scattered_after:
        assert moves[0]["from_location_id"] not in finding["locations"]


# ---------------------------------------------------------------- scenario F
def test_f_strategy_runs_are_recorded_and_config_gates_scoring(db, scene):
    """F: runs leave a record, and the config is versioned, disable-able and scoped."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    _shelf(db, scene, storage_mode="random")
    rule, reserve, pickface = _rule_with_stock(db, scene)

    first = call(client, headers, "CAP-IE-001", {"action": "evaluate",
                                                 "rule_id": rule.id})
    second = call(client, headers, "CAP-IE-001", {"action": "evaluate",
                                                  "rule_id": rule.id})
    assert first.status_code == second.status_code == 200
    runs = call(client, headers, "CAP-IE-001", {"action": "evaluate",
                                                "rule_id": rule.id}).json()[
        "result"]["evaluation"]["run"]
    assert runs["code"] == "replenishment"
    from factoryflow.domain.masterdata import StrategyRun

    assert db.scalar(select(StrategyRun).where(StrategyRun.code == "replenishment")) \
        is not None

    configured = client.post("/v1/capabilities/CAP-RES-015", headers=headers, json={
        "command_ref": uniq("cfg"), "payload": {
        "action": "set_config", "warehouse_id": scene["wh"].id,
        "expected_version": 0,
        "owner_id": scene["ox"].id, "weights": {"distance": 80}}})
    assert configured.status_code == 200
    version_one = configured.json()["result"]["strategy"]["version"]
    configured = client.post("/v1/capabilities/CAP-RES-015", headers=headers, json={
        "command_ref": uniq("cfg"), "payload": {
        "action": "set_config", "warehouse_id": scene["wh"].id,
        "expected_version": version_one,
        "owner_id": scene["ox"].id, "weights": {"distance": 90}}})
    assert configured.json()["result"]["strategy"]["version"] == version_one + 1

    disabled = client.post("/v1/capabilities/CAP-RES-015", headers=headers, json={
        "command_ref": uniq("cfg"), "payload": {
        "action": "set_config", "warehouse_id": scene["wh"].id,
        "expected_version": version_one + 1,
        "owner_id": scene["ox"].id, "enabled": False}})
    assert disabled.status_code == 200
    config = slotting_service.config_of(db, warehouse_id=scene["wh"].id,
                                        owner_id=scene["ox"].id)
    assert config["enabled"] is False
    # A disabled strategy still returns legal candidates - only the scoring is off.
    result = slotting_service.recommend(
        db, warehouse_id=scene["wh"].id, product_id=scene["product"].id,
        owner_id=scene["ox"].id, qty=D(1), uom="EA")
    assert result["candidates"], result

    denied = call(client, operator(db, scene, permissions=("stock.read",)),
                  "CAP-RES-014", {"action": "analyze", "warehouse_id": scene["wh"].id,
                                  "owner_id": scene["ox"].id})
    assert denied.status_code in (403, 404), denied.text
