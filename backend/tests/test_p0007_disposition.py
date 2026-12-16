"""部分发运后的余量事实与失效计划，使用真实 PostgreSQL 及 HTTP 网关。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.outbound import OutboundOrder, OutboundDisposition
from factoryflow.services import inventory_service, outbound_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_packing import ok, pick
from test_p0007_remaining import allocate, demand, pick_ship, reserve, task

PREVIEW = "CAP-OUT-017"
APPLY = "CAP-OUT-018"


def impact(client, auth, key, action="stop"):
    request = {"order_id": key, "action": action}
    result = ok(client, auth, PREVIEW, request)
    return {**request, "digest": result["digest"], "reason": "客户确认余量不再交付"}


def partial(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 5)
    key = demand(client, auth, scene, stage, [10])
    allocate(client, auth, key)
    reserve(client, auth, key)
    assert pick_ship(db, client, auth, key, stage, 5, 3).state == "partially_shipped"
    return client, auth, stage, key


def facts(db, scene):
    db.expire_all()
    onhand, reserved = db.execute(select(func.sum(StockBalance.on_hand), func.sum(StockBalance.reserved))
                                  .where(StockBalance.product_id == scene["product"].id)).one()
    return onhand, reserved, db.scalar(select(func.count()).select_from(StockLedger))


def test_stop_releases_only_residual_and_preserves_shipment(db, scene):
    client, auth, stage, key = partial(db, scene)
    before = facts(db, scene)
    assert before[:2] == (2, 2)
    payload = impact(client, auth, key)
    denied = operator(db, scene, owner=scene["oy"].id)
    assert call(client, denied, APPLY, payload).status_code == 404
    assert call(client, operator(db, scene, permissions={"outbound.read"}), APPLY, payload).status_code == 404
    assert call(client, auth, APPLY, {**payload, "digest": "f" * 64}).status_code == 409
    assert call(client, auth, APPLY, {**payload, "reason": " "}).status_code == 422
    assert facts(db, scene) == before
    body = {"payload": payload, "command_ref": uniq("stop")}
    for replay in (False, True):
        response = client.post("/v1/capabilities/" + APPLY, headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is replay
        assert response.json()["result"]["state"] == "closed"
    assert call(client, auth, APPLY, payload).status_code == 409
    assert call(client, auth, PREVIEW, {"order_id": key, "action": "reopen"}).status_code == 409
    assert facts(db, scene) == (2, 0, before[2])
    line = db.get(OutboundOrder, key).lines[0]
    assert (line.qty, line.shipped_qty, line.waived_qty) == (10, 3, 7)
    row = ok(client, auth, "CAP-WEB-002", {"order_id": key})["rows"][0]
    assert len(row["dispositions"]) == 1 and row["dispositions"][0]["action"] == "stop"
    assert D(row["lines"][0]["remaining_qty"]) == 0
    analysis = ok(client, auth, "CAP-OUT-015", {"order_id": key, "view": "all"})["rows"][0]
    assert not analysis["incomplete_terminal"] and D(analysis["waived"]) == 7
    assert D(analysis["reserved"]) == D(analysis["remaining"]) == 0
    assert not inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)
    assert not outbound_service.outbound_invariant_violations(db)
    next_id = demand(client, auth, scene, stage, [2])
    allocate(client, auth, next_id)
    assert D(reserve(client, auth, next_id)["reserved"]) == 2


def test_live_task_invalidates_stop_and_blocks_replay(db, scene):
    client, auth, stage, key = partial(db, scene)
    payload = impact(client, auth, key)
    task(client, auth, key, stage)
    response = call(client, auth, APPLY, payload)
    assert response.status_code == 409 and "在办拣货" in response.text
    assert facts(db, scene)[:2] == (2, 2)
    assert db.get(OutboundOrder, key).state == "partially_shipped"


def test_reselect_failed_plan_preserving_other_order(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 5)
    first, second = [demand(client, auth, scene, stage, [5]) for _ in range(2)]
    command = {"order_id": first, "command_ref": uniq("PLAN")}
    ok(client, auth, "CAP-OUT-002", command)
    allocate(client, auth, second)
    reserve(client, auth, second)
    refused = call(client, auth, "CAP-OUT-003", {"order_id": first, "command_ref": uniq("res")})
    assert refused.status_code == 422 and "no longer available" in refused.text, refused.text
    before = facts(db, scene)
    payload = impact(client, auth, first, "discard_plan")
    payload["reason"] = "原计划已失效，重新选择"
    ok(client, auth, APPLY, payload)
    assert ok(client, auth, "CAP-OUT-002", command)["replayed"]
    assert not allocate(client, auth, first)["allocations"]
    assert facts(db, scene) == before
    assert db.get(OutboundOrder, first).lines[0].short_qty == 5
    _stocked(db, client, auth, scene, 3)
    allocate(client, auth, first)
    assert D(reserve(client, auth, first)["reserved"]) == 3
    assert facts(db, scene)[:2] == (8, 8)
    assert not outbound_service.outbound_invariant_violations(db)


def test_verified_historical_partial_reopens_without_new_posting(db, scene):
    client, auth, stage, key = partial(db, scene)
    # 还原已由旧版真实复现的错误终态，库存、发运和预占全部来自业务流程。
    order = db.get(OutboundOrder, key)
    order.state, order.closed_at = "closed", outbound_service._now()
    order.lines[0].state = "shipped"
    db.commit()
    before = facts(db, scene)
    row = ok(client, auth, "CAP-OUT-015", {"order_id": key, "view": "all"})["rows"][0]
    assert row["incomplete_terminal"] and D(row["reserved"]) == 2
    payload = impact(client, auth, key, "reopen")
    ok(client, auth, APPLY, {**payload, "reason": "复核发现历史短拣错误完结"})
    assert facts(db, scene) == before
    assert order.state == "partially_shipped" and order.closed_at is None
    assert order.lines[0].state == "partially_shipped"
    evidence = db.scalar(select(OutboundDisposition).where(OutboundDisposition.order_id == key))
    assert evidence.snapshot["previous_close"]
    assert pick_ship(db, client, auth, key, stage, 2, 2).lines[0].shipped_qty == 5


def test_no_plan_reset_after_actual_pick(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 4)
    key, _ = pick(db, scene, client, auth, stage, 4)
    response = call(client, auth, PREVIEW, {"order_id": key, "action": "discard_plan"})
    assert response.status_code == 409 and "已拣未发" in response.text
    assert facts(db, scene)[:2] == (4, 4)


def test_lock_order_stop_before_competing_pick(engine, db, scene):
    from factoryflow.services.locks import RESERVATION_LOCK_NS, acquire_scope_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait
    from time import monotonic

    client, auth, stage, key = partial(db, scene)
    payload = impact(client, auth, key)
    other = http(db)
    wh = scene["wh"].id
    pick_request = {"order_id": key, "staging_location_id": stage.id}
    acquire_scope_lock(db, wh)
    holder = _pid_of(db)
    workers = []
    try:
        for args in [(client, auth, APPLY, payload), (other, auth, "CAP-WEB-014", pick_request)]:
            workers.append(_start(lambda params=args: call(*params)))
            deadline = monotonic() + 15
            while True:
                state = _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=wh, holder_pid=holder)
                if len(set(state["waiting"])) == len(workers):
                    break
                assert monotonic() < deadline, state
    finally:
        db.commit()
    for worker, outcome in workers:
        worker.join(timeout=20)
        assert outcome.get("result") == "ok", outcome
    assert [o["value"].status_code for _, o in workers] == [200, 409]
    assert facts(db, scene)[:2] == (2, 0)
    assert db.get(OutboundOrder, key).state == "closed"


def test_rollback_after_actual_release(db, scene):
    from sqlalchemy import text

    client, auth, _, key = partial(db, scene)
    payload = impact(client, auth, key)
    before = facts(db, scene)
    # 在写处置证据时制造数据库冲突，证明此前已执行的释放与状态亦回滚。
    db.execute(text(f"""ALTER TABLE outbound_disposition ADD CONSTRAINT test_disposition_{key}
                       CHECK (order_id != {key})"""))
    db.commit()
    try:
        result = call(client, auth, APPLY, payload)
        assert result.status_code == 409, result.text
        assert facts(db, scene) == before
        assert db.get(OutboundOrder, key).state == "partially_shipped"
        assert not db.scalar(select(OutboundDisposition).where(OutboundDisposition.order_id == key))
    finally:
        db.rollback()
        db.execute(text(f"ALTER TABLE outbound_disposition DROP CONSTRAINT test_disposition_{key}"))
        db.commit()
    assert ok(client, auth, APPLY, payload)["state"] == "closed"
