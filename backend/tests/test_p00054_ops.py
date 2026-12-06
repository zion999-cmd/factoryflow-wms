"""P0005.4 — replenishment, waves/zone picking and layout optimisation over the API."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.masterdata import ReplenishmentRule, Wave, WaveOrder
from factoryflow.domain.models import Location, Product, StockBalance
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError, EquipmentError, ValidationError
from factoryflow.services import (abc_service, replenishment_service, resource_service,
                                 slotting_service, wave_service)

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal


def _on_hand(db, location_id) -> Decimal:
    return sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == location_id, StockBalance.on_hand > 0)).all()), D(0))


def _rule_with_stock(db, scene, *, pick_qty=2, reserve_qty=20):
    """A pickface below its minimum, with free reserve stock next to it."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    reserve = _shelf(db, scene, storage_mode="random")
    pickface = _shelf(db, scene, storage_mode="random")
    pickface.kind = "pickface"
    db.commit()
    _stock_in(db, scene, hu_type="pallet", qty=reserve_qty) if False else None
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    for location, qty in ((reserve, reserve_qty), (pickface, pick_qty)):
        line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id)
        post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    rule = replenishment_service.create_rule(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        product_id=scene["product"].id, from_location_id=reserve.id,
        to_location_id=pickface.id, min_level=D(5), target_level=D(15), uom="EA")
    db.commit()
    return rule, reserve, pickface


# ------------------------------------------------------------ replenishment
def test_replenishment_cycle_over_the_api(db, scene):
    rule, reserve, pickface = _rule_with_stock(db, scene)
    client, headers = http(db), operator(db, scene)

    evaluation = call(client, headers, "CAP-IE-001", {
        "action": "evaluate", "rule_id": rule.id})
    assert evaluation.status_code == 200, evaluation.text
    body = evaluation.json()["result"]["evaluation"]
    assert body["triggered"] is True
    assert D(body["suggested_qty"]) == D(13), body
    # Evaluation alone changes nothing.
    assert _on_hand(db, pickface.id) == D(2)
    assert _on_hand(db, reserve.id) == D(20)

    created = call(client, headers, "CAP-IE-001", {
        "action": "create_task", "rule_id": rule.id, "qty": "13"})
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task"]["task_id"]
    assert _on_hand(db, pickface.id) == D(2), "booking moves no stock"

    # A second identical task is refused: the first one already covers the gap.
    again = call(client, headers, "CAP-IE-001", {
        "action": "create_task", "rule_id": rule.id, "qty": "13"})
    assert again.status_code in (400, 409, 422), again.text

    confirmed = call(client, headers, "CAP-IE-001", {
        "action": "confirm_task", "task_id": task_id})
    assert confirmed.status_code == 200, confirmed.text
    db.expire_all()
    assert _on_hand(db, pickface.id) == D(15)
    assert _on_hand(db, reserve.id) == D(7)

    after = call(client, headers, "CAP-IE-001", {"action": "evaluate",
                                                 "rule_id": rule.id}).json()
    assert after["result"]["evaluation"]["triggered"] is False


def test_replenishment_never_takes_reserved_stock(db, scene):
    rule, reserve, pickface = _rule_with_stock(db, scene, reserve_qty=6)
    # Reserve everything in reserve: nothing may be replenished from it.
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == reserve.id))
    balance.reserved = D(6)
    db.commit()
    evaluation = replenishment_service.evaluate(db, rule=rule)
    assert D(evaluation["suggested_qty"]) == D(0)
    assert "no_free_source_stock" in evaluation["reasons"]


def test_put_back_is_refused_for_reserved_stock(db, scene):
    rule, reserve, pickface = _rule_with_stock(db, scene, pick_qty=20)
    with pytest.raises(ConflictError):
        replenishment_service.return_to_reserve(db, rule=rule, qty=D(25))
    db.rollback()
    assert _on_hand(db, pickface.id) == D(20)


def test_replenishment_rule_needs_a_sane_level(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    location = _shelf(db, scene, storage_mode="random")
    with pytest.raises(ValidationError):
        replenishment_service.create_rule(
            db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
            product_id=scene["product"].id, to_location_id=location.id,
            min_level=D(10), target_level=D(5), uom="EA")
    db.rollback()


# ------------------------------------------------------------------ waves
def _order(db, client, headers, scene, qty, stage):
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)}]})
    assert order.status_code == 200, order.text
    return order.json()["result"]["order_id"]


def _stage(db, scene):
    from test_p00051_http_outbound import _stage as build_stage

    return build_stage(db, scene)


def test_wave_groups_orders_and_releases_them_once(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=50)
    stage = _stage(db, scene)
    first = _order(db, client, headers, scene, 5, stage)
    second = _order(db, client, headers, scene, 7, stage)

    wave = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")})
    assert wave.status_code == 200, wave.text
    wave_id = wave.json()["result"]["wave"]["id"]
    added = call(client, headers, "CAP-OUT-014", {
        "action": "add_orders", "wave_id": wave_id, "order_ids": [first, second]})
    assert added.status_code == 200, added.text

    # An order cannot belong to two live waves (database constraint + refusal).
    other = call(client, headers, "CAP-OUT-014", {
        "action": "create", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "wave_no": uniq("W")}).json()["result"]["wave"]["id"]
    refused = call(client, headers, "CAP-OUT-014", {
        "action": "add_orders", "wave_id": other, "order_ids": [first]})
    assert refused.status_code in (400, 409, 422), refused.text

    preview = call(client, headers, "CAP-OUT-014", {"action": "preview",
                                                    "wave_id": wave_id})
    assert preview.status_code == 200
    assert len(preview.json()["result"]["preview"]["orders"]) == 2
    assert _on_hand_at_stage(db, stage.id) == D(0), "a preview moves nothing"

    released = call(client, headers, "CAP-OUT-014", {
        "action": "release", "wave_id": wave_id, "staging_location_id": stage.id})
    assert released.status_code == 200, released.text
    assert len(released.json()["result"]["released"]) == 2
    db.expire_all()
    orders = db.scalars(select(OutboundOrder).where(
        OutboundOrder.id.in_([first, second]))).all()
    assert all(order.state in ("allocated", "reserved", "picking") for order in orders)
    wave_row = db.get(Wave, wave_id)
    assert wave_row.state == "picking", "a released wave is in picking"
    assert db.scalar(select(WaveOrder).where(WaveOrder.wave_id == wave_id)) is not None

    zone = call(client, headers, "CAP-OUT-014", {"action": "zone_tasks",
                                                 "wave_id": wave_id})
    assert zone.status_code == 200
    rows = zone.json()["result"]["tasks"]
    assert len(rows) >= 2
    assert {row["order_id"] for row in rows} == {first, second}, \
        "zone picking keeps each line's order"
    ordered = sorted(rows, key=lambda row: (row["zone_id"] or 0,
                                            row["pick_sequence"] or 0))
    assert [(row["zone_id"], row["pick_sequence"]) for row in rows] == \
        [(row["zone_id"], row["pick_sequence"]) for row in ordered]


def _on_hand_at_stage(db, stage_id) -> Decimal:
    return sum((D(row.on_hand) for row in db.scalars(select(StockBalance).where(
        StockBalance.location_id == stage_id, StockBalance.on_hand > 0)).all()), D(0))


def test_wave_cancel_keeps_executed_facts_and_releases_open_work(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    _stock_in(db, scene, hu_type="pallet", qty=30)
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
        "action": "cancel", "wave_id": wave_id, "reason": "customer cancelled"})
    assert cancelled.status_code == 200, cancelled.text
    db.expire_all()
    assert db.get(Wave, wave_id).state == "cancelled"
    tasks = db.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "pick",
        WarehouseTask.source_id == str(order_id))).all()
    assert tasks, "the wave created a pick task for this order"
    assert all(task.state in ("cancelled", "posted", "closed") for task in tasks)
    with pytest.raises(ConflictError):
        wave_service.close(db, wave_id=wave_id)
    db.rollback()


# ------------------------------------------------------------ optimisation
def test_layout_analysis_and_relocation_over_the_api(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from datetime import date, timedelta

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
        shipment = PostingLine(location_id=location.id,
                               product_id=scene["product"].id, qty_change=-D(qty),
                               uom="EA", movement_type="shipment",
                               owner_id=scene["ox"].id)
        post(db, command_ref=uniq("shp"), payload_hash=compute_payload_hash([shipment]),
             lines=[shipment])
    db.commit()
    # Put the stock back so the layout facts exist, and make the product an A class.
    for location, qty in ((bulk, 6), (pickface, 4)):
        line = PostingLine(location_id=location.id, product_id=scene["product"].id,
                           qty_change=D(qty), uom="EA", movement_type="receipt",
                           owner_id=scene["ox"].id)
        post(db, command_ref=uniq("rcv2"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    today = date.today()
    abc_service.compute(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                        period_start=today - timedelta(days=7), period_end=today)
    db.commit()

    analysis = call(client, headers, "CAP-RES-014", {
        "action": "analyze", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id})
    assert analysis.status_code == 200, analysis.text
    assert analysis.json()["result"]["findings"], "scattered stock must be found"

    position_before = {row.location_id: D(row.on_hand)
                       for row in db.scalars(select(StockBalance).where(
                           StockBalance.on_hand > 0)).all()}
    plan = call(client, headers, "CAP-RES-014", {
        "action": "plan", "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id})
    assert plan.status_code == 200, plan.text
    moves = [move for move in plan.json()["result"]["moves"]
             if move.get("to_location_id") is not None]
    assert moves, plan.json()["result"]
    after_plan = {row.location_id: D(row.on_hand)
                  for row in db.scalars(select(StockBalance).where(
                      StockBalance.on_hand > 0)).all()}
    assert after_plan == position_before, "a plan changes no stock"

    applied = call(client, headers, "CAP-RES-014", {
        "action": "apply", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "moves": [moves[0]]})
    assert applied.status_code == 200, applied.text
    task_id = applied.json()["result"]["tasks"][0]["task_id"]
    assert _on_hand(db, moves[0]["from_location_id"]) == D(moves[0]["qty"])
    confirmed = call(client, headers, "CAP-RES-014", {
        "action": "confirm_task", "task_id": task_id})
    assert confirmed.status_code == 200, confirmed.text
    db.expire_all()
    assert _on_hand(db, moves[0]["from_location_id"]) == D(0)
    assert _on_hand(db, moves[0]["to_location_id"]) == D(moves[0]["qty"])
