"""按生产实作核对两种责任模式、在手、出账及原始切片。"""
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.production import ProductionEvent
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked
from test_p0007_production import WRITE, create, ok
from test_p0007_production_reservation import CLAIM, ANALYSE, stock

EXEC, VIEW = "CAP-PROD-005", "CAP-PROD-006"


class Run:
    def __init__(self, db, scene, mode="wms", same=False, stocked=True):
        self.client, self.auth = http(db), operator(db, scene)
        if stocked:
            _stocked(db, self.client, self.auth, scene, 10)
        self.target = scene["bin"] if same else scene["bin2"]
        self.origin = scene["bin"]
        data = create(scene, custody=mode, location_id=self.target.id)
        self.key = {"order_id": ok(self.client, self.auth, WRITE, data)["id"], "version": 1}
        self.invoke(WRITE, action="release")
        self.invoke(CLAIM, action="reserve")

    def invoke(self, cap, **body):
        result = ok(self.client, self.auth, cap, self.key | body)
        if "version" in result:
            self.key["version"] = result["version"]
        return result

    def step(self, action, qty, **body):
        return self.invoke(EXEC, **dict({"action": action, "qty": str(qty), "event_no": uniq("event")}, **body))

    def prepare(self, qty):
        piece = self.invoke(VIEW)["positions"][0]["piece_id"]
        return {"task_id": self.step("prepare", qty, piece_id=piece)["task_id"]}

    def reject(self, action, qty, **body):
        result = call(self.client, self.auth, EXEC, self.key | {
            "action": action, "qty": str(qty), "event_no": uniq("bad")} | body)
        assert result.status_code == 409, result.text


@pytest.mark.parametrize("mode", ["wms", "mes"])
def test_no_double_issue(db, scene, mode):
    run = Run(db, scene, mode)
    initial = stock(db, scene)
    task = run.prepare(6)
    assert D(run.invoke(VIEW)["positions"][0]["qty"]) == 4
    assert stock(db, scene) == initial
    run.reject("consume", 1, **task)
    run.reject("deliver", 6, **task, destination=scene["bin"].code)
    assert call(run.client, run.auth, CLAIM, run.key | {"action": "release_claims", "reason": "误点"}).status_code == 409
    assert ok(run.client, run.auth, "CAP-PA-006", task)["kind"] == "task"
    assert call(run.client, run.auth, "CAP-TASK-010", task | {"line_no": 1}).status_code == 409
    run.step("deliver", 6, destination=run.target.code, **task)
    assert stock(db, scene) == (10, 10, initial[2] + 2)
    assert db.scalar(select(StockBalance.reserved).where(StockBalance.location_id == run.target.id)) == 6
    run.reject("consume", 1, **task)
    sent = run.step("handover", 6, **task)
    mes = mode == "mes"
    assert D(sent["issued"]) == (6 if mes else 0)
    assert stock(db, scene)[:2] == ((4, 4) if mes else (10, 10))
    run.reject("handover", 6, **task)
    if mes:
        run.reject("return", 1, **task, destination=run.origin.code, note="余料")
    used = run.step("consume", 4, **task)
    assert D(used["issued"]) == (0 if mes else 4)
    run.reject("consume", 1, event_no=used["event_no"], **task)
    run.reject("consume", 3, **task)
    run.step("consume", 2, **task)
    assert stock(db, scene) == (4, 4, initial[2] + (3 if mes else 4))
    run.reject("consume", 1, **task)
    assert call(run.client, run.auth, CLAIM, run.key | {"action": "reserve"}).status_code == 409
    result = run.invoke(ANALYSE)
    assert result["ready"] and D(result["rows"][0]["issued"]) == 6
    assert D(result["rows"][0]["covered"]) == 4
    batch, = run.invoke(VIEW)["feeds"]
    assert batch["state"] == "done" and len(batch["events"]) == 5
    assert sum(D(e["issued"]) for e in batch["events"]) == 6
    assert sum(db.scalars(select(StockLedger.qty_change).where(
        StockLedger.product_id == scene["product"].id, StockLedger.movement_type.in_(
            ("production_consume", "production_handover"))))) == -6
    assert len(list(db.scalars(select(ProductionEvent).where(ProductionEvent.task_id == task["task_id"])))) == 5


def test_return_and_resupply_original_group(db, scene):
    run = Run(db, scene)
    task = run.prepare(2)
    run.step("withdraw", 2, **task, note="原批次撤销")
    run.reject("deliver", 2, **task, destination=run.target.code)
    task = run.prepare(7)
    run.step("deliver", 7, **task, destination=run.target.code)
    run.step("return", 1, destination=run.origin.code, note="备多", **task)
    run.step("handover", 6, **task)
    run.step("consume", 4, **task)
    run.step("return", 2, destination=run.origin.code, note="未消耗", **task)
    assert stock(db, scene)[:2] == (6, 6)
    assert D(run.invoke(VIEW)["positions"][0]["qty"]) == 6
    run.reject("return", 1, destination=run.origin.code, note="重复", **task)
    another = run.prepare(6)
    run.step("deliver", 6, **another, destination=run.target.code)
    run.step("handover", 6, **another)
    run.step("consume", 6, **another)
    assert stock(db, scene)[:2] == (0, 0)
    assert not run.invoke(VIEW)["positions"]
    assert run.invoke(ANALYSE)["ready"]
    assert call(run.client, run.auth, CLAIM, run.key | {"action": "reserve"}).status_code == 409


def test_same_position_withdrawal_scope_and_replay(db, scene):
    run = Run(db, scene, same=True)
    before = stock(db, scene)
    task = run.prepare(5)
    actual = run.key | task | {"action": "deliver", "qty": "5", "destination": run.target.code,
                               "event_no": uniq("deliver")}
    body = {"command_ref": uniq("once"), "payload": actual}
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(run.client, other, VIEW, run.key).status_code == 404
    assert call(run.client, other, EXEC, actual).status_code == 404
    url = "/v1/capabilities/" + EXEC
    first = run.client.post(url, headers=run.auth, json=body)
    assert first.status_code == 200, first.text
    replay = run.client.post(url, headers=run.auth, json=body)
    assert replay.status_code == 200 and replay.json()["replayed"]
    assert replay.json()["result"] == first.json()["result"]
    assert stock(db, scene) == before


def test_consumption_rollback_and_race(db, scene, engine):
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import production_execution
    from test_p0007_putaway import after_wait

    run = Run(db, scene)
    task = run.prepare(8)
    run.step("deliver", 8, **task, destination=run.target.code)
    run.step("handover", 8, **task)
    actor = run.invoke(VIEW)["feeds"][0]["events"][0]["actor"]
    frozen = stock(db, scene)
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    body = run.key | task | {"action": "consume", "event_no": uniq("WO"), "qty": "5"}
    production_execution.apply(db, scope, actor, body)
    db.rollback()
    assert stock(db, scene) == frozen
    production_execution.apply(db, scope, actor, body)
    after_wait(engine, db, lambda: call(run.client, run.auth, EXEC, body | {"event_no": uniq("race")}))
    assert stock(db, scene) == (5, 5, frozen[2] + 1)


def test_recheck_capacity_and_blocked_lot(db, scene):
    from datetime import timedelta
    from test_p0007_shelf_life import stocked, today

    _, _, lot, _ = stocked(db, scene)
    lot.expiry_date = today() + timedelta(days=12)
    db.commit()
    run = Run(db, scene, stocked=False)
    task = run.prepare(6)
    before = stock(db, scene)
    run.target.capacity = D(3)
    db.commit()
    run.reject("deliver", 6, destination=run.target.code, **task)
    run.target.capacity = D(20)
    lot.batch_blocked = True
    db.commit()
    run.reject("deliver", 6, destination=run.target.code, **task)
    assert stock(db, scene) == before
    lot.batch_blocked = False
    db.commit()
    run.step("deliver", 6, destination=run.target.code, **task)
    assert stock(db, scene) == (10, 10, before[2] + 2)
    run.step("handover", 6, **task)
    run.step("consume", 3, **task)
    from test_p0007_lot_trace import CAP, criteria
    usage = criteria(scene, view="usage", lot_id=lot.id)
    rows = ok(run.client, run.auth, CAP, usage)["rows"]
    assert [(e["action"], D(e["issued_qty"])) for e in rows] == [
        ("consume", 3), ("handover", 0), ("deliver", 0)]
    assert {e["order_id"] for e in rows} == {run.key["order_id"]}
    stock_only = operator(db, scene, permissions={"stock.read"})
    assert call(run.client, stock_only, CAP, usage).status_code == 403


@pytest.mark.parametrize("serial", [True, False])
def test_real_receipt_tracked_supply(db, scene, serial):
    from factoryflow.services import hu_service
    from test_p0007_putaway import start, queue, claim, confirm

    qty = 1 if serial else 10
    if serial:
        scene["product"].serial_controlled = True
        code = uniq("SN")
        extra = {"serials": [code]}
    else:
        hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id, warehouse_id=scene["wh"].id)
        extra = {"hu_allocations": [{"hu_id": hu.id, "qty": str(qty)}]}
    db.commit()
    client, auth, _, receipt = start(db, scene)
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": str(qty),
                                     "command_ref": uniq("arrived"), **extra})
    put = claim(client, auth, scene, queue(db, receipt))
    ok(client, auth, "CAP-TASK-008", {"task_id": put, "assignee": "clerk"})
    confirm(client, auth, scene, put, 1, qty)
    ok(client, auth, "CAP-PA-005", {"task_id": put})
    run = Run(db, scene, stocked=False)
    if not serial:
        run.reject("prepare", 2, piece_id=run.invoke(VIEW)["positions"][0]["piece_id"])
    task = run.prepare(qty)
    if serial:
        run.reject("deliver", qty, destination=run.target.code, serial="mismatch", **task)
        task["serial"] = code
    run.step("deliver", qty, destination=run.target.code, **task)
    if not serial:
        db.expire_all()
        assert hu.location_id == run.target.id
    run.step("handover", qty, **task)
    run.step("consume", qty, **task)
    assert stock(db, scene)[:2] == (0, 0)
