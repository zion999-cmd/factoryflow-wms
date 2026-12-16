"""按真实封箱、发运绑定和 PostgreSQL 等锁验证复核与装卸。"""
from time import monotonic

from sqlalchemy import select

from factoryflow.audit import AuditEvent
from factoryflow.domain.outbound import OutboundOrder, ShipmentCheck
from factoryflow.domain.models import InventoryIdentity
from factoryflow.services import inventory_service, outbound_service
from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_packing import draft, ok, open_box, pack, pick, snapshot
from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

CHECK, SHIP = "CAP-OUT-019", "CAP-OUT-005"


def prepared(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 10)
    key, binding = pick(db, scene, client, auth, stage, 4, dispatch_mode="checked")
    code, hu = open_box(db, scene, client, auth)
    packed = ok(client, auth, "CAP-OUT-012", pack(code, key, binding.id, 2))
    inside = db.get(InventoryIdentity, packed["to_identity_id"])
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    request = draft(key, packed["binding_id"], 2)
    request["lines"].append({"binding_id": binding.id, "qty": "2"})
    sid = ok(client, auth, "CAP-WEB-010", request)["shipment_id"]
    ok(client, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    sku = scene["product"].sku
    observed = [{"line_no": 1, "sku": sku, "qty": "2", "packing_code": code, "hu_code": hu.code},
                {"line_no": 2, "sku": sku, "qty": "2.00"}]
    verify = {"shipment_id": sid, "action": "verify", "revision": 0, "observed": observed}
    load = {"shipment_id": sid, "action": "load", "revision": 1, "transport_ref": uniq("TR")}
    return client, auth, stage, inside, key, verify, load


def test_check_full_contents_then_load_once_and_ship(db, scene):
    client, auth, stage, inside, key, verify, load = prepared(db, scene)
    sid = verify["shipment_id"]
    shipment = {"shipment_id": sid, "check_revision": 0}
    before = snapshot(db, stage, inside)
    assert before[:2] == (2, 2)
    assert call(client, operator(db, scene, owner=scene["oy"].id), CHECK, verify).status_code == 404
    assert call(client, auth, SHIP, shipment).status_code == 409
    assert call(client, auth, CHECK, load | {"revision": 0}).status_code == 409
    a, b = verify["observed"]
    for rows in [[a], [a, a], [a, b | {"qty": "2.0001"}], [a | {"sku": "错物"}, b],
                 [a | {"hu_code": "错载具"}, b], [a | {"packing_code": "错箱"}, b],
                 [a, b | {"lot_code": "错批次"}], [a, b | {"serial_no": "错序列"}]]:
        assert call(client, auth, CHECK, verify | {"observed": rows}).status_code == 409
    assert latest_events(db, sid) == []
    first = ok(client, auth, CHECK, verify)
    assert first["revision"] == 1
    shipment["check_revision"] = 1
    assert call(client, auth, SHIP, shipment).status_code == 409
    body = {"payload": load, "command_ref": uniq("truck")}
    for duplicate in (False, True):
        response = client.post("/v1/capabilities/" + CHECK, headers=auth, json=body)
        assert response.status_code == 200, response.text
        reply = response.json()
        assert reply["status"] == "succeeded" and reply["command_ref"] == body["command_ref"]
        assert reply["result"]["revision"] == 2
        if duplicate:
            assert reply["replayed"] is True
        else:
            assert "replayed" not in reply and reply["contract"] == CHECK
    assert call(client, auth, CHECK, load).status_code == 409
    assert call(client, auth, SHIP, shipment).status_code == 409
    assert call(client, auth, SHIP, {"shipment_id": sid}).status_code == 409
    shipment["check_revision"] = 2
    assert call(client, auth, SHIP, shipment | {"action": "cancel_draft", "reason": "取消"}).status_code == 409
    assert snapshot(db, stage, inside) == before
    for duplicate in (False, True):
        assert ok(client, auth, SHIP, shipment)["replayed"] is duplicate
        assert snapshot(db, stage, inside) == (0, 0, before[2] + 2)
    order = db.get(OutboundOrder, key)
    assert order.state == "shipped" and order.lines[0].shipped_qty == 4
    result = ok(client, auth, "CAP-WEB-002", {"search": order.order_no})["rows"][0]
    assert result["dispatch_mode"] == "checked"
    history = result["shipments"][0]["checks"]
    assert [e["action"] for e in history] == ["verify", "load"]
    assert history[0]["observed"] == verify["observed"] and history[1]["transport_ref"] == load["transport_ref"]
    assert db.scalars(select(AuditEvent.actor_id).where(
        AuditEvent.action == "shipment.load", AuditEvent.entity_id == str(sid))).one() == first["actor"]
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []
    assert outbound_service.outbound_invariant_violations(db) == []


def latest_events(db, sid):
    db.expire_all()
    return list(db.scalars(select(ShipmentCheck.action).where(
        ShipmentCheck.shipment_id == sid).order_by(ShipmentCheck.revision)))


def test_unload_invalidates_verification(db, scene):
    client, auth, stage, inside, key, verify, load = prepared(db, scene)
    sid = verify["shipment_id"]
    before = snapshot(db, stage, inside)
    ok(client, auth, CHECK, verify)
    ok(client, auth, CHECK, load)
    unload = load | {"action": "unload", "revision": 2, "note": "车辆故障，现场物料已全部卸回"}
    for change in [{"transport_ref": "错误交接单"}, {"note": "  "}]:
        assert call(client, auth, CHECK, unload | change).status_code == 422
    ok(client, auth, CHECK, unload)
    assert call(client, auth, SHIP, {"shipment_id": sid, "check_revision": 3}).status_code == 409
    assert call(client, auth, CHECK, load | {"revision": 3}).status_code == 409
    ok(client, auth, CHECK, verify | {"revision": 3})
    old = {"shipment_id": sid, "check_revision": 0, "action": "cancel_draft", "reason": "重新分车"}
    assert call(client, auth, SHIP, old).status_code == 409
    ok(client, auth, SHIP, old | {"check_revision": 4})
    assert latest_events(db, sid) == ["verify", "load", "unload", "verify"]
    assert snapshot(db, stage, inside) == before
    assert db.get(OutboundOrder, key).lines[0].shipped_qty == 0


def test_two_actual_trucks_cannot_claim_one_shipment(engine, db, scene):
    client, auth, stage, inside, key, verify, load = prepared(db, scene)
    ok(client, auth, CHECK, verify)
    before = snapshot(db, stage, inside)
    other = http(db)
    acquire_admin_lock(db)
    holder = _pid_of(db)
    workers = []
    try:
        for args in [(client, auth, CHECK, load), (other, auth, CHECK, load | {"transport_ref": "另一辆车"})]:
            workers.append(_start(lambda params=args: call(*params)))
            deadline = monotonic() + 15
            while True:
                locks = _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=holder)
                if len(set(locks["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, locks
    finally:
        db.commit()
    for worker, outcome in workers:
        worker.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [o["value"].status_code for _, o in workers] == [200, 409]
    assert latest_events(db, load["shipment_id"]) == ["verify", "load"]
    assert db.scalar(select(ShipmentCheck.transport_ref).where(
        ShipmentCheck.shipment_id == load["shipment_id"], ShipmentCheck.action == "load")) == load["transport_ref"]
    assert snapshot(db, stage, inside) == before


def test_revoked_replay_and_transaction_rollback(db, scene):
    from factoryflow.identity import set_scopes
    from sqlalchemy import text

    client, auth, stage, inside, key, verify, load = prepared(db, scene)
    sid = verify["shipment_id"]
    before = snapshot(db, stage, inside)
    body = {"command_ref": uniq("VERIFY"), "payload": verify}
    path = "/v1/capabilities/" + CHECK
    db.execute(text(f"ALTER TABLE shipment_check ADD CONSTRAINT test_check_{sid} CHECK (shipment_id <> {sid})"))
    db.commit()
    try:
        assert client.post(path, headers=auth, json=body).status_code == 409
        assert latest_events(db, sid) == []
        assert snapshot(db, stage, inside) == before
    finally:
        db.rollback()
        db.execute(text(f"ALTER TABLE shipment_check DROP CONSTRAINT test_check_{sid}"))
        db.commit()
    response = client.post(path, headers=auth, json=body)
    assert response.status_code == 200
    set_scopes(db, code=response.json()["result"]["actor"], owner_ids={scene["oy"].id})
    db.commit()
    assert client.post(path, headers=auth, json=body).status_code == 404
    assert call(client, auth, CHECK, load).status_code == 404
    assert latest_events(db, sid) == ["verify"] and snapshot(db, stage, inside) == before


def test_checked_requirement_bound_to_signed_intent(db, scene):
    from test_p0007_document_review import approver, configure, decision, rule, submit_payload

    client, auth = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    configure(client, auth, rule(scene, [role], "outbound"))
    key = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("CHECK"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "dispatch_mode": "checked", "lines": [{"product_id": scene["product"].id, "qty": "1"}]})["order_id"]
    request = ok(client, auth, "CAP-DOC-003", submit_payload(client, auth, key, outbound=True))
    assert request["dispatch_mode"] == "checked"
    ok(client, reviewer, "CAP-DOC-004", decision(request))
    db.get(OutboundOrder, key).dispatch_mode = "direct"
    db.commit()
    response = call(client, auth, "CAP-OUT-002", {"order_id": key, "command_ref": uniq("alloc")})
    assert response.status_code == 409 and "审批" in response.text


def test_old_truck_cannot_post_replacement_load(db, scene):
    client, auth, stage, inside, key, verify, load = prepared(db, scene)
    before = snapshot(db, stage, inside)
    for action in (verify, load, load | {"action": "unload", "revision": 2, "note": "换车"},
                   verify | {"revision": 3}, load | {"revision": 4, "transport_ref": "替换车辆"}):
        ok(client, auth, CHECK, action)
    request = {"shipment_id": load["shipment_id"], "check_revision": 2}
    result = call(client, auth, SHIP, request)
    assert result.status_code == 409 and "版本" in result.text
    assert snapshot(db, stage, inside) == before
    assert ok(client, auth, SHIP, request | {"check_revision": 5})["state"] == "shipped"
    assert snapshot(db, stage, inside) == (0, 0, before[2] + 2)
