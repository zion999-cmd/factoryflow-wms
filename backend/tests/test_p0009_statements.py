"""Reconcile real posted documents against an independent file, down to the returned quantities."""

import pytest
from datetime import datetime, timezone
import base64
from decimal import Decimal as D
from sqlalchemy import text
from test_p00051_capability_http_matrix import (
    http,
    operator,
    scene,
    uniq,
    approve_via_http,
    call,
)
from test_p0007_document_review import inbound, ok
from test_p0007_receipt import arrive, accept
from test_p0007_reverse import (
    shipped,
    receipt,
    request,
    filters,
    vendor,
    step,
    DO,
    READ as RETURNS,
    _stocked,
)
from test_p0009_partners import make
from test_p0008_receipt_access import accepted, refused, post, account, retain
from factoryflow.services.masterdata_service import create_uom_conversion
from factoryflow.services.statements.service import READ, WRITE, REVIEW, ACCESS

HEAD = "单号,业务时间,业务类型,订单号,行号,物料,单位,数量,金额\n"


def line(key, kind, qty, unit="EA", at="2020-01-01T08:00:00+08:00", doc="PO"):
    return f"{key},{at},{kind},{doc},01,IRON,{unit},{qty},19.50\n"


def setup(db, s, side="supplier", multi=False):
    _, _, party = make(db, s)
    c, h = http(db), operator(db, s)
    if side == "supplier":
        order = dict(inbound(s, dispatch=True), partner=party)
        if multi:
            order["lines"].append(dict(product_id=s["product"].id, expected_qty="5"))
        key = ok(c, h, "CAP-IN-006", order)["inbound_order_id"]
        rid = arrive(c, h, s, key)
        accept(c, h, rid, 4)
        accept(c, h, rid, 3)
        if multi:
            accept(c, h, rid, 2, line=2)
        doc = order["order_no"]
    else:
        _stocked(db, c, h, s, 10)
        sid, lid = shipped(db, c, h, s, partner=party, ordered=8)
        doc = db.scalar(
            text(
                "SELECT order_no FROM outbound_order o JOIN shipment s ON s.outbound_order_id=o.id WHERE s.id=:id"
            ),
            dict(id=sid),
        )
        oid = ok(c, h, "CAP-RET-001", request(s, sid, lid))["return_order_id"]
        for value in (1, 2):
            ok(c, h, "CAP-RET-003", receipt(s, oid, value))
    scope = dict(
        owner_id=s["ox"].id, warehouse_id=s["wh"].id, side=side, partner_id=party["id"]
    )
    rights = ACCESS | {
        "inbound.read",
        "outbound.read",
        "report.import",
        "report.publish",
        "report.verify",
    }
    _, role, staff = account(db, s, rights)
    policy = dict(
        same_lines=False,
        same_items=False,
        columns=dict(event_id="单号", amount="金额"),
        events=dict(delivery="到货"),
        items=[dict(external="IRON", sku=s["product"].sku)],
        lines=[dict(external="PO", position="01", doc=doc, line="1")],
    )
    spec = dict(scope, title="钢厂", version=0, policy=policy)
    preview = ok(c, staff, READ, dict(spec, action="preview_rule"))["data"]
    payload = dict(spec, action="publish", digest=preview["digest"])
    rule = accepted(c, staff, WRITE, payload, uniq("rule"))["data"]
    return c, staff, scope, rule["rule_id"], role, h


def upload(c, staff, scope, rule, rows):
    at = datetime.now(timezone.utc).isoformat()
    body = dict(
        scope,
        rule_id=rule,
        filename="客户.csv",
        csv=HEAD + rows,
        internal_until=at,
        external_until=at,
    )
    preview = ok(c, staff, READ, dict(body, action="preview"))["data"]
    cmd = dict(body, action="import", digest=preview["digest"])
    assert (
        post(c, staff, WRITE, dict(cmd, filename="替换.csv"), uniq("stale")).status_code
        == 409
    )
    result = accepted(c, staff, WRITE, cmd, uniq("load"))["data"]
    assert post(c, staff, WRITE, cmd, uniq("dup")).status_code == 409
    assert preview["counts"] == result["counts"]
    return result


def stock(db, scope):
    return db.execute(
        text(
            "select id,command_id,qty_change from stock_ledger where warehouse_id=:warehouse_id order by id"
        ),
        scope,
    ).all()


def test_purchase(db, scene):
    c, staff, s, rule, role, h = setup(db, scene)
    box = uniq("C")
    create_uom_conversion(db, from_uom=box, to_uom="EA", factor="2")
    db.commit()
    before = stock(db, s)
    batch = upload(
        c,
        staff,
        s,
        rule,
        line("2", "到货", 3) + line("1", "order", 5, box) + line("3", "delivery", 4),
    )
    assert batch["counts"] == {"matched": 1}
    target = dict(s, batch_id=batch["batch_id"])
    ref = uniq("export")
    data = dict(target, action="export")
    csv = base64.b64decode(accepted(c, staff, READ, data, ref)["data"]["file"]).decode(
        "utf-8-sig"
    )
    assert "相符" in csv and scene["product"].sku in csv

    def details(view):
        return ok(c, staff, READ, dict(target, action="detail", view=view))["data"][
            "rows"
        ]

    assert details("source")[1]["amount"] == "19.50"
    assert D(details("normalized")[1]["converted"]) == 10
    assert sorted(D(e["qty"]) for e in details("internal")) == [3, 4, 10]
    (row,) = details("rows")
    assert D(row["internal"]["open"]) == 3 and D(row["external"]["net"]) == 7
    opinion = dict(
        target,
        action="review",
        decision="confirmed",
        digest=batch["digest"],
        opinion="已核实两张签收单",
    )
    assert post(c, staff, REVIEW, opinion, uniq("self")).status_code == 403
    _, _, reviewer = account(db, scene, ACCESS | {"report.verify", "inbound.read"})
    assert (
        accepted(c, reviewer, REVIEW, opinion, uniq("ok"))["data"]["review"]["decision"]
        == "confirmed"
    )
    assert post(c, reviewer, REVIEW, opinion, uniq("again")).status_code == 409
    assert (
        post(
            c, operator(db, scene, owner=scene["oy"].id), READ, data, uniq("deny")
        ).status_code
        == 404
    )
    retain(db, role, ACCESS | {"outbound.read"})
    refused(c, staff, READ, data, ref)
    assert before == stock(db, s)


def test_customer_return(db, scene):
    c, h, s, rule, _, _ = setup(db, scene, "customer")
    batch = upload(
        c,
        h,
        s,
        rule,
        line("2", "return", 3) + line("1", "order", 8) + line("3", "delivery", 5),
    )
    assert batch["counts"] == {"matched": 1}
    (row,) = ok(
        c, h, READ, dict(s, batch_id=batch["batch_id"], action="detail", view="rows")
    )["data"]["rows"]
    assert D(row["internal"]["open"]) == 3
    assert D(row["internal"]["net"]) == 2 and D(row["internal"]["return"]) == 3


def test_uncertain_rows_and_independent_dispute(db, scene):
    c, h, s, rule, _, _ = setup(db, scene)
    rows = (
        line("a", "order", 10)
        + 2 * line("b", "delivery", 2)
        + line("c", "delivery", 1, "XX")
        + line("e", "order", 4, doc="OTHER")
        + line("later", "delivery", 4, at="2100-09-15T01:02:00Z")
    )
    batch = upload(c, h, s, rule, rows)
    assert batch["counts"] == dict(uncertain=2, duplicate=2, external_only=1)
    assert batch["excluded"] == 1
    target = dict(s, batch_id=batch["batch_id"])
    (problem,) = ok(
        c, h, READ, dict(target, action="detail", view="rows", status="external_only")
    )["data"]["rows"]
    assert problem["event_id"] == "e"
    _, _, reviewer = account(db, scene, ACCESS | {"report.verify", "inbound.read"})
    body = dict(
        target,
        digest=batch["digest"],
        action="review",
        decision="confirmed",
        opinion="复查签收",
    )
    assert post(c, reviewer, REVIEW, body, uniq("deny")).status_code == 422
    assert (
        accepted(c, reviewer, REVIEW, dict(body, decision="disputed"), uniq("dispute"))[
            "data"
        ]["review"]["decision"]
        == "disputed"
    )
    single = upload(c, h, s, rule, line("a", "order", 10) + line("b", "delivery", 8))
    (row,) = ok(
        c, h, READ, dict(s, batch_id=single["batch_id"], action="detail", view="rows")
    )["data"]["rows"]
    assert row["status"] == "different" and D(row["delta"]["delivery"]) == 1


@pytest.mark.parametrize("multi", [True, False])
def test_supplier_shipment(db, scene, multi):
    c, h, s, rule, _, ops = setup(db, scene, multi=multi)
    (row,) = ok(c, ops, RETURNS, filters(scene, "receipt"))["rows"]
    order = vendor(scene, row, 2)
    approval, _ = approve_via_http(db, c, scene, ops, "CAP-RET-002", order)
    answer = call(c, ops, "CAP-RET-002", order, approval=approval)
    assert answer.status_code == 200, answer.text
    key = dict(document_id=answer.json()["result"]["document_id"])
    for act in ("reserve", "pick", "ship"):
        ok(c, ops, DO, step(c, ops, key, act, line_no=1, qty="2"))
    b = upload(
        c,
        h,
        s,
        rule,
        line("1", "order", 10) + line("2", "delivery", 7) + line("3", "return", 2),
    )
    if not multi:
        assert b["counts"] == {"matched": 1}
    else:
        assert b["counts"] == {"uncertain": 3}
        evidence = ok(
            c,
            h,
            READ,
            dict(s, action="detail", batch_id=b["batch_id"], view="internal"),
        )["data"]
        (vague,) = [r for r in evidence["rows"] if r["event"] == "unproven"]
        assert vague["line"] is None and vague["qty"] is None and vague["sku"] is None


def test_stale_rule_rebuilt_after_actual_lock_wait(db, scene, engine, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic
    from factoryflow.services.statements import service

    c, h, s, rule, _, _ = setup(db, scene)
    other = http(db)
    at = datetime.now(timezone.utc).isoformat()
    frozen = dict(
        s,
        internal_until=at,
        external_until=at,
        filename="待入账.csv",
        rule_id=rule,
        csv=HEAD + line("1", "order", 10) + line("2", "delivery", 7),
    )
    digest = ok(c, h, READ, dict(frozen, action="preview"))["data"]["digest"]
    pending = dict(frozen, action="import", digest=digest)
    (original,) = ok(c, h, READ, dict(s, action="rules"))["data"]["rows"]
    config = dict(s, version=1, policy=original["policy"], title=original["title"])
    preview = ok(c, h, READ, dict(config, action="preview_rule"))["data"]
    publish = dict(config, action="publish", digest=preview["digest"])
    saved = service.proof
    held, release = Event(), Event()
    pids = []

    def capture(session, action, *args, **kw):
        saved(session, action, *args, **kw)
        if action == "published":
            pids.append(session.scalar(text("select pg_backend_pid()")))
            held.set()
            assert release.wait(20)

    monkeypatch.setattr(service, "proof", capture)
    with ThreadPoolExecutor(2) as pool:
        start = pool.submit(post, c, h, WRITE, publish, uniq("edit"))
        try:
            assert held.wait(10)
            follow = pool.submit(post, other, h, WRITE, pending, uniq("import"))
            with engine.connect() as watcher:
                deadline = monotonic() + 12
                while not watcher.scalar(
                    text("""select exists(select 1 from pg_stat_activity
                    where datname=current_database() and wait_event_type='Lock'
                    and :holder = any(pg_blocking_pids(pid)))"""),
                    dict(holder=pids[0]),
                ):
                    watcher.rollback()
                    assert monotonic() < deadline and not follow.done()
        finally:
            release.set()
        assert start.result().status_code == 200
        assert follow.result().status_code == 409
    assert post(c, h, WRITE, publish, uniq("stale")).status_code == 409
    assert not ok(c, h, READ, dict(s, action="batches"))["data"]["rows"]
