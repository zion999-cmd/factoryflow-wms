"""P0005.1 HTTP evidence — customer returns, receipt reads and reservation rebuild."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import decide as approval_decide, request_approval
from factoryflow.domain.models import InventoryIdentity, StockBalance

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
COVERED = {"CAP-RET-001", "CAP-RET-003", "CAP-RET-005", "CAP-RET-006",
           "CAP-IN-009", "CAP-INV-015", "CAP-INV-016"}


def _receive(db, client, headers, scene, qty=10):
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
    return receipt_id


def _to_bin(db, client, headers, scene):
    from factoryflow.domain.task import TaskLine

    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))


def test_customer_return_and_quality_release(db, scene):
    client, headers = http(db), operator(db, scene)
    receipt_id = _receive(db, client, headers, scene, 10)

    receipt_view = call(client, headers, "CAP-IN-009", {"receipt_id": receipt_id})
    assert receipt_view.status_code == 200, receipt_view.text
    assert receipt_view.json()["result"]

    order = call(client, headers, "CAP-RET-001", {
        "order_no": uniq("RET"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id,
        "lines": [{"product_id": scene["product"].id, "qty": "5"}]})
    assert order.status_code == 200, order.text
    return_order_id = order.json()["result"]["return_order_id"]

    received = call(client, headers, "CAP-RET-003", {
        "return_order_id": return_order_id, "receipt_no": uniq("RR"),
        "location_id": scene["bin2"].id,
        "lines": [{"line_no": 1, "qty": "5"}]})
    assert received.status_code == 200, received.text

    view = call(client, headers, "CAP-RET-006", {"return_order_id": return_order_id})
    assert view.status_code == 200, view.text

    db.expire_all()
    quarantined = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.quality_status == "QUARANTINE",
        InventoryIdentity.product_id == scene["product"].id))
    assert quarantined is not None, "returned goods really land in quarantine"

    released = call(client, headers, "CAP-RET-005", {
        "location_id": scene["bin2"].id, "identity_id": quarantined.id,
        "qty": "5", "command_ref": uniq("q"), "approve": True})
    assert released.status_code == 200, released.text
    db.expire_all()
    available = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.quality_status == "AVAILABLE",
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.id != quarantined.id))
    assert available is not None, "the release created the available identity"

    # Refusal: a foreign owner cannot release this stock.
    foreign = operator(db, scene, owner=scene["oy"].id)
    denied = call(client, foreign, "CAP-RET-005", {
        "location_id": scene["bin2"].id, "identity_id": quarantined.id,
        "qty": "1", "command_ref": uniq("q2"), "approve": True})
    assert denied.status_code in (403, 404), denied.text


def test_reservation_rebuild_dry_run_and_apply(db, scene):
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup

    client, headers = http(db), operator(db, scene)
    _receive(db, client, headers, scene, 10)
    identity = _to_bin(db, client, headers, scene)
    group = ReservationGroup(source_type="outbound_order", source_id=uniq("O"),
                             source_line="1", generation=1, total_qty=D(4),
                             allocated_qty=D(4), uom="EA", state="open")
    db.add(group)
    db.flush()
    db.add(ReservationAllocation(group_id=group.id, location_id=scene["bin"].id,
                                 identity_id=identity.id, qty=D(4),
                                 fulfilled_qty=D(0), state="open"))
    db.commit()

    dry = call(client, headers, "CAP-INV-015", {"warehouse_id": scene["wh"].id})
    assert dry.status_code == 200, dry.text
    run = dry.json()["result"]
    assert run["mismatch_count"] == 1, run

    approval = request_approval(db, capability_id="CAP-INV-016", scope={
        "warehouse_id": scene["wh"].id, "run_id": run["run_id"],
        "digest": run["snapshot_digest"], "mismatch_count": run["mismatch_count"]},
        requested_by="clerk", warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    db.commit()
    approval_decide(db, approval_id=approval.approval_id, approver="manager",
                    approve=True, approver_warehouse_ids={scene["wh"].id},
                    approver_owner_ids={scene["ox"].id})
    db.commit()

    applied = call(client, headers, "CAP-INV-016", {
        "warehouse_id": scene["wh"].id, "reason": "repair",
        "approved_run_id": run["run_id"], "approved_digest": run["snapshot_digest"],
        "approved_mismatch_count": run["mismatch_count"]},
        approval=approval.approval_id)
    assert applied.status_code == 200, applied.text
    db.expire_all()
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(balance.reserved) == D(4), "the apply repaired reserved"

    # Refusal: the consumed approval cannot run a second apply.
    replay = call(client, headers, "CAP-INV-016", {
        "warehouse_id": scene["wh"].id, "reason": "repair",
        "approved_run_id": run["run_id"], "approved_digest": run["snapshot_digest"],
        "approved_mismatch_count": run["mismatch_count"]},
        approval=approval.approval_id)
    assert replay.status_code in (400, 409), replay.text
