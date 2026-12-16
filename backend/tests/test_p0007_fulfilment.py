"""交期、履约、跟进与权限验证。通过可信入口创建真实业务事实。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.approvals import ApiCommand
from factoryflow.audit import AuditEvent
from factoryflow.domain.models import StockLedger, Warehouse
from factoryflow.domain.outbound import FulfilmentNote, OutboundOrder
from factoryflow.identity import set_scopes
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_document_review import approver, configure, decision, rule, submit_payload
from test_p0007_packing import draft, ok, open_box, pack, pick
from test_p0007_remaining import allocate, demand, reserve

READ = "CAP-OUT-015"
WRITE = "CAP-OUT-016"


def document(scene):
    return {"warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id, "order_no": uniq("DUE"),
            "lines": [{"product_id": scene["product"].id, "qty": "6"}],
            "priority": "urgent", "promised_at": "2020-07-01T08:00:00+08:00"}


def test_due_scope_order_exclusion_and_pagination(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    body = document(scene)
    assert call(client, auth, "CAP-OUT-001", {**body, "promised_at": "2026-01-01T12:00"}).status_code == 422
    key = ok(client, auth, "CAP-OUT-001", body)["order_id"]
    other = demand(client, auth, scene, stage, [3, 4])
    assert ok(client, auth, READ, {"limit": 1, "offset": 3})["total"] == 3
    row = ok(client, auth, READ, {"limit": 1})["rows"][0]
    assert row["order_id"] == key and row["overdue"] is True and row["priority"] == "urgent"
    assert D(row["other_unallocated"]) == 7 and D(row["unallocated"]) == 6
    assert row["held_since"] is None and row["reason"] is None
    assert ok(client, auth, READ, {"view": "late", "search": body["order_no"]})["total"] == 1
    window = {"promised_from": "2020-07-01T00:00:00Z", "promised_before": "2020-07-02T00:00:00Z"}
    assert ok(client, auth, READ, {**window, "status": "open"})["total"] == 1
    assert ok(client, auth, READ, {"promised_before": window["promised_from"]})["total"] == 0
    assert call(client, auth, READ, {**window, "promised_before": window["promised_from"]}).status_code == 422
    assert call(client, auth, READ, {"promised_from": "2020-07-01"}).status_code == 422
    result = ok(client, auth, READ, {"view": "unknown"})
    assert result["total"] == 2
    assert all(r["order_id"] == other and r["overdue"] is None and D(r["other_unallocated"]) == 6
               for r in result["rows"])
    assert ok(client, auth, READ, {"held_hours": 0})["total"] == 0
    wh = Warehouse(code=uniq("WH"), name="异仓")
    db.add(wh)
    db.commit()
    for denied in [operator(db, scene, owner=scene["oy"].id), operator(db, {**scene, "wh": wh})]:
        assert ok(client, denied, READ, {"limit": 1, "view": "all"})["total"] == 0
        assert call(client, denied, WRITE, {"order_id": key, "reason": "material",
                                           "note": "不可写入", "revision": 0}).status_code == 404
    assert call(client, auth, READ, {"owner_id": scene["oy"].id}).status_code == 404
    assert call(client, auth, READ, {"warehouse_id": wh.id}).status_code == 404


def test_active_slices_partial_pack_and_dispatch(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 10)
    key, binding = pick(db, scene, client, auth, stage, 4)
    code, _ = open_box(db, scene, client, auth)
    part = ok(client, auth, "CAP-OUT-012", pack(code, key, binding.id, 2))
    row = ok(client, auth, READ, {"order_id": key, "held_hours": 0})["rows"][0]
    assert [D(row[k]) for k in ("reserved", "unpicked", "staged", "packed", "remaining")] == [4, 0, 4, 2, 4]
    assert row["first_reserved_at"] == row["held_since"] == row["last_reserved_at"]
    assert 0 <= row["held_seconds"] and ok(client, auth, READ, {"held_hours": 24})["total"] == 0
    ok(client, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    sid = ok(client, auth, "CAP-WEB-010", draft(key, part["binding_id"], 2))["shipment_id"]
    ok(client, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
    row = ok(client, auth, READ, {"order_id": key})["rows"][0]
    assert [D(row[k]) for k in ("reserved", "shipped", "staged", "packed", "remaining")] == [2, 2, 2, 0, 2]
    next_key = demand(client, auth, scene, stage, [8])
    allocate(client, auth, next_key)
    row = ok(client, auth, READ, {"order_id": next_key})["rows"][0]
    assert D(row["awaiting_reservation"]) == 6 and D(row["unallocated"]) == 2
    reserve(client, auth, next_key)
    row = ok(client, auth, READ, {"order_id": next_key})["rows"][0]
    assert D(row["reserved"]) == D(row["unpicked"]) == 6 and D(row["awaiting_reservation"]) == 0
    demand(client, auth, scene, stage, [9])
    assert D(ok(client, auth, READ, {"order_id": next_key})["rows"][0]["review_ceiling"]) == 6
    assert D(ok(client, auth, READ, {"order_id": key})["rows"][0]["review_ceiling"]) == 0


def test_followup_replay_resolve_and_revocation(db, scene):
    client, auth = http(db), operator(db, scene)
    key = ok(client, auth, "CAP-OUT-001", document(scene))["order_id"]
    before = db.scalar(select(func.count()).select_from(StockLedger))
    payload = {"order_id": key, "reason": "transport", "revision": 0, "note": "承运人延误，已联系改约"}
    reader = operator(db, scene, permissions={"outbound.read"})
    assert call(client, reader, WRITE, payload).status_code == 404
    assert call(client, auth, WRITE, {**payload, "reason": "resolved"}).status_code == 409
    assert call(client, auth, WRITE, {**payload, "note": " "}).status_code == 422
    body = {"payload": payload, "command_ref": uniq("note")}
    path = "/v1/capabilities/" + WRITE
    sent = client.post(path, headers=auth, json=body)
    assert sent.status_code == 200, sent.text
    replay = client.post(path, headers=auth, json=body)
    assert replay.status_code == 200 and replay.json()["replayed"]
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == body["command_ref"]))
    row = ok(client, reader, READ, {"order_id": key})["rows"][0]
    assert row["responsible"] == actor and row["reason"] == "transport" and row["revision"] == 1
    assert call(client, auth, WRITE, payload).status_code == 409
    ok(client, auth, WRITE, {**payload, "reason": "resolved", "revision": 1, "note": "已改约"})
    row = ok(client, reader, READ, {"order_id": key})["rows"][0]
    assert row["reason"] is None and row["responsible"] is None
    assert [e["reason"] for e in row["history"]] == ["resolved", "transport"]
    assert len(db.scalars(select(AuditEvent).where(AuditEvent.action == "outbound.follow_up",
                                                    AuditEvent.actor_id == actor)).all()) == 2
    assert db.get(OutboundOrder, key).state == "open"
    assert before == db.scalar(select(func.count()).select_from(StockLedger))
    ok(client, auth, "CAP-OUT-008", {"order_id": key, "reason": "客户撤单"})
    assert call(client, auth, WRITE, {**payload, "revision": 2}).status_code == 409
    assert ok(client, reader, READ, {})["total"] == 0
    assert len(ok(client, reader, READ, {"view": "all"})["rows"][0]["history"]) == 2
    set_scopes(db, code=actor, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post(path, headers=auth, json=body).status_code == 404


def test_commitment_bound_to_review(db, scene):
    client, auth = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    configure(client, auth, rule(scene, [role], "outbound"))
    key = ok(client, auth, "CAP-OUT-001", document(scene))["order_id"]
    request = ok(client, auth, "CAP-DOC-003", submit_payload(client, auth, key, outbound=True))
    assert ok(client, auth, READ, {})["rows"][0]["awaiting_approval"]
    item = ok(client, reviewer, "CAP-DOC-001", {"view": "pending"})["rows"][0]
    assert item["priority"] == "urgent" and item["promised_at"] == "2020-07-01T00:00:00+00:00"
    db.get(OutboundOrder, key).priority = "normal"
    db.commit()
    assert call(client, reviewer, "CAP-DOC-004", decision(request)).status_code == 409


def test_competing_followups(engine, db, scene):
    from time import monotonic
    from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth = http(db), operator(db, scene)
    key = ok(client, auth, "CAP-OUT-001", document(scene))["order_id"]
    payload = {"order_id": key, "reason": "material", "revision": 0, "note": "等待到货"}
    clients = [http(db), http(db)]
    acquire_admin_lock(db)
    pid = _pid_of(db)
    workers = []
    try:
        for terminal in clients:
            workers.append(_start(lambda c=terminal: call(c, auth, WRITE, payload)))
            deadline = monotonic() + 15
            while True:
                state = _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=pid)
                if len(set(state["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, state
    finally:
        db.commit()
    for thread, outcome in workers:
        thread.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [o["value"].status_code for _, o in workers] == [200, 409]
    assert db.scalars(select(FulfilmentNote.revision).where(FulfilmentNote.order_id == key)).all() == [1]


def test_scope_recheck_on_document_link_and_wrong_owner_line_rolls_back(db, scene):
    from factoryflow.domain.models import Product

    client, auth = http(db), operator(db, scene)
    other = Product(sku=uniq("OTHER"), uom="EA", name="其他货主", owner_id=scene["oy"].id)
    db.add(other)
    db.commit()
    body = document(scene)
    for product_id, unit, status in [(other.id, "EA", 404), (scene["product"].id, "KG", 422)]:
        payload = {**body, "lines": [*body["lines"], {"product_id": product_id, "qty": "2", "uom": unit}]}
        assert call(client, auth, "CAP-OUT-001", payload).status_code == status
        assert not db.scalar(select(OutboundOrder.id).where(OutboundOrder.order_no == body["order_no"]))
    key = ok(client, auth, "CAP-OUT-001", body)["order_id"]
    denied = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, denied, "CAP-WEB-002", {"order_id": key})["total"] == 0
    assert ok(client, auth, "CAP-WEB-002", {"order_id": key})["rows"][0]["priority"] == "urgent"


def test_revoke_during_wait_prevents_note(engine, db, scene):
    from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth = http(db), operator(db, scene)
    body = {"command_ref": uniq("order"), "payload": document(scene)}
    key = client.post("/v1/capabilities/CAP-OUT-001", headers=auth, json=body).json()["result"]["order_id"]
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == body["command_ref"]))
    payload = {"order_id": key, "revision": 0, "reason": "material", "note": "待核实"}
    acquire_admin_lock(db)
    pid = _pid_of(db)
    worker, outcome = _start(lambda: call(client, auth, WRITE, payload))
    try:
        _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=pid)
        set_scopes(db, code=actor, owner_ids={scene["oy"].id})
        db.commit()
    finally:
        db.rollback()
    worker.join(timeout=20)
    assert outcome.get("result") == "ok" and outcome["value"].status_code == 404
    assert not db.scalar(select(FulfilmentNote).where(FulfilmentNote.order_id == key))
