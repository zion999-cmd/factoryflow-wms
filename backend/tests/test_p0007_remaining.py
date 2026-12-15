"""原单补分配与短拣续作。真实收货、上架、发运，不构造余额。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.domain.outbound import OutboundOrder, OutboundAllocation, OutboundLine, StagingBinding
from factoryflow.domain.task import TaskLine
from factoryflow.services import inventory_service, outbound_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_packing import draft, ok


def demand(client, auth, scene, stage, quantities):
    return ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("REMAIN"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": str(qty)} for qty in quantities],
    })["order_id"]


def allocate(client, auth, key):
    return ok(client, auth, "CAP-OUT-002", {"order_id": key, "command_ref": uniq("alloc")})


def reserve(client, auth, key):
    return ok(client, auth, "CAP-OUT-003", {"order_id": key, "command_ref": uniq("res")})


def task(client, auth, key, stage):
    return ok(client, auth, "CAP-WEB-014", {"order_id": key, "staging_location_id": stage.id})["task_id"]


def pick_ship(db, client, auth, key, stage, planned, picked):
    tid = task(client, auth, key, stage)
    line = db.scalars(select(TaskLine).where(TaskLine.task_id == tid)).one()
    assert line.qty == planned
    ok(client, auth, "CAP-TASK-008", {"task_id": tid, "assignee": "picker"})
    ok(client, auth, "CAP-OUT-004", {"task_id": tid, "line_no": 1, "qty": str(picked)})
    ok(client, auth, "CAP-OUT-004", {"task_id": tid})
    db.expire_all()
    b = db.scalars(select(StagingBinding).join(OutboundLine).where(
        OutboundLine.order_id == key, StagingBinding.state == "bound")).one()
    sid = ok(client, auth, "CAP-WEB-010", draft(key, b.id, picked))["shipment_id"]
    ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
    db.expire_all()
    return db.get(OutboundOrder, key)


def test_partial_ship_keeps_two_distinct_remainders_then_finishes(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 5)
    key = demand(client, auth, scene, stage, [10])
    assert D(allocate(client, auth, key)["short"]) == 5
    assert not allocate(client, auth, key)["allocations"]
    assert D(reserve(client, auth, key)["reserved"]) == 5
    order = pick_ship(db, client, auth, key, stage, 5, 3)
    assert order.state == order.lines[0].state == "partially_shipped"
    line = order.lines[0]
    assert (line.qty, line.allocated_qty, line.picked_qty, line.shipped_qty, line.short_qty) == (10, 5, 3, 3, 5)
    assert call(client, auth, "CAP-WEB-012", {"order_id": key}).status_code == 409
    assert call(client, auth, "CAP-OUT-008", {"order_id": key, "reason": "有已发货物"}).status_code == 422
    assert pick_ship(db, client, auth, key, stage, 2, 2).state == "partially_shipped"
    assert not allocate(client, auth, key)["allocations"]
    _stocked(db, client, auth, scene, 6)
    extra = allocate(client, auth, key)
    assert [D(a["qty"]) for a in extra["allocations"]] == [5]
    assert D(reserve(client, auth, key)["reserved"]) == 5
    db.expire_all()
    assert db.get(OutboundOrder, key).state == "partially_shipped"
    order = pick_ship(db, client, auth, key, stage, 5, 5)
    assert order.state == "shipped" and order.lines[0].shipped_qty == 10
    assert ok(client, auth, "CAP-WEB-012", {"order_id": key})["state"] == "closed"
    assert inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id) == []
    assert outbound_service.outbound_invariant_violations(db) == []


def test_same_sku_lines_do_not_plan_one_piece_twice(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 5)
    key = demand(client, auth, scene, stage, [4, 3])
    allocate(client, auth, key)
    assert not allocate(client, auth, key)["allocations"]
    db.expire_all()
    assert [(r.allocated_qty, r.short_qty) for r in db.get(OutboundOrder, key).lines] == [(4, 0), (1, 2)]
    assert D(reserve(client, auth, key)["reserved"]) == 5


def test_competing_pick_creation_cannot_repeat_work(engine, db, scene):
    from time import monotonic
    from factoryflow.services.locks import RESERVATION_LOCK_NS, acquire_scope_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 5)
    key = demand(client, auth, scene, stage, [4])
    allocate(client, auth, key)
    reserve(client, auth, key)
    payload = {"order_id": key, "staging_location_id": stage.id}
    warehouse = scene["wh"].id
    clients = [http(db), http(db)]
    acquire_scope_lock(db, warehouse)
    pid = _pid_of(db)
    workers = []
    try:
        for terminal in clients:
            workers.append(_start(lambda c=terminal: call(c, auth, "CAP-WEB-014", payload)))
            deadline = monotonic() + 15
            while True:
                state = _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=warehouse, holder_pid=pid)
                if len(set(state["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, state
    finally:
        db.commit()
    for thread, outcome in workers:
        thread.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [o["value"].status_code for _, o in workers] == [200, 409]
    assert db.scalars(select(TaskLine.qty).join(OutboundAllocation).join(OutboundLine).where(
        OutboundLine.order_id == key)).all() == [4]
