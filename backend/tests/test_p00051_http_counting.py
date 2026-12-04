"""P0005.1 HTTP evidence — cycle counting (CAP-CNT-001..003, 008..011)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import decide as approval_decide, request_approval
from factoryflow.domain.counting import CountPlan, CountVariance
from factoryflow.domain.models import StockBalance

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
COVERED = {"CAP-CNT-001", "CAP-CNT-002", "CAP-CNT-003", "CAP-CNT-008",
           "CAP-CNT-009", "CAP-CNT-010", "CAP-CNT-011"}


def _stocked(db, client, headers, scene, qty=10):
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": str(qty)}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": str(qty), "command_ref": uniq("arr")})
    from factoryflow.domain.task import TaskLine

    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    from factoryflow.domain.models import InventoryIdentity

    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))


def test_counting_cycle_with_approval_and_posting(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)

    plan = call(client, headers, "CAP-CNT-001", {
        "plan_no": uniq("CNT"), "warehouse_id": scene["wh"].id,
        "locations": [scene["bin"].id], "note": "cycle"})
    assert plan.status_code == 200, plan.text
    plan_id = plan.json()["result"]["plan_id"]
    db.expire_all()
    assert db.get(CountPlan, plan_id).state in ("counting", "planned", "open")

    recorded = call(client, headers, "CAP-CNT-002", {
        "plan_id": plan_id, "location_id": scene["bin"].id, "identity_id": identity.id,
        "counted_qty": "8", "command_ref": uniq("cnt")})
    assert recorded.status_code == 200, recorded.text

    view = call(client, headers, "CAP-CNT-008", {"plan_id": plan_id})
    assert view.status_code == 200, view.text
    result = view.json()["result"]
    assert result, view.text
    variances = result.get("variances") or result.get("plan", {}).get("variances") or []
    assert len(variances) == 1, (list(result), view.text)
    assert D(variances[0]["delta"]) == D(-2)
    variance_id = variances[0]["id"]

    reviewed = call(client, headers, "CAP-CNT-003", {
        "variance_id": variance_id, "reviewed_by": "supervisor", "accept": True})
    assert reviewed.status_code == 200, reviewed.text
    db.expire_all()
    assert db.get(CountVariance, variance_id).state in ("reviewed", "approved", "accepted")

    approval = request_approval(
        db, capability_id="CAP-CNT-009",
        scope={"variance_id": variance_id, "action": "adjust", "delta": "-2.0000"},
        requested_by="counter", warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    db.commit()
    approval_decide(db, approval_id=approval.approval_id, approver="manager",
                    approve=True, approver_warehouse_ids={scene["wh"].id},
                    approver_owner_ids={scene["ox"].id})
    db.commit()

    approved = call(client, headers, "CAP-CNT-009", {
        "variance_id": variance_id, "command_ref": uniq("adj"),
        "reason": "counted shortage"}, approval=approval.approval_id)
    assert approved.status_code == 200, approved.text
    adjustment_id = approved.json()["result"]["adjustment_id"]
    assert adjustment_id

    posted = call(client, headers, "CAP-CNT-010", {"adjustment_id": adjustment_id})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(balance.on_hand) == D(8), "the approved adjustment really moved stock"

    closed = call(client, headers, "CAP-CNT-011", {"plan_id": plan_id, "close": True})
    assert closed.status_code == 200, closed.text
    db.expire_all()
    assert db.get(CountPlan, plan_id).state in ("closed", "completed")

    # Refusal: the consumed approval cannot adjust the same variance twice.
    again = call(client, headers, "CAP-CNT-009", {
        "variance_id": variance_id, "command_ref": uniq("adj2"),
        "reason": "again"}, approval=approval.approval_id)
    assert again.status_code in (400, 409, 422), again.text


def test_counting_rejects_a_foreign_location(db, scene):
    client, headers = http(db), operator(db, scene)
    _stocked(db, client, headers, scene, 4)
    denied = call(client, headers, "CAP-CNT-001", {
        "plan_no": uniq("CNT"), "warehouse_id": scene["wh"].id + 9999,
        "locations": [scene["bin"].id], "note": "foreign"})
    assert denied.status_code in (403, 404), denied.text
