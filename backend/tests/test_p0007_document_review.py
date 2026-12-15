"""按真实仓库、货主和人员验证两类下达。"""
from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.document_review import DocumentReview
from factoryflow.domain.errors import ConflictError
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.outbound import OutboundAllocationCommand
from factoryflow.identity import (
    AppRole, create_principal, create_role, grant_role, login, set_scopes,
)
from factoryflow.services import wave_service
from test_p00051_capability_http_matrix import PASSWORD, call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage


def ok(client, auth, cap, payload):
    response = call(client, auth, cap, payload)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def approver(db, scene, *, other=False):
    user, role = uniq("sign"), uniq("role")
    create_principal(db, code=user, kind="user", password=PASSWORD)
    create_role(db, code=role, permissions={"approval.read", "approval.decide"})
    grant_role(db, code=user, role_code=role)
    set_scopes(db, code=user, warehouse_ids={scene["wh"].id},
               owner_ids={scene["oy" if other else "ox"].id})
    db.commit()
    token = login(db, code=user, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}, db.scalar(select(AppRole.id).where(AppRole.code == role))


def rule(scene, roles, kind="inbound"):
    return {"kind": kind, "warehouse_id": scene["wh"].id,
            "owner_id": scene["ox"].id, "role_ids": roles}


def preview(client, auth, spec):
    impact = ok(client, auth, "CAP-DOC-005", {**spec, "action": "preview"})
    return {**spec, "version": impact["version"], "digest": impact["digest"], "reason": "组织变更"}


def configure(client, auth, spec):
    return ok(client, auth, "CAP-DOC-006", preview(client, auth, spec))


def inbound(scene, qty="10", dispatch=False):
    return {"order_no": uniq("IN"), "warehouse_id": scene["wh"].id, "dispatch": dispatch,
            "owner_id": scene["ox"].id,
            "lines": [{"product_id": scene["product"].id, "expected_qty": qty}]}


def submit_payload(client, auth, key, action="submit", *, outbound=False):
    result = ok(client, auth, "CAP-DOC-008" if outbound else "CAP-DOC-007", {"document_id": key})
    return {"action": action, "document_id": key, "revision": result["revision"],
            "digest": result["digest"], "rule_version": result["rule_version"]}


def decision(review, action="approve"):
    return {"review_id": review["id"], "step": review["step"],
            "digest": review["digest"], "note": "已核实单据", "action": action}


def test_conditional_two_step_authority_and_execution(db, scene):
    client, author = http(db), operator(db, scene)
    first, r1 = approver(db, scene)
    last, r2 = approver(db, scene)
    spec = dict(rule(scene, [r1, r2]), min_qty="5", uom="EA")
    applied = configure(client, author, spec)
    assert applied["version"] == 1
    assert ok(client, author, "CAP-IN-006", inbound(scene, "4", True))["state"] == "open"
    direct = inbound(scene, "5", True)
    assert call(client, author, "CAP-IN-006", direct).status_code == 409
    assert not db.scalar(select(InboundOrder).where(InboundOrder.order_no == direct["order_no"]))
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    dispatch = {"inbound_order_id": key}
    assert call(client, author, "CAP-WEB-013", dispatch).status_code == 409
    review = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    assert review["step"] == 1 and review["state"] == "pending"
    assert call(client, author, "CAP-DOC-004", decision(review)).status_code == 404
    assert ok(client, last, "CAP-DOC-001", {"view": "pending"})["total"] == 0
    waiting = ok(client, first, "CAP-DOC-001", {"view": "pending", "limit": 1})
    assert waiting["total"] == 1 and waiting["rows"][0]["lines"][0]["qty"] == "10.0000"
    next_step = ok(client, first, "CAP-DOC-004", decision(review))
    assert next_step["state"] == "pending" and next_step["step"] == 2
    assert call(client, first, "CAP-DOC-004", decision(next_step)).status_code == 404
    assert call(client, author, "CAP-WEB-013", dispatch).status_code == 409
    assert ok(client, last, "CAP-DOC-004", decision(next_step))["state"] == "approved"
    db.expire_all()
    assert db.get(InboundOrder, key).state == "draft"
    assert ok(client, author, "CAP-WEB-013", dispatch)["state"] == "open"
    record = ok(client, author, "CAP-DOC-007", {"document_id": key})["history"][0]
    assert record["state"] == "executed"
    assert [e["action"] for e in record["history"]] == ["submit", "approve", "approve", "execute"]
    assert len(set(e["actor"] for e in record["history"])) == 3
    assert ok(client, first, "CAP-DOC-001", {"view": "processed"})["total"] == 1


def test_revisions_scope_content_and_stale_impact(db, scene):
    client, author = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    outside = operator(db, scene, owner=scene["oy"].id)
    spec = rule(scene, [role])
    configure(client, author, spec)
    stale = preview(client, author, spec)
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    assert call(client, author, "CAP-DOC-006", stale).status_code == 409
    assert call(client, outside, "CAP-DOC-007", {"document_id": key}).status_code == 404
    for action, state in (("submit", "pending"), ("remind", "pending"), ("withdraw", "withdrawn")):
        result = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key, action))
        assert result["state"] == state
    second = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    assert second["revision"] == 2
    assert ok(client, reviewer, "CAP-DOC-004", decision(second, "reject"))["state"] == "rejected"
    third = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    ok(client, reviewer, "CAP-DOC-004", decision(third))
    db.get(InboundOrder, key).lines[0].expected_qty = Decimal("11")
    db.commit()
    assert call(client, author, "CAP-WEB-013", {"inbound_order_id": key}).status_code == 409
    fourth = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    assert fourth["revision"] == 4
    assert configure(client, author, dict(spec, min_lines=2))["invalidations"] == 1
    assert call(client, reviewer, "CAP-DOC-004", decision(fourth)).status_code == 404
    assert ok(client, author, "CAP-WEB-013", {"inbound_order_id": key})["state"] == "open"


def test_outbound_direct_and_wave_require_same_review(db, scene):
    client, author = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    stage = _stage(db, scene)
    configure(client, author, rule(scene, [role], "outbound"))
    key = ok(client, author, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "3"}]})["order_id"]
    allocation = {"order_id": key, "command_ref": uniq("alloc")}
    assert call(client, author, "CAP-OUT-002", allocation).status_code == 409
    wave = wave_service.create_wave(db, warehouse_id=scene["wh"].id,
                                    owner_id=scene["ox"].id, wave_no=uniq("WAVE"))
    wave_service.add_orders(db, wave_id=wave.id, order_ids=[key])
    db.commit()
    with pytest.raises(ConflictError, match="业务审批"):
        wave_service.release(db, wave_id=wave.id, staging_location_id=stage.id)
    db.rollback()
    assert not db.scalar(select(OutboundAllocationCommand).where(
        OutboundAllocationCommand.outbound_order_id == key))
    request = ok(client, author, "CAP-DOC-003", submit_payload(client, author, key, outbound=True))
    ok(client, reviewer, "CAP-DOC-004", decision(request))
    ok(client, author, "CAP-OUT-002", allocation)
    assert db.get(DocumentReview, request["id"]).state == "executed"


def test_pending_cancel_invalidates_and_cannot_be_decided(db, scene):
    client, author = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    stage = _stage(db, scene)
    configure(client, author, rule(scene, [role], "outbound"))
    key = ok(client, author, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "3"}]})["order_id"]
    request = ok(client, author, "CAP-DOC-003", submit_payload(client, author, key, outbound=True))
    assert ok(client, author, "CAP-OUT-008", {"order_id": key, "reason": "客户撤销"})["state"] == "cancelled"
    assert ok(client, reviewer, "CAP-DOC-001", {"view": "pending"})["total"] == 0
    assert call(client, reviewer, "CAP-DOC-004", decision(request)).status_code == 404
    state = ok(client, author, "CAP-DOC-008", {"document_id": key})
    assert state["history"][0]["history"][-1]["action"] == "invalidate"
    assert state["state"] == "invalidated" and not state["can_submit"]


def test_own_requests_only_replay_and_scope_loss(db, scene):
    from factoryflow.approvals import ApiCommand

    client, author = http(db), operator(db, scene, permissions={"inbound.read", "inbound.write"})
    admin = operator(db, scene)
    reviewer, role = approver(db, scene)
    configure(client, admin, rule(scene, [role]))
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    body = {"command_ref": uniq("submit"), "payload": submit_payload(client, author, key)}
    path = "/v1/capabilities/CAP-DOC-002"
    submitted = client.post(path, headers=author, json=body)
    assert submitted.status_code == 200, submitted.text
    replay = client.post(path, headers=author, json=body)
    assert replay.status_code == 200 and replay.json()["replayed"]
    assert replay.json()["result"] == submitted.json()["result"]
    assert call(client, author, "CAP-DOC-001", {"view": "pending"}).status_code == 404
    own = ok(client, author, "CAP-DOC-007", {"view": "mine", "limit": 1})
    assert own["total"] == 1 and len(own["rows"][0]["history"]) == 1
    assert ok(client, admin, "CAP-DOC-007", {"view": "mine"})["total"] == 0
    assert call(client, author, "CAP-DOC-008", {"view": "mine"}).status_code == 404
    assert ok(client, reviewer, "CAP-DOC-001", {"view": "pending", "offset": 1}) == {"rows": [], "total": 1}
    person = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == body["command_ref"]))
    set_scopes(db, code=person, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post(path, headers=author, json=body).status_code == 404
    assert ok(client, author, "CAP-DOC-007", {"view": "mine"}) == {"rows": [], "total": 0}


@pytest.mark.parametrize("first", ["withdraw", "approve"])
def test_withdraw_and_decide_serialize(engine, db, scene, first):
    from time import monotonic
    from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, author = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    configure(client, author, rule(scene, [role]))
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    request = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    actions = [(http(db), author, "CAP-DOC-002", submit_payload(client, author, key, "withdraw")),
               (http(db), reviewer, "CAP-DOC-004", decision(request))]
    if first == "approve":
        actions.reverse()
    workers = []
    acquire_admin_lock(db)
    pid = _pid_of(db)
    try:
        for args in actions:
            workers.append(_start(lambda a=args: call(*a)))
            deadline = monotonic() + 15
            while True:
                state = _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=pid)
                if len(set(state["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, state
    finally:
        db.commit()
    for thread, result in workers:
        thread.join(timeout=20)
        assert result.get("result") == "ok", result
    assert [o["value"].status_code for _, o in workers] == [200, 404 if first == "withdraw" else 403]
    record = ok(client, author, "CAP-DOC-007", {"document_id": key})
    assert record["state"] == ("withdrawn" if first == "withdraw" else "approved")
    assert [e["action"] for e in record["history"][0]["history"]] == ["submit", first]
    assert db.get(InboundOrder, key).state == "draft"


def test_role_revocation_makes_pending_ineligible_and_recovery_is_explicit(db, scene):
    from factoryflow.identity import set_role_active

    client, author = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    backup, other_role = approver(db, scene)
    spec = rule(scene, [role])
    configure(client, author, spec)
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    request = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    current = db.get(AppRole, role)
    set_role_active(db, code=current.code, active=False, expected_version=current.version)
    db.commit()
    assert call(client, reviewer, "CAP-DOC-004", decision(request)).status_code == 404
    assert call(client, author, "CAP-DOC-005", {**spec, "action": "preview"}).status_code == 409
    assert call(client, author, "CAP-WEB-013", {"inbound_order_id": key}).status_code == 409
    assert configure(client, author, rule(scene, [other_role]))["invalidations"] == 1
    fresh = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    assert fresh["revision"] == 2
    assert ok(client, backup, "CAP-DOC-004", decision(fresh))["state"] == "approved"
