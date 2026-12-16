"""同单退拣实物、部分已发保留、跨单隔离和回滚。"""
from decimal import Decimal as D

from sqlalchemy import select, text

from factoryflow.domain.outbound import OutboundDisposition, OutboundOrder
from factoryflow.services import inventory_service, outbound_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_disposition import facts, impact
from test_p0007_packing import draft, ok, pick, open_box, pack, snapshot
from test_p0007_remaining import pick_ship
from test_p0007_pick_evidence import setup_pick

PREVIEW = "CAP-OUT-020"
APPLY = "CAP-OUT-021"


def prepare(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, client, auth, scene, 10)
    key, binding = pick(db, scene, client, auth, stage, 6)
    return client, auth, stage, identity, key, binding


def request(client, auth, key):
    plan = ok(client, auth, PREVIEW, {"order_id": key})
    return {"order_id": key, "digest": plan["digest"], "reason": "客户延期，未发实物已退回原位",
            "observed": [{k: r[k] for k in ("step", "to_code", "qty", "hu_code", "serial_no")
                          if r[k] is not None} for r in plan["returns"]]}


def test_same_binding_part_shipped_other_order_preserved_then_stop(db, scene):
    client, auth, stage, identity, key, binding = prepare(db, scene)
    _, other = pick(db, scene, client, auth, stage, 2)
    sid = ok(client, auth, "CAP-WEB-010", draft(key, binding.id, 3))["shipment_id"]
    ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
    before = facts(db, scene)
    assert before[:2] == (7, 5)
    data = request(client, auth, key)
    row, = data["observed"]
    assert D(row["qty"]) == 3 and row["to_code"] == scene["bin"].code
    for change in ({"qty": "6"}, {"to_code": stage.code}, {"step": 2}, {"serial_no": "其他实物"}):
        assert call(client, auth, APPLY, data | {"observed": [row | change]}).status_code == 409
    outside = operator(db, scene, owner=scene["oy"].id)
    for cap, payload in [(PREVIEW, {"order_id": key}), (APPLY, data)]:
        assert call(client, outside, cap, payload).status_code == 404
    clerk = operator(db, scene, permissions={"outbound.cancel", "outbound.read"})
    assert call(client, clerk, APPLY, data).status_code == 404
    assert facts(db, scene) == before
    body = {"command_ref": uniq("putback"), "payload": data}
    for replay in (False, True):
        response = client.post("/v1/capabilities/" + APPLY, headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is replay
        assert facts(db, scene) == (7, 5, before[2] + 2)
    assert (binding.qty, binding.shipped_qty, binding.state) == (3, 3, "fulfilled")
    assert (other.qty, other.shipped_qty, other.state) == (2, 0, "bound")
    assert snapshot(db, stage, identity)[:2] == (2, 2)
    assert snapshot(db, scene["bin"], identity)[:2] == (5, 3)
    doc = ok(client, auth, "CAP-WEB-002", {"order_id": key})["rows"][0]
    assert doc["dispositions"][0]["action"] == "putback"
    assert doc["dispositions"][0]["returns"][0]["to_code"] == scene["bin"].code
    assert D(doc["lines"][0]["ready_to_pick_qty"]) == 3
    assert ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})["replayed"]
    assert call(client, auth, APPLY, data).status_code == 409
    ok(client, auth, "CAP-OUT-018", impact(client, auth, key))
    assert facts(db, scene) == (7, 2, before[2] + 2)
    assert db.get(OutboundOrder, key).lines[0].waived_qty == 3
    assert not inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)
    assert not outbound_service.outbound_invariant_violations(db)


def test_draft_and_box_block_then_repick(db, scene):
    client, auth, stage, identity, key, binding = prepare(db, scene)
    data = request(client, auth, key)
    sid = ok(client, auth, "CAP-WEB-010", draft(key, binding.id, 6))["shipment_id"]
    assert call(client, auth, APPLY, data).status_code == 409
    ok(client, auth, "CAP-OUT-005", {"shipment_id": sid, "action": "cancel_draft", "reason": "待退拣"})
    code, hu = open_box(db, scene, client, auth)
    packed = ok(client, auth, "CAP-OUT-012", pack(code, key, binding.id, 2))
    assert call(client, auth, APPLY, data).status_code == 409
    ok(client, auth, "CAP-OUT-012", pack(code, key, packed["binding_id"], 2, unload=True))
    assert call(client, auth, APPLY, data).status_code == 409
    ok(client, auth, APPLY, request(client, auth, key))
    assert snapshot(db, stage, identity)[:2] == (0, 0)
    assert snapshot(db, scene["bin"], identity)[:2] == (10, 6)
    assert pick_ship(db, client, auth, key, stage, 6, 6).state == "shipped"
    assert facts(db, scene)[:2] == (4, 0)
    assert not outbound_service.outbound_invariant_violations(db)


def test_two_lines_rollback_after_movements(db, scene):
    client, auth, key, task = setup_pick(db, scene)
    for no in (1, 2):
        ok(client, auth, "CAP-OUT-004", {"task_id": task, "line_no": no})
    ok(client, auth, "CAP-OUT-004", {"task_id": task})
    before = facts(db, scene)
    data = request(client, auth, key)
    assert len(data["observed"]) == 2
    assert call(client, auth, APPLY, data | {"observed": data["observed"][:1]}).status_code == 422
    db.execute(text(f"ALTER TABLE outbound_disposition ADD CONSTRAINT test_return_{key} CHECK (order_id <> {key})"))
    db.commit()
    try:
        assert call(client, auth, APPLY, data).status_code == 409
        assert facts(db, scene) == before
        assert not db.scalar(select(OutboundDisposition.id).where(OutboundDisposition.order_id == key))
        assert [line.picked_qty for line in db.get(OutboundOrder, key).lines] == [4, 3]
    finally:
        db.rollback()
        db.execute(text(f"ALTER TABLE outbound_disposition DROP CONSTRAINT test_return_{key}"))
        db.commit()
    ok(client, auth, APPLY, data)
    assert facts(db, scene) == (10, 7, before[2] + 4)
    assert [line.picked_qty for line in db.get(OutboundOrder, key).lines] == [0, 0]
    assert not inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)


def test_original_hu_round_trip_and_fresh_claim(db, scene):
    from factoryflow.domain.hu import HandlingUnit

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    identity = _stocked(db, client, auth, scene, 6)
    hu_id = ok(client, auth, "CAP-WEB-016", {
        "action": "create", "code": uniq("HU"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id})["hu_id"]
    ok(client, auth, "CAP-WEB-016", {"action": "load", "hu_id": hu_id,
        "location_id": scene["bin"].id, "identity_id": identity.id, "qty": "6", "command_ref": uniq("load")})
    key, binding = pick(db, scene, client, auth, stage, 6)
    assert binding.hu_id == hu_id
    hu = db.get(HandlingUnit, hu_id)
    assert hu.location_id == stage.id
    data = request(client, auth, key)
    observed, = data["observed"]
    assert observed["hu_code"] == hu.code
    wrong = data | {"observed": [observed | {"hu_code": "其他托盘"}]}
    assert call(client, auth, APPLY, wrong).status_code == 409
    before = facts(db, scene)
    ok(client, auth, APPLY, data)
    assert facts(db, scene) == (6, 6, before[2] + 2)
    assert hu.location_id == scene["bin"].id
    assert pick_ship(db, client, auth, key, stage, 6, 6).state == "shipped"
    assert facts(db, scene)[:2] == (0, 0)
    assert not inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)


def test_locked_target_refuses_over_capacity_and_retries(db, scene):
    client, auth, stage, identity, key, binding = prepare(db, scene)
    data = request(client, auth, key)
    target = scene["bin"]
    target.capacity, target.capacity_uom = D(9), "EA"
    db.commit()
    before = facts(db, scene)
    preview = call(client, auth, PREVIEW, {"order_id": key})
    assert preview.status_code == 422 and "PLACEMENT_VIOLATION" in preview.text
    response = call(client, auth, APPLY, data)
    assert response.status_code == 422 and "PLACEMENT_VIOLATION" in response.text
    assert facts(db, scene) == before
    assert snapshot(db, stage, identity)[:2] == (6, 6)
    target.capacity = D(10)
    db.commit()
    ok(client, auth, APPLY, data)
    assert facts(db, scene) == (10, 6, before[2] + 2)
    assert snapshot(db, scene["bin"], identity)[:2] == (10, 6)


def test_draft_waits_behind_putback_and_cannot_consume_released_binding(engine, db, scene):
    from time import monotonic
    from factoryflow.services.locks import RESERVATION_LOCK_NS, acquire_scope_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth, stage, identity, key, binding = prepare(db, scene)
    data = request(client, auth, key)
    other = http(db)
    wh = scene["wh"].id
    acquire_scope_lock(db, wh)
    holder = _pid_of(db)
    workers = []
    try:
        for args in [(client, auth, APPLY, data), (other, auth, "CAP-WEB-010", draft(key, binding.id, 6))]:
            workers.append(_start(lambda params=args: call(*params)))
            deadline = monotonic() + 15
            while True:
                locks = _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=wh, holder_pid=holder)
                if len(set(locks["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, locks
    finally:
        db.commit()
    for worker, outcome in workers:
        worker.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [o["value"].status_code for _, o in workers] == [200, 409]
    assert snapshot(db, stage, identity)[:2] == (0, 0)
    assert snapshot(db, scene["bin"], identity)[:2] == (10, 6)
    assert binding.state == "released"
    from factoryflow.domain.outbound import Shipment

    assert not db.scalar(select(Shipment.id).where(Shipment.outbound_order_id == key))


def test_preview_and_apply_reject_frozen_target_and_scope_loss_after_retry(db, scene):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import set_scopes
    from factoryflow.services import reservation_service

    client, auth, stage, identity, key, binding = prepare(db, scene)
    data = request(client, auth, key)
    before = facts(db, scene)
    hold = reservation_service.create_hold(db, scope="identity", qty="1", uom="EA", reason_code="check",
        responsible="inspection", location_id=scene["bin"].id, identity_id=identity.id)
    db.commit()
    assert call(client, auth, PREVIEW, {"order_id": key}).status_code == 409
    response = call(client, auth, APPLY, data)
    assert response.status_code == 409 and "冻结" in response.text
    assert facts(db, scene) == before
    reservation_service.release_hold(db, hold_id=hold.id)
    db.commit()
    body = {"command_ref": uniq("PB"), "payload": data}
    path = "/v1/capabilities/" + APPLY
    assert client.post(path, headers=auth, json=body).status_code == 200
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == body["command_ref"]))
    set_scopes(db, code=actor, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post(path, headers=auth, json=body).status_code == 404
    assert facts(db, scene) == (10, 6, before[2] + 2)
