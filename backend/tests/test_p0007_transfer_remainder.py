"""部分到货后原仓接回，与到货、短少、取消、损失互斥。"""
import pytest
from sqlalchemy import select
from factoryflow.domain.task import TaskLine
from factoryflow.domain.transfer import TaskTransit, TransferOrder, TransferVariance
from test_p00055_cross_warehouse import (
    two_warehouses, operator_in, client_and_headers, stock_in_warehouse,
    start_cross_warehouse, on_hand, line_no_of, call, uniq,
)

IE = "CAP-IE-005"


@pytest.mark.parametrize("short", [True, False])
def test_return_after_delivery(db, two_warehouses, short, monkeypatch):
    w = two_warehouses
    c, auth, scene = client_and_headers(db, w)
    src, dst = w["source"], w["target"]
    single = operator_in(db, warehouses=[src], owners=[w["owner"].id])
    item = stock_in_warehouse(db, w, scene, 10)
    order, tid = start_cross_warehouse(db, c, auth, w, item, 10)
    line = line_no_of(db, tid)
    dock = w["loc"][src.id]["dock"]
    bucket = w["loc"][src.id]["bucket"]
    target = w["loc"][dst.id]["bin"]
    def facts():
        db.expire_all()
        return tuple(on_hand(db, item, loc.id) for loc in (dock, bucket, target))
    key = dict(order_id=order, task_id=tid, line_no=line)
    arrive = dict(key, warehouse_id=dst.id, action="receive", qty="4")
    back = dict(key, warehouse_id=src.id, action="return_remaining", qty="6",
                source_code=dock.code, reason=uniq("POD"))
    assert call(c, single, IE, dict(order_id=order, warehouse_id=src.id, action="variances")).status_code == 404
    assert call(c, auth, IE, arrive | {"warehouse_id": src.id}).status_code == 404
    assert call(c, auth, IE, arrive).status_code == 200
    assert call(c, auth, IE, back).status_code == 409
    assert facts() == (0, 10, 0)
    assert call(c, auth, "CAP-MV-001", {"task_id": tid}).status_code == 200
    assert facts() == (0, 6, 4)
    assert call(c, single, IE, back).status_code == 404
    assert call(c, auth, IE, back | {"source_code": target.code}).status_code == 409
    assert call(c, auth, IE, back | {"qty": "7"}).status_code == 422
    if short:
        report = arrive | {"action": "declare_short", "qty": "6", "reason": "原仓确认余量退回"}
        assert call(c, auth, IE, report).status_code == 200
    dock.capacity = 5
    db.commit()
    assert call(c, auth, IE, back).status_code == 409
    dock.capacity = 10
    db.commit()
    from factoryflow.services import transfer_remainder
    from factoryflow.errors import ConflictError
    original = transfer_remainder.post
    def interrupt(*args, **kwargs):
        original(*args, **kwargs)
        raise ConflictError("过账后回滚")
    with monkeypatch.context() as patch:
        patch.setattr(transfer_remainder, "post", interrupt)
        assert call(c, auth, IE, back).status_code == 409
    assert facts() == (0, 6, 4)
    response = call(c, auth, IE, back)
    assert response.status_code == 200, response.text
    assert call(c, auth, IE, back).status_code == 409
    assert facts() == (6, 0, 4)
    task_line = db.scalar(select(TaskLine).where(TaskLine.task_id == tid))
    transit = db.scalar(select(TaskTransit).where(TaskTransit.task_line_id == task_line.id))
    assert (task_line.confirmed_qty, task_line.posted_qty, transit.qty, transit.state) == (4, 4, 6, "RETURNED")
    assert db.get(TransferOrder, order).state == "completed"
    if short:
        assert db.scalar(select(TransferVariance.state).where(TransferVariance.order_id == order)) == "closed"


def test_arrival_waits_for_return_and_rechecks(db, engine, two_warehouses):
    from sqlalchemy.orm import Session
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import transfer_remainder
    from factoryflow.services import transfer_service as moves
    from factoryflow.services.locks import RESERVATION_LOCK_NS
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    w = two_warehouses
    c, auth, scene = client_and_headers(db, w)
    src, dst = w["source"], w["target"]
    item = stock_in_warehouse(db, w, scene, 10)
    order, tid = start_cross_warehouse(db, c, auth, w, item, 10)
    line = line_no_of(db, tid)
    dock, bucket = w["loc"][src.id]["dock"], w["loc"][src.id]["bucket"]
    target = w["loc"][dst.id]["bin"]
    arrive = dict(task_id=tid, line_no=line, action="receive", qty="4", warehouse_id=dst.id)
    assert call(c, auth, IE, arrive).status_code == 200
    assert call(c, auth, "CAP-MV-001", {"task_id": tid}).status_code == 200
    back = dict(order_id=order, task_id=tid, line_no=line, action="return_remaining", qty="6",
                warehouse_id=src.id, source_code=dock.code, reason=uniq("received"))
    scope = DataScope(frozenset({src.id, dst.id}), frozenset({w["owner"].id}))
    task = transfer_remainder.locked(db, scope, back, "warehouse", person=False)
    transfer_remainder.receive_back(db, task, back, "warehouse")
    def compete():
        with Session(engine) as worker:
            assert worker.get(WarehouseTask, tid).state == "partially_posted"
            moves.confirm_transfer_line(worker, task_id=tid, line_no=line, qty="6")
            worker.commit()
    from factoryflow.domain.task import WarehouseTask
    thread, outcome = _start(compete)
    try:
        _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=src.id, holder_pid=_pid_of(db))
    finally:
        db.commit()
    thread.join(timeout=20)
    assert outcome["result"] == "TaskStateError", outcome
    db.expire_all()
    assert [on_hand(db, item, loc.id) for loc in (dock, bucket, target)] == [6, 0, 4]


@pytest.mark.parametrize("cancel", [True, False, "lost"])
def test_reserved_custody_cancel_or_partial_delivery(db, two_warehouses, cancel):
    from factoryflow.domain.models import StockBalance
    from factoryflow.domain.reservation import ReservationAllocation

    w = two_warehouses
    c, auth, scene = client_and_headers(db, w)
    src, dst = w["source"], w["target"]
    item = stock_in_warehouse(db, w, scene, 6)
    dock, bucket = w["loc"][src.id]["dock"], w["loc"][src.id]["bucket"]
    dest = w["loc"][dst.id]["bin"]
    placed = call(c, auth, "CAP-OUT-001", dict(order_no=uniq("sale"), owner_id=w["owner"].id,
        warehouse_id=src.id, staging_location_id=w["loc"][src.id]["stage"].id,
        lines=[dict(product_id=w["product"].id, qty="3")]))
    assert placed.status_code == 200
    sale = placed.json()["result"]["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        assert call(c, auth, cap, dict(order_id=sale, command_ref=uniq("act"))).status_code == 200
    order, tid = start_cross_warehouse(db, c, auth, w, item, 6)
    line = line_no_of(db, tid)

    def check(expected, at):
        db.expire_all()
        balances = db.scalars(select(StockBalance).where(StockBalance.identity_id == item)).all()
        assert {b.location_id: (b.on_hand, b.reserved) for b in balances if b.on_hand or b.reserved} == expected
        claim, = db.scalars(select(ReservationAllocation).where(ReservationAllocation.identity_id == item))
        assert claim.remaining == 3 and claim.location_id == at.id
    check({bucket.id: (6, 3)}, bucket)
    undo = dict(task_id=tid, reason="原仓已接回")
    if cancel == "lost":
        from test_p00055_cross_warehouse import approve_cross
        assert call(c, auth, IE, dict(task_id=tid, line_no=line, action="declare_short",
            warehouse_id=dst.id, reason="整车未到")).status_code == 200
        loss = dict(task_id=tid, action="write_off_loss", reason="核实全损")
        approval, _ = approve_cross(db, c, w, auth, "CAP-TASK-005", loss)
        assert call(c, auth, "CAP-TASK-005", loss, approval=approval).status_code == 409
        check({bucket.id: (6, 3)}, bucket)
        return
    if cancel:
        dock.capacity, dock.capacity_uom = 2, "EA"
        db.commit()
        assert call(c, auth, "CAP-TASK-009", undo).status_code == 409
        check({bucket.id: (6, 3)}, bucket)
        dock.capacity = 6
        db.commit()
        assert call(c, auth, "CAP-TASK-009", undo).status_code == 200
        check({dock.id: (6, 3)}, dock)
        return
    receive = dict(task_id=tid, warehouse_id=dst.id, action="receive", line_no=line)
    assert call(c, auth, IE, dict(receive, qty="2")).status_code == 409
    check({bucket.id: (6, 3)}, bucket)
    assert call(c, auth, IE, dict(receive, qty="3")).status_code == 200
    assert call(c, auth, "CAP-TASK-009", undo).status_code == 409
    check({bucket.id: (6, 3)}, bucket)
    assert call(c, auth, "CAP-MV-001", dict(task_id=tid)).status_code == 200
    check({bucket.id: (3, 0), dest.id: (3, 3)}, dest)
    back = dict(order_id=order, task_id=tid, warehouse_id=src.id, action="return_remaining",
                line_no=line, qty="3", source_code=dock.code, reason=uniq("POD"))
    assert call(c, auth, IE, back).status_code == 200
    check({dock.id: (3, 0), dest.id: (3, 3)}, dest)
