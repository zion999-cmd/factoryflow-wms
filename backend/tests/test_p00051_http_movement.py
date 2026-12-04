"""P0005.1 HTTP evidence — in-warehouse movement (CAP-MV-003, CAP-MV-001, CAP-MV-002)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import decide as approval_decide, request_approval
from factoryflow.domain.models import StockBalance
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TransferOrder
from factoryflow.services import transfer_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
COVERED = {"CAP-MV-003", "CAP-MV-001", "CAP-MV-002"}


def _stocked(db, client, headers, scene, qty=12):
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


def _transfer_order(db, scene, identity, qty):
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TO"), warehouse_id=scene["wh"].id, kind="internal",
        reason="replenish",
        lines=[{"identity_id": identity.id, "qty": D(qty),
                "from_location_id": scene["bin"].id,
                "to_location_id": scene["bin2"].id}])
    db.commit()
    return order


def test_transfer_order_task_move_and_post(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 12)
    order = _transfer_order(db, scene, identity, 5)

    created = call(client, headers, "CAP-MV-003", {"order_id": order.id})
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task_id"]
    db.expire_all()
    task = db.get(WarehouseTask, task_id)
    assert task.kind == "transfer" and task.warehouse_id == scene["wh"].id
    assert db.get(TransferOrder, order.id).state == "in_progress"

    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "mover"})
    started = call(client, headers, "CAP-TASK-011", {"task_id": task_id})
    assert started.status_code == 200, started.text
    db.expire_all()
    from factoryflow.domain.transfer import TaskTransit

    assert db.scalar(select(TaskTransit).where(TaskTransit.task_line_id.in_(
        select(TaskLine.id).where(TaskLine.task_id == task_id)))) is not None, \
        "starting the movement created the in-transit protection"
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    confirmed = call(client, headers, "CAP-TASK-010", {"task_id": task_id,
                                                       "line_no": line_no})
    assert confirmed.status_code == 200, confirmed.text

    moved = call(client, headers, "CAP-MV-001", {"task_id": task_id})
    assert moved.status_code == 200, moved.text
    db.expire_all()
    assert db.get(WarehouseTask, task_id).state == "posted"
    source = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    target = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin2"].id,
        StockBalance.identity_id == identity.id))
    assert D(source.on_hand) == D(7), "the source really lost the stock"
    assert D(target.on_hand) == D(5), "the target really gained the stock"

    # Refusal: posting a task of another owner is not even reachable.
    foreign = operator(db, scene, owner=scene["oy"].id)
    denied = call(client, foreign, "CAP-MV-001", {"task_id": task_id})
    assert denied.status_code in (403, 404), denied.text


def test_compensation_requires_and_consumes_its_approval(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    order = _transfer_order(db, scene, identity, 4)
    task_id = call(client, headers, "CAP-MV-003",
                   {"order_id": order.id}).json()["result"]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "mover"})
    assert call(client, headers, "CAP-TASK-011",
                {"task_id": task_id}).status_code == 200
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    assert call(client, headers, "CAP-TASK-010",
                {"task_id": task_id, "line_no": line_no}).status_code == 200
    assert call(client, headers, "CAP-MV-001",
                {"task_id": task_id}).status_code == 200
    db.expire_all()
    target = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin2"].id,
        StockBalance.identity_id == identity.id))
    assert D(target.on_hand) == D(4)

    # The approval binds the compensation facts the service re-derives under the lock.
    from factoryflow.services import return_service  # noqa: F401  (module import sanity)

    from factoryflow.services.transfer_service import compensation_scope

    task = db.get(WarehouseTask, task_id)
    scope = compensation_scope(db, task)
    approval = request_approval(db, capability_id="CAP-MV-002", scope=scope,
                                requested_by="mover", warehouse_id=scene["wh"].id,
                                owner_id=scene["ox"].id)
    db.commit()
    approval_decide(db, approval_id=approval.approval_id, approver="supervisor",
                    approve=True, approver_warehouse_ids={scene["wh"].id},
                    approver_owner_ids={scene["ox"].id})
    db.commit()

    compensated = call(client, headers, "CAP-MV-002",
                       {"task_id": task_id, "reason": "wrong bin"},
                       approval=approval.approval_id)
    assert compensated.status_code == 200, compensated.text
    db.expire_all()
    restored = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(restored.on_hand) == D(10), "the stock came back to the source bin"
    assert db.get(WarehouseTask, task_id).state == "abandoned"

    # Refusal: the consumed approval cannot compensate a second time.
    again = call(client, headers, "CAP-MV-002",
                 {"task_id": task_id, "reason": "again"},
                 approval=approval.approval_id)
    assert again.status_code in (400, 409), again.text
