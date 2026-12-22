"""生产入库需求与实收分开，制造接管后消耗与退回不可重用同一数量。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.models import InventoryIdentity, Product, StockBalance
from factoryflow.domain.production import ProductionNotice
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p0007_production import ok
from test_p0007_production_execution import Run, VIEW
from test_p0007_production_reservation import stock
from test_p0007_putaway import claim, confirm, queue
from test_p0007_receipt import arrive, accept

CREATE, READ = "CAP-PROD-007", "CAP-PROD-008"


def start(run, scene, **payload):
    result = run.invoke(CREATE, **payload)
    doc = result["inbound_id"]
    ok(run.client, run.auth, "CAP-WEB-013", {"inbound_order_id": doc})
    return arrive(run.client, run.auth, scene, doc)


def finished(product):
    return {"kind": "finished", "reference": uniq("DONE"),
            "item": {"product_id": product.id, "qty": "5", "uom": product.uom}}


def test_finished_is_not_stock_until_received(db, scene):
    run = Run(db, scene)
    fg = Product(sku=uniq("FG"), name="成品", owner_id=scene["ox"].id, uom="EA")
    foreign = Product(sku=uniq("FG"), name="异主成品", owner_id=scene["oy"].id, uom="EA")
    db.add_all([fg, foreign])
    db.commit()
    before = stock(db, scene)
    data = finished(fg)
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(run.client, other, CREATE, run.key | data).status_code == 404
    assert call(run.client, run.auth, CREATE, run.key | finished(foreign)).status_code == 404
    receipt = start(run, scene, **data)
    assert call(run.client, run.auth, CREATE, run.key | data).status_code == 409
    assert call(run.client, other, READ, run.key).status_code == 404
    first, = run.invoke(READ)["rows"]
    assert first["state"] == "open" and D(first["received"]) == D(first["putaway"]) == 0
    assert stock(db, scene) == before
    accept(run.client, run.auth, receipt, 2)
    part, = run.invoke(READ)["rows"]
    assert D(part["received"]) == 2 and D(part["putaway"]) == 0
    accept(run.client, run.auth, receipt, 3)
    ok(run.client, run.auth, "CAP-WEB-011", {"receipt_id": receipt})
    for demand in queue(db, receipt):
        task = claim(run.client, run.auth, scene, [demand])
        confirm(run.client, run.auth, scene, task, 1, demand.qty)
        ok(run.client, run.auth, "CAP-PA-005", {"task_id": task})
    row, = run.invoke(READ)["rows"]
    assert D(row["received"]) == D(row["putaway"]) == 5
    assert db.scalar(select(func.sum(StockBalance.on_hand)).where(StockBalance.product_id == fg.id)) == 5
    assert stock(db, scene)[:2] == before[:2]
    run.invoke(CREATE, **finished(fg))
    page = run.invoke(READ, limit=1, offset=1)
    assert page["total"] == 2 and page["rows"] == [row]


def test_mes_defect_and_unused_share_budget(db, scene):
    run = Run(db, scene, "mes")
    task = run.prepare(8)
    run.step("deliver", 8, destination=run.target.code, **task)
    plan = {"reference": uniq("RT"), "kind": "defect", "qty": "2", **task}
    assert call(run.client, run.auth, CREATE, run.key | plan).status_code == 409
    run.step("handover", 8, **task)
    run.step("consume", 3, **task)
    receipt = start(run, scene, **plan)
    run.reject("consume", 4, **task)
    assert D(run.invoke(VIEW)["feeds"][0]["remaining"]) == 3
    assert stock(db, scene)[:2] == (2, 2)
    body = {"receipt_id": receipt, "line_no": 1, "qty": "2", "command_ref": uniq("receive")}
    assert call(run.client, run.auth, "CAP-IN-008", body).status_code == 409
    body.update(quality_status="QUARANTINE", command_ref=uniq("blocked"))
    assert call(run.client, run.auth, "CAP-IN-008", body | {"qty": "3"}).status_code == 409
    ok(run.client, run.auth, "CAP-IN-008", body | {"command_ref": uniq("real")})
    assert db.scalar(select(StockBalance.on_hand).join(InventoryIdentity,
        StockBalance.identity_id == InventoryIdentity.id).where(StockBalance.warehouse_id == scene["wh"].id,
        InventoryIdentity.quality_status == "QUARANTINE")) == 2
    remaining = plan | {"kind": "unused", "reference": uniq("RT"), "qty": "4"}
    assert call(run.client, run.auth, CREATE, run.key | remaining).status_code == 409
    second = start(run, scene, **(remaining | {"qty": "3"}))
    run.reject("consume", 1, **task)
    inbound = {"receipt_id": second, "line_no": 1, "qty": "3", "command_ref": uniq("receive")}
    before = stock(db, scene)
    assert call(run.client, run.auth, "CAP-IN-008", inbound).status_code == 409
    assert stock(db, scene) == before
    ok(run.client, run.auth, "CAP-IN-008", inbound | {"quality_status": "QUARANTINE"})
    assert db.scalar(select(func.sum(StockBalance.on_hand)).join(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE")) == 5
    assert stock(db, scene)[:2] == (7, 2)
    assert run.invoke(VIEW)["feeds"][0]["state"] == "committed"


def test_notice_rollback_and_stale_competing_return(db, scene, engine):
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import production_notice
    from test_p0007_putaway import after_wait

    run = Run(db, scene, "mes")
    task = run.prepare(6)
    run.step("deliver", 6, destination=run.target.code, **task)
    run.step("handover", 6, **task)
    actor = run.invoke(VIEW)["feeds"][0]["events"][0]["actor"]
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    data = run.key | task | {"kind": "unused", "reference": uniq("RT"), "qty": "5"}
    result = production_notice.create(db, scope, actor, data)
    db.rollback()
    assert not db.get(InboundOrder, result["inbound_id"])
    production_notice.create(db, scope, actor, data)
    after_wait(engine, db, lambda: call(run.client, run.auth, "CAP-PROD-005",
        run.key | task | {"action": "consume", "event_no": uniq("race"), "qty": "2"}))
    assert db.scalar(select(func.count()).select_from(ProductionNotice).where(ProductionNotice.task_id == task["task_id"])) == 1
    assert stock(db, scene)[:2] == (4, 4)


def test_original_serial_only_on_return(db, scene):
    from test_p0007_receipt import start as stock_order

    scene["product"].serial_controlled = True
    db.commit()
    client, auth, _, inbound = stock_order(db, scene)
    serial = uniq("SN")
    ok(client, auth, "CAP-IN-008", {"receipt_id": inbound, "line_no": 1, "qty": "1",
        "serials": [serial], "command_ref": uniq("in")})
    put = claim(client, auth, scene, queue(db, inbound))
    confirm(client, auth, scene, put, 1, 1)
    ok(client, auth, "CAP-PA-005", {"task_id": put})
    run = Run(db, scene, "mes", stocked=False)
    batch = run.prepare(1)
    run.step("deliver", 1, **batch, destination=run.target.code, serial=serial)
    run.step("handover", 1, **batch, serial=serial)
    returned = start(run, scene, **batch, reference=uniq("RT"), kind="unused", qty="1")
    body = {"receipt_id": returned, "line_no": 1, "qty": "1", "serials": [uniq("WRONG")],
            "quality_status": "QUARANTINE",
            "command_ref": uniq("return")}
    before = stock(db, scene)
    assert call(client, auth, "CAP-IN-008", body).status_code == 409
    assert stock(db, scene) == before
    ok(client, auth, "CAP-IN-008", body | {"serials": [serial], "command_ref": uniq("correct")})
    assert stock(db, scene) == (1, 0, before[2] + 1)


def test_finished_notification_requires_inbound_authority(db, scene):
    from test_p0007_document_review import approver, configure, rule, submit_payload, decision

    run = Run(db, scene)
    first, role = approver(db, scene)
    configure(run.client, run.auth, rule(scene, [role]))
    body = finished(scene["product"])
    ref = uniq("envelope")
    payload = {"command_ref": ref, "payload": run.key | body}
    url = "/v1/capabilities/" + CREATE
    writer = operator(db, scene, permissions={"production.write", "stock.read", "task.read"})
    assert call(run.client, writer, CREATE, payload["payload"]).status_code == 404
    result = run.client.post(url, headers=run.auth, json=payload)
    assert result.status_code == 200, result.text
    replay = run.client.post(url, headers=run.auth, json=payload)
    assert replay.json()["replayed"] and result.json()["result"] == replay.json()["result"]
    doc = result.json()["result"]["inbound_id"]
    dispatch = {"inbound_order_id": doc}
    assert call(run.client, run.auth, "CAP-WEB-013", dispatch).status_code == 409
    review = ok(run.client, run.auth, "CAP-DOC-002", submit_payload(run.client, run.auth, doc))
    assert call(run.client, run.auth, "CAP-DOC-004", decision(review)).status_code == 404
    assert ok(run.client, first, "CAP-DOC-004", decision(review))["state"] == "approved"
    assert ok(run.client, run.auth, "CAP-WEB-013", dispatch)["state"] == "open"
    assert stock(db, scene)[:2] == (10, 10)
