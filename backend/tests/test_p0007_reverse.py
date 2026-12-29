"""真实岗位、原发运与退供现场实绩。"""
from decimal import Decimal as D

from sqlalchemy import select, func
from factoryflow.domain.models import StockBalance, StockLedger, InventoryIdentity
from factoryflow.domain.returns import ReturnLine, ReverseStep
from factoryflow.services import return_service as core
from test_p00051_capability_http_matrix import approve_via_http, call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked, _stage
from test_p0007_packing import pick, ok, draft, pack, open_box

READ, END, DO, QA = ("CAP-RET-007", "CAP-RET-008", "CAP-RET-009", "CAP-RET-010")


def filters(scene, kind):
    return dict(kind=kind, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)


def shipped(db, c, auth, scene, qty=5, *, partner=None, ordered=None):
    order, binding = pick(db, scene, c, auth, _stage(db, scene), ordered or qty, partner=partner)
    code, _ = open_box(db, scene, c, auth)
    packed = ok(c, auth, "CAP-OUT-012", pack(code, order, binding.id, qty))
    ok(c, auth, "CAP-OUT-012", {"action": "seal", "code": code})
    sid = ok(c, auth, "CAP-WEB-010", draft(order, packed["binding_id"], qty))["shipment_id"]
    ok(c, auth, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    ok(c, auth, "CAP-OUT-005", {"shipment_id": sid})
    from factoryflow.domain.outbound import ShipmentLine
    line = db.scalar(select(ShipmentLine).where(ShipmentLine.shipment_id == sid))
    return sid, line.id


def request(scene, sid, lid, qty="5"):
    return dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, shipment_id=sid,
                order_no=uniq("RMA"), lines=[dict(product_id=scene["product"].id,
                shipment_line_id=lid, qty=qty)])


def receipt(scene, oid, qty):
    return dict(return_order_id=oid, receipt_no=uniq("RR"), location_id=scene["bin2"].id,
                lines=[dict(line_no=1, qty=str(qty))])


def step(c, auth, key, action, **fields):
    data = ok(c, auth, READ, key)
    return dict(key, action=action, version=data["version"], command_ref=uniq("step"),
                evidence=uniq("proof"), **fields)


def test_partial_rma_quality_and_balance(db, scene):
    c, auth = http(db), operator(db, scene)
    qa = operator(db, scene, permissions=["return.quality", "return.read"])
    other = operator(db, scene, owner=scene["oy"].id)
    _stocked(db, c, auth, scene)
    source = shipped(db, c, auth, scene)
    payload = request(scene, *source)
    assert call(c, auth, "CAP-RET-001", payload | {"lines": payload["lines"] * 2}).status_code == 422
    key = {"order_id": ok(c, auth, "CAP-RET-001", payload)["return_order_id"]}
    assert call(c, other, READ, key).status_code == 404
    assert call(c, other, READ, filters(scene, "shipment")).status_code == 404
    for index, amount in enumerate((2, 1)):
        received = receipt(scene, key["order_id"], amount)
        ok(c, auth, "CAP-RET-003", received)
        assert ok(c, auth, "CAP-RET-003", received)["replayed"]
        intake = ok(c, qa, READ, key)["events"][-1]
        assert intake["action"] == "receive"
        wrong = step(c, qa, key, "release", intake_id=intake["id"])
        assert call(c, qa, QA, wrong).status_code == 409
        assert call(c, auth, END, step(c, auth, key, "cancel")).status_code == 409
        for cmd in (("pass", "release") if index == 0 else ("fail", "block")):
            body = step(c, qa, key, cmd, intake_id=intake["id"])
            assert not ok(c, qa, QA, body)["replayed"]
            assert ok(c, qa, QA, body)["replayed"]
            assert call(c, other, QA, body).status_code == 404
    assert call(c, auth, "CAP-RET-003", receipt(scene, key["order_id"], 3)).status_code == 422
    assert call(c, auth, END, step(c, auth, key, "close")).status_code == 409
    assert call(c, auth, END, step(c, auth, key, "cancel")).status_code == 409
    pending, = [e for e in ok(c, qa, READ, key)["events"] if e.get("pending")]
    ok(c, qa, QA, step(c, qa, key, "rework", block_id=pending["id"]))
    assert call(c, qa, QA, step(c, qa, key, "rework", block_id=pending["id"])).status_code == 409
    ok(c, auth, END, step(c, auth, key, "cancel"))
    row, = ok(c, auth, READ, filters(scene, "shipment"))["rows"]
    assert row["hu"] and D(row["remaining"]) == 2
    assert call(c, auth, "CAP-RET-001", request(scene, *source, qty="3")).status_code == 422
    ok(c, auth, "CAP-RET-001", request(scene, *source, qty="2"))
    db.expire_all()
    balances = dict(db.execute(select(InventoryIdentity.quality_status, StockBalance.on_hand)
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .where(StockBalance.location_id == scene["bin2"].id)).all())
    assert balances == {"QUARANTINE": 0, "BLOCKED": 1, "AVAILABLE": 2}


def vendor(scene, row, qty):
    return dict(doc_no=uniq("VEND"), warehouse_id=scene["wh"].id, receipt_id=row["source_id"],
        reason="来料包装规格偏差", staged=True, post=True, lines=[dict(identity_id=row["identity_id"],
            location_id=row["location_id"], qty=str(qty))])


def test_supplier_partial_and_feedback(db, scene, monkeypatch):
    c, auth = http(db), operator(db, scene)
    item = _stocked(db, c, auth, scene, 10)
    def snapshot():
        db.expire_all()
        return db.execute(select(StockBalance.on_hand, StockBalance.reserved).where(
            StockBalance.location_id == scene["bin"].id, StockBalance.identity_id == item.id)).one()
    for cancel in (True, False):
        row, = ok(c, auth, READ, filters(scene, "receipt"))["rows"]
        n = 5 if cancel else 7
        assert D(row["remaining"]) == (10 if cancel else 7)
        body = vendor(scene, row, n)
        approval, _ = approve_via_http(db, c, scene, auth, "CAP-RET-002", body)
        answer = call(c, auth, "CAP-RET-002", body, approval=approval)
        assert answer.status_code == 200, answer.text
        key = {"document_id": answer.json()["result"]["document_id"]}
        before = snapshot()[0]
        def do(action, qty):
            return step(c, auth, key, action, line_no=1, qty=str(qty))
        assert call(c, auth, DO, do("ship", n)).status_code == 409
        ok(c, auth, DO, do("reserve", n))
        ok(c, auth, DO, do("pick", n))
        assert snapshot() == (before, n)
        assert call(c, auth, DO, step(c, auth, key, "cancel")).status_code == 409
        shipping = do("ship", 3)
        if cancel:
            from factoryflow.services import reverse_execution
            from factoryflow.errors import ConflictError
            real = reverse_execution.post
            def abort(*args, **kwargs):
                real(*args, **kwargs)
                raise ConflictError("模拟发运过账后事务中断")
            with monkeypatch.context() as patch:
                patch.setattr(reverse_execution, "post", abort)
                assert call(c, auth, DO, shipping).status_code == 409
            assert snapshot() == (before, n)
            assert not db.scalar(select(ReverseStep.id).where(ReverseStep.command_ref == shipping["command_ref"]))
        ok(c, auth, DO, shipping)
        assert ok(c, auth, DO, shipping)["replayed"]
        assert snapshot() == (before-3, n-3)
        if cancel:
            ok(c, auth, DO, do("unpick", n-3))
            ok(c, auth, DO, step(c, auth, key, "cancel"))
            assert snapshot() == (7, 0)
        else:
            ok(c, auth, DO, do("ship", n-3))
            ok(c, auth, DO, step(c, auth, key, "close"))
            assert snapshot() == (0, 0)
    assert db.scalar(select(func.sum(StockLedger.qty_change)).where(
        StockLedger.identity_id == item.id, StockLedger.movement_type == "supplier_return")) == -10
    assert not core.reverse_invariant_violations(db)



def test_wms_split_return_preserves_source_pallet_and_reservation(db, scene):
    from test_p0007_depallet_pack_chain import _own_pallet
    from test_p0007_production_execution import Run
    from test_p0007_production_reservation import stock
    _, pallet = _own_pallet(db, scene, 10)
    run = Run(db, scene, stocked=False)
    feed = run.prepare(10)
    run.step("deliver", 10, destination=run.target.code, **feed)
    run.step("handover", 10, **feed)
    run.step("consume", 3, **feed)
    run.step("return", 2, destination=run.origin.code, note="核对原批次完好", **feed)
    db.expire_all()
    assert pallet.location_id == run.target.id
    rows = db.execute(select(StockBalance.location_id, InventoryIdentity.hu_id,
        StockBalance.on_hand, StockBalance.reserved).join(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id, StockBalance.on_hand > 0)).all()
    assert set(rows) == {(run.target.id, pallet.id, 5, 5), (run.origin.id, None, 2, 2)}
    run.reject("consume", 6, **feed)
    run.step("consume", 5, **feed)
    assert stock(db, scene)[:2] == (2, 2)
    assert run.prepare(2)["task_id"] != feed["task_id"]



def test_block_scrap_and_revoked_replay(db, scene):
    from factoryflow.identity import set_scopes
    c, auth = http(db), operator(db, scene)
    qa = operator(db, scene, permissions=["return.read", "return.quality"])
    _stocked(db, c, auth, scene)
    sid, lid = shipped(db, c, auth, scene)
    key = {"order_id": ok(c, auth, "CAP-RET-001", request(scene, sid, lid))["return_order_id"]}
    ok(c, auth, "CAP-RET-003", receipt(scene, key["order_id"], 5))
    intake, = ok(c, auth, READ, key)["events"]
    for action in ("fail", "block"):
        body = step(c, qa, key, action, intake_id=intake["id"])
        ok(c, qa, QA, body)
    blocked = ok(c, qa, READ, key)["events"][-1]
    set_scopes(db, code=blocked["actor"], warehouse_ids={scene["wh"].id}, owner_ids={scene["oy"].id})
    db.commit()
    assert call(c, qa, QA, body).status_code == 404
    assert call(c, auth, END, step(c, auth, key, "close")).status_code == 409
    payload = blocked["scrap"]
    proof, _ = approve_via_http(db, c, scene, auth, "CAP-RET-004", payload)
    response = call(c, auth, "CAP-RET-004", payload, approval=proof)
    assert response.status_code == 200, response.text
    assert ok(c, auth, READ, key)["events"][-1]["action"] == "scrap"
    ok(c, auth, END, step(c, auth, key, "close"))
    assert db.scalar(select(func.sum(StockLedger.qty_change)).where(
        StockLedger.location_id == scene["bin2"].id, StockLedger.movement_type == "scrap")) == -5


def test_rma_limit_observed_after_warehouse_lock(db, engine, scene):
    from sqlalchemy.orm import Session
    from factoryflow.services.locks import RESERVATION_LOCK_NS
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait
    c, auth = http(db), operator(db, scene)
    _stocked(db, c, auth, scene)
    source = shipped(db, c, auth, scene)
    first = request(scene, *source, qty="3")
    second = request(scene, *source, qty="3")
    core.create_return_order(db, **first)
    def compete():
        with Session(engine) as worker:
            try:
                core.create_return_order(worker, **second)
            except core.ReturnError as exc:
                return str(exc)
            worker.commit()
            return "accepted"
    worker, result = _start(compete)
    try:
        _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=first["warehouse_id"],
                            holder_pid=_pid_of(db))
    finally:
        db.commit()
    worker.join(timeout=20)
    assert result.get("result") == "ok" and "remains returnable" in result["value"], result
    assert db.scalar(select(func.sum(ReturnLine.expected_qty)).where(ReturnLine.shipment_line_id == source[1])) == 3
