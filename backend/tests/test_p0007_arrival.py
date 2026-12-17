"""分车通知、到货时间窗和实际收货。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from factoryflow.domain.inbound import ArrivalNotice, Receipt
from factoryflow.security.authorization import DataScope
from factoryflow.services import arrival_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p0007_document_review import inbound, ok
from test_p0007_putaway import after_wait
from test_p0007_receipt import accept, arrive, posted

READ, WRITE = "CAP-IN-015", "CAP-IN-014"


def setup(db, scene):
    client, auth = http(db), operator(db, scene)
    order = ok(client, auth, "CAP-IN-006", inbound(scene, dispatch=True))["inbound_order_id"]
    begin = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    data = dict(inbound_order_id=order, notice_no=uniq("ASN"), action="create",
                expected_at=begin.isoformat(), lines=[{"line_no": 1, "qty": "6"}])
    window = dict(dock_id=scene["dock"].id, window_end=(begin + timedelta(hours=1)).isoformat())
    return client, auth, data, window


def change(result, action, **props):
    return {k: result[k] for k in ("notice_id", "version", "inbound_order_id")} | dict(action=action, **props)


def test_plan_reschedule_and_check_in_then_receive(db, scene):
    client, auth, data, window = setup(db, scene)
    plan = ok(client, auth, WRITE, data)
    assert plan["state"] == "expected" and plan["receipt_id"] is None
    assert call(client, auth, WRITE, change(plan, "arrive", receipt_no=uniq("early"))).status_code == 409
    revise = change(plan, "revise", expected_at=data["expected_at"], reason="已确认卸货时间",
                    lines=data["lines"], **window)
    booked = ok(client, auth, WRITE, revise)
    assert booked["state"] == "scheduled" and booked["version"] == 2
    assert call(client, auth, WRITE, revise).status_code == 409
    assert posted(db, scene) == 0
    assert not db.scalar(select(Receipt).where(Receipt.inbound_order_id == data["inbound_order_id"]))
    number = uniq("REC")
    body = {"payload": change(booked, "arrive", receipt_no=number), "command_ref": uniq("check")}
    for again in (False, True):
        response = client.post("/v1/capabilities/" + WRITE, headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is again
    checked = response.json()["result"]
    assert checked["state"] == "arrived" and posted(db, scene) == 0
    assert db.scalar(select(func.count()).select_from(Receipt).where(
        Receipt.inbound_order_id == data["inbound_order_id"])) == 1
    assert call(client, auth, WRITE, change(checked, "cancel", reason="重复登记")).status_code == 409
    from test_p0007_receipt import detail

    assert call(client, auth, WRITE, data | dict(notice_no=uniq("repeat"))).status_code == 409
    assert Decimal(detail(client, auth, checked["receipt_id"])["lines"][0]["suggested_receipt"]) == 6
    accept(client, auth, checked["receipt_id"], 4)
    assert Decimal(detail(client, auth, checked["receipt_id"])["lines"][0]["suggested_receipt"]) == 2
    view = ok(client, auth, READ, {"search": number})
    row, = view["rows"]
    assert row["late"] is False and row["receipt_no"] == number and row["arrived_at"]
    assert Decimal(row["lines"][0]["planned_qty"]) == 6 and Decimal(row["lines"][0]["accepted_qty"]) == 4
    assert posted(db, scene) == 4


def test_slot_conflict_budget_version_visibility_and_release(db, scene):
    client, auth, data, window = setup(db, scene)
    first = ok(client, auth, WRITE, data | window)
    another = data | window | dict(notice_no=uniq("next"), lines=[dict(line_no=1, qty="4")])
    conflict = call(client, auth, WRITE, another)
    assert conflict.status_code == 409 and data["notice_no"] not in conflict.text
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, READ, {"notice_id": first["notice_id"]})["total"] == 0
    cancel = change(first, "cancel", reason="原车次取消")
    assert call(client, other, WRITE, cancel).status_code == 404
    adjacent = another | dict(expected_at=window["window_end"], window_end=(
        datetime.fromisoformat(window["window_end"]) + timedelta(hours=1)).isoformat())
    second = ok(client, auth, WRITE, adjacent)
    assert call(client, auth, WRITE, data | dict(notice_no=uniq("excess"))).status_code == 409
    results = ok(client, auth, READ, {"inbound_order_id": data["inbound_order_id"], "limit": 1, "offset": 1})
    assert results["total"] == 2 and results["rows"][0]["notice_id"] == second["notice_id"]
    assert ok(client, auth, WRITE, cancel)["state"] == "cancelled"
    assert ok(client, auth, WRITE, another | dict(notice_no=uniq("new")))["state"] == "scheduled"
    assert posted(db, scene) == 0


def test_unscheduled_arrival_cannot_silently_retire_notice(db, scene):
    client, auth, data, window = setup(db, scene)
    planned = ok(client, auth, WRITE, data | window)
    receipt = arrive(client, auth, scene, data["inbound_order_id"])
    accept(client, auth, receipt, 5)
    assert call(client, auth, WRITE, change(planned, "arrive", receipt_no=uniq("extra"))).status_code == 409
    assert call(client, auth, "CAP-IN-013", {"receipt_id": receipt}).status_code == 409
    accept(client, auth, receipt, 5)
    assert call(client, auth, "CAP-WEB-011", {"receipt_id": receipt}).status_code == 409
    ok(client, auth, WRITE, change(planned, "cancel", reason="车辆未按原计划分批"))
    ok(client, auth, "CAP-WEB-011", {"receipt_id": receipt})
    assert posted(db, scene) == 10


def test_invalid_plan_does_not_consume_capacity(db, scene):
    client, auth, data, window = setup(db, scene)
    for patch in [dict(lines=data["lines"] * 2), dict(lines=[dict(line_no=1, qty="0")]),
                  dict(expected_at=data["expected_at"][:19]), dict(dock_id=scene["bin"].id),
                  dict(window_end=data["expected_at"])]:
        response = call(client, auth, WRITE, data | window | patch)
        expected = 409 if patch.get("lines") == data["lines"] * 2 else 422
        assert response.status_code == expected, response.text
    assert ok(client, auth, READ, {"inbound_order_id": data["inbound_order_id"]})["total"] == 0
    assert ok(client, auth, WRITE, data | window)["version"] == 1


def test_same_dock_lock_rechecks_other_order(engine, db, scene):
    client, auth, data, window = setup(db, scene)
    order = ok(client, auth, "CAP-IN-006", inbound(scene, dispatch=True))["inbound_order_id"]
    competing = data | window | dict(inbound_order_id=order, notice_no=uniq("other"))
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    arrival_service.apply(db, scope, "receiver", data | window)
    after_wait(engine, db, lambda: call(client, auth, WRITE, competing))
    assert db.scalar(select(func.count()).select_from(ArrivalNotice).where(
        ArrivalNotice.dock_id == scene["dock"].id)) == 1
    assert posted(db, scene) == 0


def test_changed_arrangements_invalidate_short_approval_and_replay_scope(db, scene):
    from factoryflow.approvals import ApprovalRequest
    from factoryflow.identity import set_scopes
    from test_p00051_capability_http_matrix import approve_via_http
    from test_p0007_receipt import SHORT, plan

    client, auth, data, window = setup(db, scene)
    receipt = arrive(client, auth, scene, data["inbound_order_id"])
    accept(client, auth, receipt, 4)
    proposal = plan(client, auth, receipt)
    token, _ = approve_via_http(db, client, scene, auth, SHORT, proposal)
    body = {"payload": data | window, "command_ref": uniq("slot")}
    response = client.post("/v1/capabilities/" + WRITE, headers=auth, json=body)
    assert response.status_code == 200, response.text
    booked = response.json()["result"]
    ok(client, auth, WRITE, change(booked, "cancel", reason="供应商未能履约"))
    assert call(client, auth, SHORT, proposal, approval=token).status_code == 409
    assert plan(client, auth, receipt)["digest"] != proposal["digest"]
    row = db.scalar(select(ApprovalRequest).where(ApprovalRequest.approval_id == token))
    set_scopes(db, code=row.requested_by, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post("/v1/capabilities/" + WRITE, headers=auth, json=body).status_code == 404
    assert posted(db, scene) == 4


def test_failed_arrival_keeps_notice_and_allows_corrected_submission(db, scene):
    client, auth, data, window = setup(db, scene)
    original = arrive(client, auth, scene, data["inbound_order_id"])
    existing_no = db.get(Receipt, original).receipt_no
    booked = ok(client, auth, WRITE, data | window)
    ref = {"notice_id": booked["notice_id"]}
    assert call(client, auth, WRITE, change(booked, "arrive", receipt_no=existing_no)).status_code == 409
    row, = ok(client, auth, READ, ref)["rows"]
    assert row["version"] == 1 and row["state"] == "scheduled" and row["receipt_id"] is None
    checked = ok(client, auth, WRITE, change(booked, "arrive", receipt_no=uniq("replacement")))
    assert checked["version"] == 2 and checked["receipt_id"] != original
    assert posted(db, scene) == 0
