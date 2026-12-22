"""§12 同仓连续运营。采购 → 制造 → 出货 → 逆向 → 损耗 → 期末复核。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.masterdata import Uom
from factoryflow.domain.models import Product, StockLedger
from factoryflow.services import inventory_service, return_service
from test_p00051_capability_http_matrix import approve_via_http, call, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p0007_alerts import case, SCAN, HANDLE, READ as ALERT
from test_p0007_counting_closure import _open, _record, _close, _review, _variance_of, _staff, COUNTER_PERMS
from test_p0007_document_review import inbound, ok
from test_p0007_integration import link, publish, send, handle, EXCHANGE
from test_p0007_incidents import WRITE, DECIDE, SCRAP, step as incident, detail
from test_p0007_metrics import metric
from test_p0007_production_execution import Run
from test_p0007_production_notice import finished, start
from test_p0007_production_reservation import stock
from test_p0007_production_settlement import change
from test_p0007_putaway import claim, confirm, queue
from test_p0007_receipt import accept
from test_p0007_remaining import demand, allocate, reserve
from test_p0007_reverse import READ, END, DO, QA, filters, receipt, request, shipped, step, vendor
from test_p0007_supply import scenario, facts


def putaway(db, c, user, world, rid):
    ok(c, user, "CAP-WEB-011", {"receipt_id": rid})
    for row in queue(db, rid):
        tid = claim(c, user, world, [row])
        confirm(c, user, world, tid, 1, row.qty)
        ok(c, user, "CAP-PA-005", {"task_id": tid})


def replenish(db, scene, link, case):
    c, user, service, route, msg, _ = link
    _, lead, _, handler, _, key, _ = case
    assert ok(c, lead, SCAN, dict(key, action="scan", version=1))["created"] == 1
    row, = ok(c, handler, ALERT, dict(key, action="inbox", mine=True))["rows"]
    action = dict(key, alert_id=row["id"], action="handle", version=1, note="跟进原材料到货")
    assert ok(c, handler, HANDLE, action)["state"] == "handled"
    verify = dict(action, action="verify", version=2, note="仓内余量复查")
    route.update(kind="supply")
    order = inbound(scene, "24", dispatch=True)
    due = datetime.now(timezone.utc) + timedelta(hours=1)
    msg.update(type="supply", data=dict(expected_at=due.isoformat(), inbound_ref=order["order_no"],
        lines=[dict(material=scene["product"].sku, unit="EA", inbound_line="01", expected_qty="24", line_ref="07")]))
    publish(c, user, route, msg)
    send(link, msg)
    assert send(link, msg)["duplicate"]
    assert handle(link, msg)["state"] == "failed"
    source = ok(c, user, "CAP-IN-006", order)["inbound_order_id"]
    assert handle(link, msg, 2)["state"] == "executed"
    assert call(c, lead, HANDLE, verify).status_code == 409
    notice, = ok(c, user, "CAP-IN-015", {"inbound_order_id": source})["rows"]
    args = dict(notice_id=notice["notice_id"], inbound_order_id=source)
    ok(c, user, "CAP-IN-014", dict(args, action="revise", version=1, reason="到货确认",
        expected_at=due.isoformat(), window_end=(due+timedelta(hours=2)).isoformat(),
        dock_id=scene["dock"].id, lines=[dict(line_no=1, qty="24")]))
    rid = ok(c, user, "CAP-IN-014", dict(args, action="arrive", version=2, receipt_no=uniq("ARR")))["receipt_id"]
    accept(c, user, rid, 4)
    assert call(c, lead, HANDLE, verify).status_code == 409
    accept(c, user, rid, 20)
    putaway(db, c, user, scene, rid)
    assert stock(db, scene)[:2] == (24, 0)
    assert ok(c, lead, HANDLE, verify)["state"] == "resolved"
    handle(link, msg, 3, "refresh")
    events = ok(c, service, EXCHANGE, dict(route, action="poll"))["events"]
    feedback = events[-1]["data"]["feedback"]
    assert D(feedback["lines"][0]["accepted_qty"]) == 24
    for event in events:
        ok(c, service, EXCHANGE, dict(route, action="ack", event=event["message_id"]))
    assert ok(c, service, EXCHANGE, dict(route, action="compare", event=events[-1]["message_id"],
              observed=feedback, check_version=1))["comparison"] == "matched"


def manufacture(db, scene, c, user):
    run = Run(db, scene, stocked=False)
    assert stock(db, scene)[:2] == (24, 10)
    feed = run.prepare(8)
    run.step("deliver", 8, destination=run.target.code, **feed)
    run.step("handover", 8, **feed)
    run.step("consume", 6, **feed)
    run.step("return", 2, destination=run.origin.code, note="回仓复核", **feed)
    assert stock(db, scene)[:2] == (18, 4)
    product = ok(c, user, "CAP-MD-013", dict(action="create", sku=uniq("FG"), name="完工品",
                                             uom="EA", owner_id=scene["ox"].id))
    fg = dict(scene, product=db.get(Product, product["product"]["id"]))
    rid = start(run, scene, **finished(fg["product"]))
    accept(c, user, rid, 5)
    putaway(db, c, user, fg, rid)
    assert stock(db, fg)[:2] == (5, 0)
    change(run, "stop")
    assert change(run, "close")["state"] == "closed"
    assert stock(db, scene)[:2] == (18, 0)
    return fg


def reverse(db, scene, fg, c, user):
    source = shipped(db, c, user, fg, 3)
    assert stock(db, fg)[:2] == (2, 0)
    qa = operator(db, fg, permissions={"return.quality", "return.read"})
    order = ok(c, user, "CAP-RET-001", request(fg, *source, qty="1"))
    key = dict(order_id=order["return_order_id"])
    ok(c, user, "CAP-RET-003", receipt(fg, key["order_id"], 1))
    intake = ok(c, qa, READ, key)["events"][-1]
    for cmd in ("pass", "release"):
        ok(c, qa, QA, step(c, qa, key, cmd, intake_id=intake["id"]))
    ok(c, user, END, step(c, user, key, "close"))
    assert stock(db, fg)[:2] == (3, 0)
    rows = ok(c, user, READ, filters(scene, "receipt"))["rows"]
    row = next(r for r in rows if r["location_id"] == scene["bin"].id and D(r["remaining"]) >= 10)
    body = vendor(scene, row, 2)
    approval, _ = approve_via_http(db, c, scene, user, "CAP-RET-002", body)
    doc = call(c, user, "CAP-RET-002", body, approval=approval)
    assert doc.status_code == 200, doc.text
    key = dict(document_id=doc.json()["result"]["document_id"])
    for cmd in ("reserve", "pick", "ship"):
        ok(c, user, DO, step(c, user, key, cmd, line_no=1, qty="2"))
        assert stock(db, scene)[:2] == ((16, 0) if cmd == "ship" else (18, 2))
    ok(c, user, DO, step(c, user, key, "close"))
    return row["identity_id"]


def test_plant_continuity(db, scene, link, case):
    c, user, service, route, msg, _ = link
    if not db.scalar(select(Uom.id).filter_by(code="EA")):
        ok(c, user, "CAP-MD-012", dict(entity="uom", action="create", code="EA", name="件"))
    replenish(db, scene, link, case)
    fg = manufacture(db, scene, c, user)
    identity = reverse(db, scene, fg, c, user)
    body = dict(action="report", reference=uniq("LOSS"), stage="storage", category="damage",
                location_id=scene["bin"].id, identity_id=identity, owner_id=scene["ox"].id,
                warehouse_id=scene["wh"].id, qty="1", note="破损", evidence="现场交接")
    row = ok(c, user, WRITE, body)
    row = ok(c, user, WRITE, incident(row, "investigate"))
    row = ok(c, operator(db, scene), DECIDE, incident(row, "scrap"))
    assert stock(db, scene)[:2] == (16, 0)
    payload = detail(c, user, row)["scrap"]
    grant, _ = approve_via_http(db, c, scene, user, SCRAP, payload)
    assert call(c, user, SCRAP, payload, approval=grant).status_code == 200
    posted = detail(c, user, row)
    disposed = ok(c, user, WRITE, incident(posted, "dispose"))
    assert ok(c, user, WRITE, incident(disposed, "close"))["state"] == "closed"
    assert stock(db, scene)[:2] == (15, 0)
    counter, code = _staff(db, scene, "checker", COUNTER_PERMS)
    plan = _open(c, user, scene, scope_kind="product", product_id=scene["product"].id)["plan_id"]
    ok(c, user, "CAP-CNT-014", dict(plan_id=plan, assignee=code))
    ok(c, counter, "CAP-CNT-015", dict(plan_id=plan))
    _record(c, counter, plan, scene["bin"].id, identity, 15)
    assert call(c, user, "CAP-CNT-011", dict(plan_id=plan, close=True, reason="发货前核实")).status_code == 422
    variance = _variance_of(db, plan, identity)
    assert variance.delta == 0
    reviewer = operator(db, scene, permissions={"count.review"})
    assert _review(c, reviewer, variance.id, reason="实存与报废后余额一致")["state"] == "closed"
    _close(c, user, plan)
    assert stock(db, scene)[:2] == (15, 0)
    demand_id = demand(c, user, fg, _stage(db, fg), [2])
    allocate(c, user, demand_id)
    reserve(c, user, demand_id)
    before = facts(db)
    view, = ok(c, user, "CAP-RPT-004", scenario(fg))["rows"]
    assert (D(view["physical"]), D(view["reserved"]), D(view["available"]), D(view["gap"])) == (3, 2, 1, 7)
    assert facts(db) == before
    summary = ok(c, user, "CAP-RPT-009", metric(scene, "loss"))["rows"]
    assert len(summary) == 1 and D(summary[0]["actual"]) == 1
    route.update(kind="snapshot")
    lines = [dict(material=world["product"].sku, unit="EA", lot=None, quality="AVAILABLE", bucket="warehouse",
                  line_ref=ref, on_hand=qty) for world, ref, qty in [(scene, "01", "15"), (fg, "02", "3")]]
    msg.update(type="snapshot", action="compare", data=dict(
        as_of=db.scalar(select(func.clock_timestamp())).isoformat(), lines=lines))
    publish(c, user, route, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "executed"
    event, = ok(c, service, EXCHANGE, dict(route, action="poll"))["events"]
    assert [D(r["actual_qty"]) for r in event["data"]["feedback"]["lines"]] == [15, 3]
    assert facts(db) == before
    for world, actual in [(scene, 15), (fg, 3)]:
        assert db.scalar(select(func.sum(StockLedger.qty_change)).filter_by(product_id=world["product"].id)) == actual
    assert not return_service.reverse_invariant_violations(db)
    assert not inventory_service.invariant_violations(db, warehouse_id=scene["wh"].id)
