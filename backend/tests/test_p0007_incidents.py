"""真实入位后隔离、复核、核销和现场处置。"""
from decimal import Decimal

from sqlalchemy import select

from factoryflow.domain.incident import StockIncident
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.returns import ReverseDocument
from factoryflow.security.authorization import DataScope
from factoryflow.services import incident_service
from test_p00051_capability_http_matrix import approve_via_http, call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked
from test_p0007_document_review import ok
from test_p0007_putaway import after_wait

READ, WRITE, DECIDE, SCRAP = "CAP-INC-001", "CAP-INC-002", "CAP-INC-003", "CAP-RET-004"


def setup(db, scene):
    client, auth = http(db), operator(db, scene)
    identity = _stocked(db, client, auth, scene, 10)
    return client, auth, {"action": "report", "reference": uniq("loss"), "stage": "storage",
                          "category": "damage", "location_id": scene["bin"].id, "identity_id": identity.id,
                          "owner_id": scene["ox"].id, "warehouse_id": scene["wh"].id, "qty": "4",
                          "note": "外包装破损", "evidence": "现场照片一"}


def stock(db, body):
    db.expire_all()
    bal = db.scalar(select(StockBalance).where(StockBalance.identity_id == body["identity_id"],
                                               StockBalance.location_id == body["location_id"]))
    ledger = list(db.scalars(select(StockLedger.qty_change).where(
        StockLedger.identity_id == body["identity_id"], StockLedger.movement_type == "scrap")))
    return bal.on_hand, bal.held, bal.reserved, ledger


def step(row, action):
    return {"incident_id": row["id"], "version": row["version"], "action": action,
            "note": "现场确认" if action != "dispose" else "交授权回收方", "evidence": "签收记录"}


def detail(client, auth, row):
    result = ok(client, auth, READ, {"incident_id": row["id"]})
    assert result["total"] == 1
    return result["rows"][0]


def test_scope_responsibility_no_manual_release_recovery(db, scene):
    client, auth, body = setup(db, scene)
    other, lead = operator(db, scene, owner=scene["oy"].id), operator(db, scene)
    assert call(client, other, WRITE, body).status_code == 404
    assert call(client, auth, WRITE, dict(body, qty="11")).status_code == 409
    command = {"command_ref": uniq("cmd"), "payload": body}
    first = client.post("/v1/capabilities/" + WRITE, headers=auth, json=command)
    assert first.status_code == 200, first.text
    row = first.json()["result"]
    replay = client.post("/v1/capabilities/" + WRITE, headers=auth, json=command)
    assert replay.json()["replayed"] and row == replay.json()["result"]
    assert call(client, auth, WRITE, body).status_code == 409
    assert ok(client, other, READ, {"search": body["reference"]}) == {"total": 0, "rows": []}
    assert call(client, other, WRITE, step(row, "take")).status_code == 404
    assert call(client, auth, WRITE, step(row, "recover")).status_code == 409
    hold = db.get(StockIncident, row["id"]).hold_id
    for extra in ({}, {"qty": "1"}):
        assert call(client, auth, "CAP-IE-002", {"action": "release", "hold_id": hold, **extra}).status_code == 409
    assert stock(db, body) == (10, 4, 0, [])
    ok(client, auth, WRITE, dict(body, reference=uniq("other"), qty="3"))
    assert call(client, auth, WRITE, dict(body, reference=uniq("extra"))).status_code == 409
    agent = operator(db, scene)
    taken = ok(client, agent, WRITE, step(row, "take"))
    assert call(client, auth, WRITE, step(taken, "investigate")).status_code == 403
    investigated = ok(client, agent, WRITE, step(taken, "investigate"))
    for who in (auth, agent):
        assert call(client, who, DECIDE, step(investigated, "restore")).status_code == 403
    cleared = ok(client, lead, DECIDE, step(investigated, "restore"))
    assert stock(db, body) == (10, 7, 0, [])
    recovered = ok(client, agent, WRITE, step(cleared, "recover"))
    assert stock(db, body) == (10, 3, 0, [])
    closed = ok(client, agent, WRITE, step(recovered, "close"))
    assert call(client, agent, WRITE, step(closed, "take")).status_code == 409
    assert [e["action"] for e in detail(client, auth, row)["history"]] == [
        "report", "take", "investigate", "restore", "recover", "close"]


def test_scrap_separate_approval_stale_grant_real_disposal(db, scene):
    client, auth, body = setup(db, scene)
    lead = operator(db, scene)
    row = ok(client, auth, WRITE, body)

    def decide(current):
        facts = ok(client, auth, WRITE, step(current, "investigate"))
        result = ok(client, lead, DECIDE, step(facts, "scrap"))
        payload = detail(client, auth, result)["scrap"]
        approval, _ = approve_via_http(db, client, scene, auth, SCRAP, payload)
        return result, payload, approval

    decision, old, old_grant = decide(row)
    reopened = ok(client, lead, DECIDE, step(decision, "reject"))
    current, payload, grant = decide(reopened)
    assert detail(client, auth, current)["resume_id"] == grant
    assert detail(client, lead, current)["resume_id"] is None
    assert old["doc_no"] != payload["doc_no"]
    assert call(client, auth, SCRAP, old, approval=old_grant).status_code == 404
    refused = call(client, auth, SCRAP, payload)
    assert refused.status_code == 400 and refused.json()["error"] == "approval_invalid"
    wrong = dict(payload, lines=[dict(payload["lines"][0], qty="5")])
    fake, _ = approve_via_http(db, client, scene, auth, SCRAP, wrong)
    assert call(client, auth, SCRAP, wrong, approval=fake).status_code == 409
    assert stock(db, body) == (10, 4, 0, [])
    from factoryflow.approvals import ApiCommand
    ref = uniq("writeoff")
    request = {"payload": payload, "command_ref": ref, "approval_token": grant}
    response = client.post("/v1/capabilities/" + SCRAP, headers=auth, json=request)
    assert response.status_code == 200, response.text
    command = db.scalar(select(ApiCommand).where(ApiCommand.command_ref == ref))
    assert set(command.required_permissions) == {*incident_service.WRITE, "return.scrap"}
    assert client.post("/v1/capabilities/" + SCRAP, headers=auth, json=request).json()["replayed"]
    posted = detail(client, auth, row)
    assert posted["state"] == "posted" and posted["version"] == current["version"] + 1
    doc = db.get(ReverseDocument, posted["document_id"])
    assert doc.state == "posted" and doc.approval_grant_id == grant and doc.doc_no == posted["document"]
    refused = call(client, auth, SCRAP, payload, approval=grant)
    assert refused.status_code == 400 and refused.json()["error"] == "approval_invalid"
    assert call(client, auth, WRITE, step(posted, "close")).status_code == 409
    disposed = ok(client, auth, WRITE, step(posted, "dispose"))
    assert ok(client, auth, WRITE, step(disposed, "close"))["state"] == "closed"
    assert stock(db, body) == (6, 0, 0, [Decimal("-4")])


def test_real_lock_refresh_rollback_and_version(db, scene, engine):
    client, auth, body = setup(db, scene)
    row = ok(client, auth, WRITE, body)
    actor = detail(client, auth, row)["reporter"]
    scope = DataScope(frozenset({body["warehouse_id"]}), frozenset({body["owner_id"]}))
    change = step(row, "investigate")
    incident_service.change(db, scope, actor, dict(body, reference=uniq("rollback")))
    assert stock(db, body) == (10, 8, 0, [])
    db.rollback()
    assert stock(db, body) == (10, 4, 0, [])
    incident_service.change(db, scope, actor, change)
    after_wait(engine, db, lambda: call(client, auth, WRITE, change))
    assert detail(client, auth, row)["version"] == 2


def test_count_over_partial_hold_cannot_spend_approval(db, scene):
    from factoryflow.approvals import ApprovalRequest
    from factoryflow.domain.counting import CountScope

    client, auth, body = setup(db, scene)
    row = ok(client, auth, WRITE, body)
    facts = ok(client, auth, WRITE, step(row, "investigate"))
    ok(client, operator(db, scene), DECIDE, step(facts, "scrap"))
    payload = detail(client, auth, row)["scrap"]
    grant, _ = approve_via_http(db, client, scene, auth, SCRAP, payload)
    count = ok(client, auth, "CAP-CNT-001", {"plan_no": uniq("cnt"), "warehouse_id": body["warehouse_id"],
                                           "locations": [body["location_id"]]})
    active = db.scalar(select(CountScope).where(CountScope.plan_id == count["plan_id"]))
    assert active.state == "active" and active.hold_id is None
    rejected = call(client, auth, SCRAP, payload, approval=grant)
    assert rejected.status_code == 409, rejected.status_code
    assert stock(db, body) == (10, 4, 0, [])
    assert not db.scalar(select(ReverseDocument.id).where(ReverseDocument.doc_no == payload["doc_no"]))
    assert db.scalar(select(ApprovalRequest.status).where(ApprovalRequest.approval_id == grant)) == "approved"
    assert call(client, auth, WRITE, dict(body, reference=uniq("second"))).status_code == 409
    ok(client, auth, "CAP-CNT-011", {"plan_id": count["plan_id"], "close": False, "reason": "撤销并重排盘点"})
    assert call(client, auth, SCRAP, payload, approval=grant).status_code == 200
    assert stock(db, body) == (6, 0, 0, [Decimal("-4")])


def test_hu_override_cannot_move_incident(db, scene):
    import pytest
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.errors import ConflictError
    from factoryflow.services import hu_service
    from test_p0007_putaway import start, queue, claim, confirm

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id, warehouse_id=scene["wh"].id)
    db.commit()
    client, auth, _, receipt = start(db, scene)
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": "10",
        "command_ref": uniq("arrived"), "hu_allocations": [{"hu_id": hu.id, "qty": "10"}]})
    task = claim(client, auth, scene, queue(db, receipt))
    ok(client, auth, "CAP-TASK-008", {"task_id": task, "assignee": "clerk"})
    confirm(client, auth, scene, task, 1, 10)
    ok(client, auth, "CAP-PA-005", {"task_id": task})
    item = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id))
    body = {"action": "report", "reference": uniq("loss"), "stage": "storage", "category": "packaging",
            "identity_id": item.id, "location_id": scene["bin"].id, "owner_id": scene["ox"].id,
            "warehouse_id": scene["wh"].id, "qty": "3", "note": "托盘损坏", "evidence": "拍照记录"}
    row = ok(client, auth, WRITE, body)
    assert detail(client, auth, row)["hu"] == hu.code
    db.expire_all()
    with pytest.raises(ConflictError, match="异常保护"):
        hu_service.move(db, hu=hu, to_location_id=scene["bin2"].id, command_ref=uniq("move"),
                        allow_held=True, reason="移库")
    db.rollback()
    assert stock(db, body) == (10, 3, 0, [])
    assert hu.location_id == body["location_id"]
