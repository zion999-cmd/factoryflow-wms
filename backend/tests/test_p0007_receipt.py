"""多车核收、原单短收和审批重验。"""
from decimal import Decimal as D

from sqlalchemy import select, text

from factoryflow.approvals import ApprovalRequest
from factoryflow.domain.inbound import InboundOrder, Receipt, ReceiptVariance
from factoryflow.domain.models import StockLedger
from test_p00051_capability_http_matrix import approve_via_http, call, http, operator, scene, uniq
from test_p0007_document_review import approver, inbound, ok

SHORT, PREVIEW, CLOSE = "CAP-IN-012", "CAP-IN-013", "CAP-WEB-011"


def start(db, scene, *, multi=False):
    client, auth = http(db), operator(db, scene)
    data = inbound(scene, dispatch=True)
    if multi:
        data["lines"].append({"product_id": scene["product"].id, "expected_qty": "6"})
    key = ok(client, auth, "CAP-IN-006", data)["inbound_order_id"]
    return client, auth, key, arrive(client, auth, scene, key)


def arrive(client, auth, scene, key):
    return ok(client, auth, "CAP-IN-007", {"inbound_order_id": key, "receipt_no": uniq("RCV"),
                                          "dock_location_id": scene["dock"].id})["receipt_id"]


def accept(client, auth, receipt, qty, line=1):
    return ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": line,
                                           "command_ref": uniq("received"), "qty": str(qty)})


def plan(client, auth, receipt):
    facts = ok(client, auth, PREVIEW, {"receipt_id": receipt})
    return {"receipt_id": receipt, "digest": facts["digest"], "reason": "供应商确认余量停止交付"}


def detail(client, auth, receipt):
    doc = ok(client, auth, "CAP-WEB-001", {"receipt_id": receipt})
    assert doc["receipts"]["total"] == 1 and doc["orders"]["total"] == 1
    return doc["receipts"]["rows"][0]


def posted(db, scene):
    db.expire_all()
    return sum(db.scalars(select(StockLedger.qty_change).where(StockLedger.product_id == scene["product"].id)))


def test_continue_two_batches_then_close_full(db, scene):
    client, auth, key, first = start(db, scene, multi=True)
    batch = {"receipt_id": first, "finish_batch": True}
    assert call(client, auth, CLOSE, batch).status_code == 422
    accept(client, auth, first, 4)
    accept(client, auth, first, 2, line=2)
    assert call(client, auth, CLOSE, {"receipt_id": first, "allow_short": True}).status_code == 422
    assert ok(client, auth, CLOSE, batch)["state"] == "closed"
    assert posted(db, scene) == 6 and db.get(InboundOrder, key).state == "partially_received"
    second = arrive(client, auth, scene, key)
    doc = detail(client, auth, second)
    assert doc["order_no"] == db.get(InboundOrder, key).order_no
    assert [D(row["remaining_qty"]) for row in doc["lines"]] == [6, 4]
    accept(client, auth, second, 6)
    accept(client, auth, second, 4, line=2)
    assert call(client, auth, PREVIEW, {"receipt_id": second}).status_code == 409
    ok(client, auth, CLOSE, {"receipt_id": second})
    assert posted(db, scene) == 16 and db.get(InboundOrder, key).state == "closed"
    assert not db.scalar(select(ReceiptVariance.id).where(ReceiptVariance.receipt_id.in_([first, second])))


def test_independent_short_settlement_rollback_retry_and_replay(db, scene):
    client, auth, key, receipt = start(db, scene, multi=True)
    accept(client, auth, receipt, 4)
    data = plan(client, auth, receipt)
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(client, other, PREVIEW, {"receipt_id": receipt}).status_code == 404
    assert client.post("/v1/approvals", headers=other, json={
        "capability_id": SHORT, "payload": data}).status_code == 404
    missing = call(client, auth, SHORT, data)
    assert missing.status_code == 400 and missing.headers["x-error-code"] == "APPROVAL_INVALID"
    approval, _ = approve_via_http(db, client, scene, auth, SHORT, data)
    record = db.scalar(select(ApprovalRequest).where(ApprovalRequest.approval_id == approval))
    assert record.subject_facts["order_no"] == db.get(InboundOrder, key).order_no
    assert [D(row["missing"]) for row in record.subject_facts["items"]] == [6, 6]
    assert ok(client, auth, PREVIEW, {"receipt_id": receipt})["pending"] == {
        "approval_id": approval, "reason": data["reason"]}
    changed = call(client, auth, SHORT, {**data, "reason": "更换原因"}, approval=approval)
    assert changed.status_code == 400 and changed.headers["x-error-code"] == "APPROVAL_INVALID"
    body = {"payload": data, "command_ref": uniq("short"), "approval_token": approval}
    db.execute(text(f"ALTER TABLE receipt_variance ADD CONSTRAINT stop_{receipt} CHECK (receipt_id <> {receipt})"))
    db.commit()
    try:
        assert client.post("/v1/capabilities/" + SHORT, headers=auth, json=body).status_code == 409
        assert posted(db, scene) == 4 and record.status == "approved"
        assert db.get(Receipt, receipt).state == "receiving"
    finally:
        db.execute(text(f"ALTER TABLE receipt_variance DROP CONSTRAINT stop_{receipt}"))
        db.commit()
    for again in (False, True):
        response = client.post("/v1/capabilities/" + SHORT, headers=auth, json=body)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is again
        assert posted(db, scene) == 4 and record.status == "consumed"
        assert db.get(InboundOrder, key).state == "closed"
        rows = db.scalars(select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt)).all()
        assert len(rows) == 2
        assert all(v.kind == "short_receipt" and v.qty == 6 and v.approval_grant_id == approval
                   and v.decided_by == record.decided_by and v.note == data["reason"] for v in rows)
    assert [D(row["short_qty"]) for row in detail(client, auth, receipt)["lines"]] == [6, 6]
    from factoryflow.identity import set_scopes

    set_scopes(db, code=record.requested_by, owner_ids={scene["oy"].id})
    db.commit()
    assert client.post("/v1/capabilities/" + SHORT, headers=auth, json=body).status_code == 404
    assert posted(db, scene) == 4


def test_new_arrival_and_quantity_invalidate_short(db, scene):
    client, auth, key, receipt = start(db, scene)
    data = plan(client, auth, receipt)
    reviewer, _ = approver(db, scene)
    created = client.post("/v1/approvals", headers=auth, json={"capability_id": SHORT, "payload": data})
    assert created.status_code == 200
    url = "/v1/approvals/" + created.json()["approval_id"] + "/decide"
    assert client.post(url, headers=auth, json={"approve": True}).status_code == 403
    accept(client, auth, receipt, 1)
    assert client.post(url, headers=reviewer, json={"approve": True}).status_code == 409
    data = plan(client, auth, receipt)
    approval, _ = approve_via_http(db, client, scene, auth, SHORT, data)
    accept(client, auth, receipt, 3)
    assert call(client, auth, SHORT, data, approval=approval).status_code == 409
    data = plan(client, auth, receipt)
    approval, _ = approve_via_http(db, client, scene, auth, SHORT, data)
    second = arrive(client, auth, scene, key)
    assert call(client, auth, SHORT, data, approval=approval).status_code == 409
    ok(client, auth, CLOSE, {"receipt_id": receipt, "finish_batch": True})
    data = plan(client, auth, second)
    approval, _ = approve_via_http(db, client, scene, auth, SHORT, data)
    ok_result = call(client, auth, SHORT, data, approval=approval)
    assert ok_result.status_code == 200, ok_result.text
    assert posted(db, scene) == 4 and db.get(InboundOrder, key).state == "closed"


def test_open_excess_blocks_short_then_refused_without_posting(db, scene):
    client, auth, key, receipt = start(db, scene, multi=True)
    accept(client, auth, receipt, 12)
    assert call(client, auth, PREVIEW, {"receipt_id": receipt}).status_code == 409
    assert D(detail(client, auth, receipt)["lines"][0]["undecided_qty"]) == 2
    variance = db.scalar(select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt))
    ok(client, auth, "CAP-IN-010", {"variance_id": variance.id, "reason_code": "超出采购计划"})
    assert D(detail(client, auth, receipt)["lines"][0]["rejected_qty"]) == 2
    assert posted(db, scene) == 10 and plan(client, auth, receipt)


def test_late_confirmation_waits_for_close_then_refuses(engine, db, scene):
    from time import monotonic
    from factoryflow.services import inbound_service
    from test_p0007_review_concurrency import _pid_of, _start

    client, auth, key, receipt = start(db, scene)
    accept(client, auth, receipt, 4)
    inbound_service.close_receipt(db, receipt, finish_batch=True, actor="dock")
    holder = _pid_of(db)
    task, outcome = _start(lambda: call(client, auth, "CAP-IN-008", {
        "receipt_id": receipt, "line_no": 1, "qty": "6", "command_ref": uniq("late")}))
    try:
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() "
                    "and :holder = any(pg_blocking_pids(pid)) and wait_event_type='Lock' "
                    "and query like '%inbound_order%FOR UPDATE%')"), {"holder": holder}):
                observer.rollback()
                assert monotonic() < deadline, outcome
    finally:
        db.commit()
    task.join(timeout=20)
    assert outcome.get("result") == "ok", outcome
    response = outcome["value"]
    assert response.status_code == 409, response.text
    assert posted(db, scene) == 4
    assert db.get(InboundOrder, key).lines[0].received_qty == 4
    assert db.get(Receipt, receipt).state == "closed"


def test_nested_quality_and_lot_cannot_override_receiving_policy(db, scene):
    product = scene["product"]
    product.inspection_required = True
    db.commit()
    client, auth, key, receipt = start(db, scene)
    for invalid in ({"quality_status": "AVAILABLE"}, {"lot_code": "OTHER"}):
        payload = {"receipt_id": receipt, "line_no": 1, "lot_code": "LOT-1", "qty": "2",
                   "command_ref": uniq("nested"), "hu_allocations": [{"qty": "2", **invalid}]}
        response = call(client, auth, "CAP-IN-008", payload)
        assert response.status_code == 422, response.text
        assert posted(db, scene) == 0
    accept(client, auth, receipt, 2)
    from factoryflow.domain.models import InventoryIdentity
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.product_id == product.id))
    assert posted(db, scene) == 2 and identity.quality_status == "QUARANTINE"


def test_accept_serial_excess_keeps_scanned_identity_and_demand(db, scene):
    from factoryflow.domain.inbound import PutawayDemand
    from factoryflow.domain.masterdata import Serial
    from factoryflow.domain.models import InventoryIdentity

    scene["product"].serial_controlled = True
    db.commit()
    client, auth, key, receipt = start(db, scene)
    serials = [uniq("SN") for _ in range(11)]
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": "11",
                                   "command_ref": uniq("serial"), "serials": serials})
    assert posted(db, scene) == 10
    variance = db.scalar(select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt))
    identity = db.get(InventoryIdentity, variance.identity_id)
    assert db.get(Serial, identity.serial_id).serial_no == serials[-1]
    payload = {"variance_id": variance.id, "reason": "补充供货已确认"}
    approval, _ = approve_via_http(db, client, scene, auth, "CAP-IN-011", payload)
    response = call(client, auth, "CAP-IN-011", payload, approval=approval)
    assert response.status_code == 200, response.text
    assert posted(db, scene) == 11
    assert db.scalar(select(StockLedger.qty_change).where(StockLedger.identity_id == identity.id)) == 1
    assert db.scalar(select(PutawayDemand.qty).where(PutawayDemand.identity_id == identity.id)) == 1
    ok(client, auth, CLOSE, {"receipt_id": receipt})


def test_receiving_enforces_whole_hu_weight(db, scene):
    from factoryflow.services import equipment_service, hu_service

    scene["product"].unit_net_weight_kg = D("2")
    small = equipment_service.create_hu_type(db, code=uniq("LIGHT")[:15],
                                             max_weight_kg="3", tare_weight_kg="0.5")
    box = hu_service.create_hu(db, code=uniq("BOX"), hu_type=small.code,
                               owner_id=scene["ox"].id, warehouse_id=scene["wh"].id)
    db.commit()
    client, auth, key, receipt = start(db, scene)
    payload = {"receipt_id": receipt, "line_no": 1, "qty": "1",
               "hu_allocations": [{"hu_id": box.id, "qty": "1"}]}
    ok(client, auth, "CAP-IN-008", {**payload, "command_ref": uniq("first")})
    response = call(client, auth, "CAP-IN-008", {**payload, "command_ref": uniq("next")})
    assert response.status_code == 422 and "EQUIPMENT_RULE_VIOLATION" in response.text
    assert posted(db, scene) == 1
    assert db.get(InboundOrder, key).lines[0].received_qty == 1
