"""真实出库、预占、装箱、发运与退货，使用 PostgreSQL 和可信网关。"""
from decimal import Decimal as D

from sqlalchemy import select, func

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import StockBalance, StockLedger, InventoryIdentity
from factoryflow.domain.outbound import StagingBinding, PackingUnit, OutboundLine, StagingPackEvent, OutboundAllocation
from factoryflow.services import outbound_service, inventory_service, hu_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked


def ok(client, auth, cap, payload):
    response = call(client, auth, cap, payload)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def pick(db, scene, client, auth, stage, qty, *, dispatch_mode=None, partner=None):
    order_id = ok(client, auth, "CAP-OUT-001", {
        **({"partner": partner} if partner else {}),
        **({"dispatch_mode": dispatch_mode} if dispatch_mode else {}),
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)}],
    })["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ok(client, auth, cap, {"order_id": order_id, "command_ref": uniq("res")})
    task = outbound_service.create_pick_task(db, order_id=order_id, staging_location_id=stage.id)
    db.commit()
    ok(client, auth, "CAP-TASK-008", {"task_id": task.id, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id, "line_no": task.lines[0].line_no})
    ok(client, auth, "CAP-OUT-004", {"task_id": task.id})
    db.expire_all()
    binding = db.scalars(select(StagingBinding).join(
        OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id
    ).where(OutboundLine.order_id == order_id)).one()
    return order_id, binding


def open_box(db, scene, client, auth):
    hu_id = ok(client, auth, "CAP-WEB-016", {
        "action": "create", "code": uniq("HU"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id,
    })["hu_id"]
    code = uniq("PACK")
    ok(client, auth, "CAP-OUT-012", {"action": "open", "code": code, "hu_id": hu_id})
    return code, db.get(HandlingUnit, hu_id)


def snapshot(db, stage, identity):
    db.expire_all()
    row = db.scalars(select(StockBalance).where(
        StockBalance.location_id == stage.id, StockBalance.identity_id == identity.id,
    )).one()
    return row.on_hand, row.reserved, db.scalar(select(func.count()).select_from(StockLedger))


def test_generic_load_cannot_take_picked_stock(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    code, hu = open_box(db, scene, client, auth)
    before = snapshot(db, stage, identity)
    assert before[:2] == (4, 4)
    response = call(client, auth, "CAP-WEB-016", {
        "action": "load", "hu_id": hu.id, "location_id": stage.id,
        "identity_id": identity.id, "qty": "4", "allow_held": True,
        "reason": "包装发货", "command_ref": uniq("load"),
    })
    after = snapshot(db, stage, identity)

    assert response.status_code == 409
    assert "reserved" in response.text
    assert before == after
    assert binding.identity_id == identity.id and binding.hu_id is None
    assert hu_service.contents(db, hu) == []
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []


def pack(code, order_id, binding_id, qty, *, unload=False):
    return {"action": "unpack_staged" if unload else "pack_staged", "code": code,
            "order_id": order_id, "binding_id": binding_id, "qty": str(qty),
            "command_ref": uniq("pack")}


def test_partial_pack_keeps_both_orders_and_replay(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, client, auth, scene, 10)
    first, binding = pick(db, scene, client, auth, stage, 4)
    second, other = pick(db, scene, client, auth, stage, 3)
    code, hu = open_box(db, scene, client, auth)
    before = snapshot(db, stage, identity)
    assert before[:2] == (7, 7)
    for wrong in (pack(code, second, binding.id, 2), pack(code, first, binding.id, 5)):
        refused = call(client, auth, "CAP-OUT-012", wrong)
        assert refused.status_code == 409, refused.text
        assert snapshot(db, stage, identity) == before
    payload = pack(code, first, binding.id, 2)
    body = {"payload": payload, "command_ref": payload["command_ref"]}
    for _ in range(2):
        response = client.post("/v1/capabilities/CAP-OUT-012", headers=auth, json=body)
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert snapshot(db, stage, identity) == (5, 5, before[2] + 2)
    packed = db.get(StagingBinding, result["binding_id"])
    assert packed.id != binding.id and packed.hu_id == hu.id and packed.qty == 2
    assert binding.qty == 2 and other.qty == 3 and other.identity_id == identity.id
    from factoryflow.domain.reservation import ReservationAllocation

    other_group = db.get(OutboundAllocation, other.allocation_id).reservation_group_id
    other_piece = db.scalars(select(ReservationAllocation).where(
        ReservationAllocation.group_id == other_group)).one()
    assert (other_piece.location_id, other_piece.identity_id, other_piece.remaining) == (
        stage.id, identity.id, 3)
    assert db.get(OutboundAllocation, packed.allocation_id).identity_id == identity.id
    assert snapshot(db, stage, db.get(InventoryIdentity, packed.identity_id))[:2] == (2, 2)
    assert len(db.scalars(select(StagingPackEvent).where(
        StagingPackEvent.binding_id == packed.id)).all()) == 1
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []
    assert call(client, auth, "CAP-OUT-012", pack(code, second, other.id, 1)).status_code == 409
    ok(client, auth, "CAP-OUT-012", pack(code, first, packed.id, 2, unload=True))
    assert snapshot(db, stage, identity) == (7, 7, before[2] + 4)
    assert hu_service.contents(db, hu) == []


def draft(order_id, binding_id, qty):
    return {"order_id": order_id, "shipment_no": uniq("SHP"),
            "lines": [{"binding_id": binding_id, "qty": str(qty)}]}


def test_seal_link_ship_once_with_remaining_demand(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    original = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    code, hu = open_box(db, scene, client, auth)
    bad = operator(db, scene, owner=scene["oy"].id)
    payload = pack(code, order_id, binding.id, 2)
    assert call(client, bad, "CAP-OUT-012", payload).status_code == 404
    result = ok(client, auth, "CAP-OUT-012", payload)
    packed_id = result["binding_id"]
    inside = db.get(InventoryIdentity, result["to_identity_id"])
    assert snapshot(db, stage, inside)[:2] == (2, 2)
    assert call(client, auth, "CAP-WEB-010", draft(order_id, packed_id, 2)).status_code == 409
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    assert call(client, auth, "CAP-WEB-010", draft(order_id, packed_id, 1)).status_code == 409
    shipment = ok(client, auth, "CAP-WEB-010", draft(order_id, packed_id, 2))
    sid = shipment["shipment_id"]
    assert call(client, auth, "CAP-OUT-005", {"shipment_id": sid}).status_code == 409
    ok(client, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    before = snapshot(db, stage, inside)
    for replay in (False, True):
        shipped = ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
        assert shipped["replayed"] is replay
        assert snapshot(db, stage, inside) == (0, 0, before[2] + 1)
    assert snapshot(db, stage, original)[:2] == (2, 2)
    assert db.get(PackingUnit, result["unit"]["id"]).state == "shipped"
    assert hu_service.contents(db, hu) == []
    assert db.get(OutboundLine, binding.outbound_line_id).state == "partially_shipped"
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []
    assert outbound_service.outbound_invariant_violations(db) == []
    from factoryflow.domain.outbound import ShipmentLine

    shipped_line = db.scalar(select(ShipmentLine).where(ShipmentLine.shipment_id == sid))
    returned = ok(client, auth, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": scene["wh"].id, "shipment_id": sid,
        "owner_id": scene["ox"].id, "lines": [{"product_id": original.product_id,
        "qty": "1", "shipment_line_id": shipped_line.id}]})
    ok(client, auth, "CAP-RET-003", {
        "return_order_id": returned["return_order_id"], "receipt_no": uniq("RR"),
        "location_id": scene["bin2"].id, "lines": [{"line_no": 1, "qty": "1"}]})
    quarantined = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == original.product_id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert snapshot(db, scene["bin2"], quarantined)[:2] == (1, 0)
    assert snapshot(db, stage, original)[:2] == (2, 2)


def test_reopen_unpack_cancel_restores_two_slices(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    original = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    code, hu = open_box(db, scene, client, auth)
    part = ok(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 3))
    cancel = {"order_id": order_id, "reason": "客户取消"}
    assert call(client, auth, "CAP-OUT-008", cancel).status_code == 409
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    undo = pack(code, order_id, part["binding_id"], 3, unload=True)
    assert call(client, auth, "CAP-OUT-012", undo).status_code == 409
    ok(client, auth, "CAP-OUT-012", {"action": "reopen", "code": code})
    ok(client, auth, "CAP-OUT-012", undo)
    cancelled = ok(client, auth, "CAP-OUT-008", cancel)
    assert len(cancelled["released_groups"]) == 1
    assert snapshot(db, stage, original)[:2] == (0, 0)
    assert snapshot(db, scene["bin"], original)[:2] == (10, 0)
    assert hu_service.contents(db, hu) == []
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []


def test_two_terminals_observe_lock_then_revalidate(engine, db, scene):
    from factoryflow.services.locks import RESERVATION_LOCK_NS, acquire_scope_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    original = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    requests = [pack(open_box(db, scene, client, auth)[0], order_id, binding.id, 4)
                for _ in range(2)]
    warehouse = scene["wh"].id
    clients = [http(db), http(db)]
    acquire_scope_lock(db, warehouse)
    pid = _pid_of(db)
    workers = []
    try:
        for terminal, payload in zip(clients, requests):
            workers.append(_start(lambda c=terminal, p=payload: call(c, auth, "CAP-OUT-012", p)))
            state = _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS,
                                        key=warehouse, holder_pid=pid)
            if len(workers) == 2:
                from time import monotonic
                deadline = monotonic() + 15
                while len(state["waiting"]) < 2 and monotonic() < deadline:
                    state = _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS,
                                                key=warehouse, holder_pid=pid)
                assert len(set(state["waiting"])) == 2
    finally:
        db.commit()
    for thread, outcome in workers:
        thread.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [outcome["value"].status_code for _, outcome in workers] == [200, 409]
    assert snapshot(db, stage, original)[:2] == (0, 0)
    assert db.scalar(select(func.count()).select_from(StagingPackEvent).where(
        StagingPackEvent.binding_id == binding.id)) == 1
    assert inventory_service.invariant_violations(db, warehouse_id=warehouse) == []


def test_load_limit_rolls_back_then_retry_and_revoked_replay(db, scene):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import set_scopes
    from factoryflow.services import equipment_service

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    original = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    scene["product"].unit_net_weight_kg = D("2")
    small = equipment_service.create_hu_type(db, code=uniq("BOX")[:15], max_weight_kg="3", tare_weight_kg="0.5")
    box = hu_service.create_hu(db, code=uniq("LIGHT"), hu_type=small.code,
                              owner_id=scene["ox"].id, warehouse_id=scene["wh"].id)
    db.commit()
    code = uniq("PACK")
    ok(client, auth, "CAP-OUT-012", {"action": "open", "code": code, "hu_id": box.id})
    before = snapshot(db, stage, original)
    payload = pack(code, order_id, binding.id, 4)
    body = {"payload": payload, "command_ref": payload["command_ref"]}
    path = "/v1/capabilities/CAP-OUT-012"
    refused = client.post(path, headers=auth, json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "EQUIPMENT_RULE_VIOLATION"
    assert snapshot(db, stage, original) == before
    assert not hu_service.contents(db, box)
    assert db.scalar(select(StagingPackEvent.id).where(
        StagingPackEvent.binding_id == binding.id)) is None
    assert binding.packing_unit_id is None
    payload = pack(code, order_id, binding.id, 1)
    body = {"payload": payload, "command_ref": payload["command_ref"]}
    accepted_request = client.post(path, headers=auth, json=body)
    assert accepted_request.status_code == 200, accepted_request.text
    accepted = snapshot(db, stage, original)
    assert accepted == (3, 3, before[2]+2)
    principal = db.scalar(select(ApiCommand.principal_id).where(
        ApiCommand.command_ref == payload["command_ref"]))
    set_scopes(db, code=principal, owner_ids={scene["oy"].id})
    db.commit()
    revoked = client.post(path, headers=auth, json=body)
    assert revoked.status_code == 404, revoked.text
    assert snapshot(db, stage, original) == accepted


def test_cancel_draft_unlinks_without_stock_change(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    original = _stocked(db, client, auth, scene, 10)
    order_id, binding = pick(db, scene, client, auth, stage, 4)
    code, hu = open_box(db, scene, client, auth)
    packed = ok(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 4))
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    sid = ok(client, auth, "CAP-WEB-010", draft(order_id, binding.id, 4))["shipment_id"]
    ok(client, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    inside = db.get(InventoryIdentity, packed["to_identity_id"])
    before = snapshot(db, stage, inside)
    payload = {"action": "cancel_draft", "shipment_id": sid, "reason": "车辆改派"}
    for replay in (False, True):
        assert ok(client, auth, "CAP-OUT-005", payload)["replayed"] is replay
        assert snapshot(db, stage, inside) == before
    unit = db.get(PackingUnit, packed["unit"]["id"])
    assert unit.state == "sealed" and unit.shipment_id is None
    assert call(client, auth, "CAP-OUT-005", {"shipment_id": sid}).status_code == 409
    ok(client, auth, "CAP-OUT-012", {"action": "reopen", "code": code})
    ok(client, auth, "CAP-OUT-012", pack(code, order_id, binding.id, 4, unload=True))
    assert snapshot(db, stage, original)[:2] == (4, 4)
