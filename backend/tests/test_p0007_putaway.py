"""从收货身份到实际入位，分次确认与过账。"""
from sqlalchemy import select

from factoryflow.domain.inbound import PutawayDemand
from factoryflow.domain.masterdata import QualityTransition
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from test_p00051_capability_http_matrix import call, scene, uniq
from test_p0007_document_review import ok
from test_p0007_receipt import accept, start


def queue(db, receipt):
    db.expire_all()
    return db.scalars(select(PutawayDemand).where(
        PutawayDemand.receipt_id == receipt).order_by(PutawayDemand.id)).all()


def claim(client, auth, scene, rows):
    return ok(client, auth, "CAP-PA-004", {
        "warehouse_id": scene["wh"].id, "demand_ids": [r.id for r in rows]})["tasks"][0]["task_id"]


def confirm(client, auth, scene, task, line, qty):
    return ok(client, auth, "CAP-TASK-010", {"task_id": task, "line_no": line, "qty": str(qty),
              "to_location_id": scene["bin"].id, "evidence": [{"kind": "manual", "value": "已核对托盘和库位"}]})


def stock(db, scene, name):
    db.expire_all()
    return sum(db.scalars(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene[name].id, StockBalance.product_id == scene["product"].id)))


def test_partial_loose_remains_pending_then_settles(db, scene):
    client, auth, key, receipt = start(db, scene)
    accept(client, auth, receipt, 10)
    task = claim(client, auth, scene, queue(db, receipt))
    confirm(client, auth, scene, task, 1, 4)
    assert stock(db, scene, "bin") == 0
    body = {"command_ref": uniq("put"), "payload": {"task_id": task, "command_ref": uniq("posting")}}
    for again in (False, True):
        response = client.post("/v1/capabilities/CAP-PA-005", headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is again
        assert stock(db, scene, "bin") == 4 and stock(db, scene, "dock") == 6
        rows = queue(db, receipt)
        assert [(r.state, r.qty) for r in rows] == [("done", 4), ("pending", 6)]
        assert rows[0].created_at == rows[1].created_at
    task2 = claim(client, auth, scene, [rows[1]])
    confirm(client, auth, scene, task2, 1, 6)
    ok(client, auth, "CAP-PA-005", {"task_id": task2})
    assert stock(db, scene, "bin") == 10 and stock(db, scene, "dock") == 0
    assert sum(r.qty for r in queue(db, receipt) if r.state == "done") == 10
    line, = db.get(WarehouseTask, task).lines
    assert (line.qty, line.confirmed_qty, line.posted_qty) == (10, 4, 4)


def test_two_identical_loose_lines_have_separate_postings(db, scene):
    client, auth, key, receipt = start(db, scene, multi=True)
    for no in (1, 2):
        accept(client, auth, receipt, 3, no)
    task = claim(client, auth, scene, queue(db, receipt))
    for no in (2, 1):
        confirm(client, auth, scene, task, no, 3)
    ok(client, auth, "CAP-PA-005", {"task_id": task, "command_ref": uniq("move")})
    assert stock(db, scene, "bin") == 6 and stock(db, scene, "dock") == 0
    ledger = db.scalars(select(StockLedger).where(
        StockLedger.product_id == scene["product"].id, StockLedger.movement_type == "putaway")).all()
    assert sorted(r.qty_change for r in ledger) == [-3, -3, 3, 3]
    assert all(r.actor != "system" for r in ledger)
    for line in db.get(WarehouseTask, task).lines:
        executions = db.scalars(select(TaskExecution).where(TaskExecution.task_line_id == line.id)).all()
        assert {e.kind for e in executions} == {"confirm", "post"}
        assert {e.actor for e in executions} == {ledger[0].actor}


def test_quality_before_putaway_preserves_demand_and_actual_identity(db, scene):
    client, auth, key, receipt = start(db, scene)
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": "6",
                                   "quality_status": "QUARANTINE", "command_ref": uniq("rcv")})
    original, = queue(db, receipt)
    change = {"identity_id": original.identity_id, "location_id": scene["dock"].id,
              "qty": "4", "approve": True, "reason": "按检验报告部分放行", "command_ref": uniq("qc")}
    result = ok(client, auth, "CAP-RET-005", change)
    rows = queue(db, receipt)
    assert sorted((db.get(InventoryIdentity, row.identity_id).quality_status, row.qty)
                  for row in rows) == [("AVAILABLE", 4), ("QUARANTINE", 2)]
    decision = db.scalar(select(QualityTransition).where(QualityTransition.command_ref == change["command_ref"]))
    assert decision.to_identity_id == result["to_identity_id"] and decision.actor != "system"
    task = claim(client, auth, scene, rows)
    assert call(client, auth, "CAP-RET-005", change | {
        "qty": "1", "command_ref": uniq("claimed")}).status_code == 409
    for line in db.get(WarehouseTask, task).lines:
        confirm(client, auth, scene, task, line.line_no, line.qty)
    ok(client, auth, "CAP-PA-005", {"task_id": task, "command_ref": uniq("move")})
    assert stock(db, scene, "bin") == 6 and stock(db, scene, "dock") == 0
    assert all(r.state == "done" for r in queue(db, receipt))


def test_partial_claim_never_skips_a_stale_selection(db, scene):
    client, auth, key, receipt = start(db, scene, multi=True)
    accept(client, auth, receipt, 2)
    accept(client, auth, receipt, 3, 2)
    first, second = queue(db, receipt)
    claim(client, auth, scene, [first])
    response = call(client, auth, "CAP-PA-004", {"warehouse_id": scene["wh"].id,
                                               "demand_ids": [first.id, second.id]})
    assert response.status_code == 409, response.text
    assert [r.state for r in queue(db, receipt)] == ["claimed", "pending"]


def test_scoped_queue_progress_and_recommendation(db, scene):
    from decimal import Decimal
    from test_p00051_capability_http_matrix import operator
    from test_p0007_receipt import detail

    client, auth, key, receipt = start(db, scene, multi=True)
    accept(client, auth, receipt, 5)
    accept(client, auth, receipt, 3, 2)
    first, second = queue(db, receipt)
    options = {"warehouse_id": scene["wh"].id, "queue_limit": 1, "queue_search": scene["product"].sku}

    def lookup(headers, **kw):
        return ok(client, headers, "CAP-WEB-001", options | kw)["demand_queue"]

    other = operator(db, scene, owner=scene["oy"].id)
    assert lookup(other)["total"] == 0
    assert lookup(other, demand_id=first.id)["rows"] == []
    assert lookup(auth, queue_search="%")["total"] == 0
    assert lookup(auth)["total"] == 2
    assert lookup(auth, queue_offset=1)["rows"][0]["id"] == second.id
    row, = lookup(auth, demand_id=second.id)["rows"]
    assert row["line_no"] == 2 and row["suggested_code"] and row["suggested_reason"]
    task = claim(client, auth, scene, [second])
    assert lookup(auth, demand_id=second.id)["total"] == 0
    assert call(client, other, "CAP-TASK-010", {"task_id": task, "line_no": 1,
                                              "to_location_id": scene["bin"].id}).status_code == 404
    lines = detail(client, auth, receipt)["lines"]
    assert Decimal(lines[0]["putaway"]["pending"]) == 5 and Decimal(lines[1]["putaway"]["claimed"]) == 3
    confirm(client, auth, scene, task, 1, 2)
    ok(client, auth, "CAP-PA-005", {"task_id": task})
    facts = detail(client, auth, receipt)["lines"][1]["putaway"]
    assert {k: Decimal(v) for k, v in facts.items()} == dict(pending=1, claimed=0, done=2)
    tasks = {"warehouse_id": scene["wh"].id, "kind": ["putaway"]}
    assert ok(client, other, "CAP-WEB-004", tasks)["total"] == 0
    row, = ok(client, auth, "CAP-WEB-004", tasks | {"owner_id": scene["ox"].id})["rows"]
    assert row["receipt_no"] and row["lines"][0]["confirmed_by"]


def after_wait(engine, db, action):
    from time import monotonic
    from sqlalchemy import text
    from test_p0007_review_concurrency import _pid_of, _start

    holder = _pid_of(db)
    worker, result = _start(action)
    try:
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() "
                    "and :holder = any(pg_blocking_pids(pid)) and wait_event_type='Lock' "
                    "and query like '%pg_advisory_xact_lock(%')"), {"holder": holder}):
                observer.rollback()
                assert monotonic() < deadline, result
    finally:
        db.commit()
    worker.join(timeout=20)
    assert result.get("result") == "ok", result
    assert result["value"].status_code == 409, result["value"].text


def test_confirm_cannot_resurrect_cancelled_claim(engine, db, scene):
    from factoryflow.services import task_service

    client, auth, key, receipt = start(db, scene)
    accept(client, auth, receipt, 5)
    task = claim(client, auth, scene, queue(db, receipt))
    target = scene["bin"].id
    task_service.cancel_task(db, task, actor="receiver", reason="等待质检")
    after_wait(engine, db, lambda: call(client, auth, "CAP-TASK-010", {
        "task_id": task, "line_no": 1, "to_location_id": target}))
    row, = queue(db, receipt)
    assert row.state == "pending" and db.get(WarehouseTask, task).state == "cancelled"
    assert stock(db, scene, "dock") == 5 and stock(db, scene, "bin") == 0


def test_two_posts_split_once(engine, db, scene):
    from factoryflow.services import task_service

    client, auth, key, receipt = start(db, scene)
    accept(client, auth, receipt, 5)
    task = claim(client, auth, scene, queue(db, receipt))
    confirm(client, auth, scene, task, 1, 2)
    task_service.post_task(db, task, actor="receiver")
    after_wait(engine, db, lambda: call(client, auth, "CAP-PA-005", {"task_id": task}))
    assert [(row.state, row.qty) for row in queue(db, receipt)] == [("done", 2), ("pending", 3)]
    assert stock(db, scene, "bin") == 2 and stock(db, scene, "dock") == 3
    assert len(db.scalars(select(StockLedger).where(StockLedger.product_id == scene["product"].id,
                                                     StockLedger.movement_type == "putaway")).all()) == 2


def test_late_failure_rolls_back_posting_and_split(db, scene, monkeypatch):
    from factoryflow.services import task_service

    client, auth, key, receipt = start(db, scene, multi=True)
    for no in (1, 2):
        accept(client, auth, receipt, 4, no)
    task = claim(client, auth, scene, queue(db, receipt))
    for no in (1, 2):
        confirm(client, auth, scene, task, no, 2)
    original = task_service.post
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(kwargs["command_ref"])
        if len(calls) == 2:
            raise task_service.TaskStateError("第二行冲突")
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(task_service, "post", fail_second)
        response = call(client, auth, "CAP-PA-005", {"task_id": task})
        assert response.status_code == 409 and len(set(calls)) == 2
    assert stock(db, scene, "bin") == 0 and stock(db, scene, "dock") == 8
    assert [(r.state, r.qty) for r in queue(db, receipt)] == [("claimed", 4), ("claimed", 4)]
    assert not db.scalars(select(StockLedger).where(StockLedger.product_id == scene["product"].id,
                                                    StockLedger.movement_type == "putaway")).all()
    ok(client, auth, "CAP-PA-005", {"task_id": task})
    assert stock(db, scene, "bin") == 4 and stock(db, scene, "dock") == 4


def test_same_lot_code_uses_posted_product_and_scoped_history(db, scene):
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import Product
    from factoryflow.services.masterdata_service import create_lot
    from test_p00051_capability_http_matrix import operator

    lot = uniq("shared")
    second = Product(sku=uniq("other"), name="同批号其他物料", uom="EA", owner_id=scene["ox"].id,
                     batch_tracked=True)
    db.add(second)
    scene["product"].batch_tracked = True
    db.flush()
    create_lot(db, product_id=second.id, code=lot)
    db.commit()
    client, auth, key, receipt = start(db, scene)
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "lot_code": lot,
                                   "qty": "5", "command_ref": uniq("rcv")})
    first, = queue(db, receipt)
    before = first.identity_id
    where = {"warehouse_id": scene["wh"].id, "product_id": scene["product"].id, "kind": "quality"}
    body = {"action": "convert", "identity_id": before, "location_id": scene["dock"].id,
            "qty": "2", "to_status": "QUARANTINE", "command_ref": uniq("qc"), "reason": "首检"}
    ok(client, auth, "CAP-IE-003", body)
    assert call(client, auth, "CAP-IE-003", body).status_code == 409
    first, remaining = queue(db, receipt)
    assert remaining.identity_id == before and remaining.qty == 3
    identity = db.get(InventoryIdentity, first.identity_id)
    assert identity.quality_status == "QUARANTINE" and first.qty == 2
    assert db.get(Lot, identity.lot_id).product_id == scene["product"].id
    ok(client, auth, "CAP-RET-005", {"identity_id": identity.id, "location_id": scene["dock"].id,
                                    "qty": "2", "approve": True, "command_ref": uniq("qc"), "reason": "通过"})
    assert all(row.identity_id == before for row in queue(db, receipt))
    rows = ok(client, auth, "CAP-WEB-009", where | {"limit": 1, "offset": 1})
    assert rows["total"] == 2 and len(rows["rows"]) == 1
    row, = rows["rows"]
    assert (row["sku"], row["owner_code"], row["location_code"], row["reason"]) == (
        scene["product"].sku, scene["ox"].code, scene["dock"].code, "首检")
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, "CAP-WEB-009", where)["total"] == 0


def test_claim_exception_recovery_and_cancel_after_partial_post(db, scene):
    client, auth, key, receipt = start(db, scene, multi=True)
    for no in (1, 2):
        accept(client, auth, receipt, 3, no)
    task = claim(client, auth, scene, queue(db, receipt))
    ref = {"task_id": task}
    ok(client, auth, "CAP-TASK-008", ref | {"assignee": "clerk"})
    ok(client, auth, "CAP-TASK-004", ref | {"action": "exception", "reason": "位置占用"})
    takeover = ref | {"action": "takeover", "to_actor": "shift2", "reason": "交接班"}
    assert call(client, auth, "CAP-TASK-004", takeover | {"from_actor": "third"}).status_code == 409
    assert ok(client, auth, "CAP-TASK-004", takeover)["assigned_to"] == "shift2"
    confirm(client, auth, scene, task, 2, 3)
    ok(client, auth, "CAP-PA-005", ref)
    assert call(client, auth, "CAP-TASK-009", ref | {"reason": "不能撤销已入位的库存"}).status_code == 409
    assert [r.state for r in queue(db, receipt)] == ["claimed", "done"]
    confirm(client, auth, scene, task, 1, 3)
    ok(client, auth, "CAP-PA-005", ref)
    assert stock(db, scene, "bin") == 6 and stock(db, scene, "dock") == 0
    actors = db.scalars(select(TaskExecution.actor).join(
        TaskLine,
        TaskExecution.task_line_id == TaskLine.id)
        .where(TaskLine.task_id == task)).all()
    assert len(set(actors)) == 1 and "system" not in actors
