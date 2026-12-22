"""停供不解占。关闭仅核清未用切片，不替代任何实作。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.domain.production import ProductionDisposition
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p0007_production import intent, ok
from test_p0007_production_execution import Run, VIEW
from test_p0007_production_notice import start
from test_p0007_production_reservation import stock, CLAIM, ANALYSE
from test_p0007_putaway import claim, confirm, queue
from test_p0007_receipt import accept

CHECK, APPLY = "CAP-PROD-009", "CAP-PROD-010"


def change(run, action):
    preview = run.invoke(CHECK)
    assert action in preview["allowed"], preview
    return run.invoke(APPLY, action=action, reason="生产计划确认", digest=preview["digest"])


def test_withdrawn_work_can_cancel_without_pretending_issue(db, scene):
    run = Run(db, scene)
    before = stock(db, scene)
    preview = run.invoke(CHECK)
    assert set(preview["allowed"]) == {"stop", "cancel"}
    stale = run.key | {"action": "cancel", "digest": preview["digest"], "reason": "取消未执行工单"}
    assert call(run.client, operator(db, scene, owner=scene["oy"].id), APPLY, stale).status_code == 404
    reader = operator(db, scene, permissions={"stock.read", "production.read", "inbound.read", "task.read"})
    assert call(run.client, reader, APPLY, stale).status_code == 404
    assert call(run.client, run.auth, APPLY, stale | {"digest": "0" * 64}).status_code == 409
    batch = run.prepare(2)
    assert run.invoke(CHECK)["allowed"] == ["stop"]
    assert call(run.client, run.auth, APPLY, stale).status_code == 409
    run.step("withdraw", 2, note="未领料", **batch)
    assert change(run, "cancel")["state"] == "cancelled"
    assert stock(db, scene) == (10, 0, before[2])
    assert run.invoke(CHECK)["history"][0]["action"] == "cancel"


def test_no_new_staging_after_stop_partial_use_return_then_close(db, scene):
    run = Run(db, scene)
    task = run.prepare(6)
    run.step("deliver", 6, **task, destination=run.target.code)
    run.step("handover", 6, **task)
    before = stock(db, scene)
    assert change(run, "stop")["state"] == "released"
    assert stock(db, scene) == before
    assert not run.invoke(CHECK)["allowed"]
    assert call(run.client, run.auth, CLAIM, run.key | {"action": "reserve"}).status_code == 409
    run.reject("prepare", 1, piece_id=run.invoke(VIEW)["positions"][0]["piece_id"])
    run.step("consume", 4, **task)
    assert not run.invoke(CHECK)["allowed"]
    run.step("return", 2, **task, note="余料", destination=run.origin.code)
    current = stock(db, scene)
    assert current[:2] == (6, 6)
    assert change(run, "close")["state"] == "closed"
    assert stock(db, scene) == (6, 0, current[2])
    facts = run.invoke(CHECK)
    assert not facts["allowed"] and [h["action"] for h in facts["history"]] == ["stop", "close"]
    line, = facts["history"][1]["lines"]
    assert [D(line[k]) for k in ("qty", "issued", "consumed", "unissued", "reserved")] == [10, 4, 4, 6, 6]


def test_mes_closed_only_after_real_receipt_and_putaway(db, scene):
    run = Run(db, scene, "mes")
    batch = run.prepare(7)
    run.step("deliver", 7, **batch, destination=run.target.code)
    run.step("handover", 7, **batch)
    change(run, "stop")
    run.step("consume", 5, **batch)
    saved = run.invoke(CHECK)
    assert not saved["allowed"]
    receipt = start(run, scene, kind="unused", reference=uniq("rt"), qty="2", **batch)
    assert not run.invoke(CHECK)["allowed"]
    ok(run.client, run.auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": "2",
        "command_ref": uniq("rcv"), "quality_status": "QUARANTINE"})
    pending_row, = queue(db, receipt)
    ok(run.client, run.auth, "CAP-RET-005", {"identity_id": pending_row.identity_id,
        "location_id": pending_row.location_id, "approve": True, "qty": "2",
        "command_ref": uniq("qa"), "reason": "仓库复核余料合格"})
    ok(run.client, run.auth, "CAP-WEB-011", {"receipt_id": receipt})
    pending = run.invoke(CHECK)
    assert not pending["allowed"] and any("上架" in b for b in pending["blockers"])
    task = claim(run.client, run.auth, scene, queue(db, receipt))
    confirm(run.client, run.auth, scene, task, 1, 2)
    ok(run.client, run.auth, "CAP-PA-005", {"task_id": task})
    assert call(run.client, run.auth, APPLY, run.key | {"action": "close", "reason": "旧预览",
        "digest": pending["digest"]}).status_code == 409
    assert change(run, "close")["state"] == "closed"
    assert stock(db, scene)[:2] == (5, 0)
    facts = run.invoke(CHECK)["history"][-1]["lines"][0]
    assert D(facts["returned"]) == 2 and D(facts["issued"]) == 7 and D(facts["consumed"]) == 5


def test_stop_removes_only_free_demand_and_serializes_against_cancel(db, scene, engine):
    from factoryflow.services import production_settlement
    from factoryflow.security.authorization import DataScope
    from test_p0007_putaway import after_wait
    from factoryflow.domain.production import ProductionOrder

    run = Run(db, scene)
    run.invoke(CLAIM, action="release_claims", reason="暂无占用")
    simulation = intent(scene)
    probe = {k: simulation[k] for k in ("required_at", "lines")}
    probe.update(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    assert D(ok(run.client, run.auth, ANALYSE, probe)["rows"][0]["production"]) == 10
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    actor = db.get(ProductionOrder, run.key["order_id"]).created_by
    body = run.key | {"action": "stop", "digest": run.invoke(CHECK)["digest"], "reason": "停供"}
    production_settlement.dispose(db, scope, actor, body, apply=True)
    db.rollback()
    assert not db.scalar(select(ProductionDisposition).where(ProductionDisposition.order_id == body["order_id"]))
    production_settlement.dispose(db, scope, actor, body, apply=True)
    after_wait(engine, db, lambda: call(run.client, run.auth, APPLY, body | {"action": "cancel"}))
    assert ok(run.client, run.auth, ANALYSE, probe)["ready"]
