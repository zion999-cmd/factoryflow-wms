"""透过网关比对所有固定主题的真实数据、授权、分页与工作簿。"""
from base64 import b64decode
from decimal import Decimal as D
from io import BytesIO

from openpyxl import load_workbook

from factoryflow.services.metric_facts import BOOKS
from test_p00051_capability_http_matrix import call, http, operator, scene
from test_p00051_http_outbound import _stocked
from test_p0007_counting_closure import (
    world, _staff, _open, _record, MANAGER_PERMS, COUNTER_PERMS)
from test_p0007_document_review import ok
from test_p0007_reverse import shipped, request, receipt

START = "2000-01-01T00:00:00Z"


def metric(world, topic, **props):
    return dict(topic=topic, warehouse_id=world["wh"].id, owner_id=world["ox"].id, since=START,
                group="all", interval="month") | props


def test_every_metric_is_scoped_and_empty_has_no_percentage(db, scene):
    client, auth = http(db), operator(db, scene)
    for name, book in BOOKS.items():
        cid = "CAP-RPT-" + book.code
        body = metric(scene, name)
        empty = ok(client, auth, cid, body)
        assert empty["total"] == 0 and empty["rows"] == []
        assert empty["info"]["title"] == book.label
        assert call(client, auth, cid, body | {"owner_id": scene["oy"].id}).status_code == 404
    assert call(client, auth, "CAP-RPT-005", metric(scene, "loss")).status_code == 400


def test_real_return_and_outbound_tie_to_shipment(db, scene):
    c, user = http(db), operator(db, scene)
    _stocked(db, c, user, scene)
    source = shipped(db, c, user, scene)
    order = ok(c, user, "CAP-RET-001", request(scene, *source))["return_order_id"]
    ok(c, user, "CAP-RET-003", receipt(scene, order, 2))
    body = metric(scene, "customer", group="sku")
    first = ok(c, user, "CAP-RPT-011", body)
    row, = first["rows"]
    assert row["sku"] == scene["product"].sku and D(row["percent"]) == 40
    assert D(row["planned"]) == 5 and D(row["actual"]) == 2 and row["hours"] is None
    fixed = body | {"until": first["until"], "snapshot": first["snapshot"]}
    detail = fixed | {"drill": {k: row[k] for k in first["dimensions"]}}
    entry, = ok(c, user, "CAP-RPT-011", detail)["rows"]
    assert D(entry["actual"]) == 2
    shipped_row, = ok(c, user, "CAP-RPT-006", metric(scene, "outbound"))["rows"]
    assert D(shipped_row["actual"]) == 5
    ok(c, user, "CAP-RET-003", receipt(scene, order, 1))
    assert call(c, user, "CAP-RPT-011", detail).status_code == 409
    assert call(c, user, "CAP-RPT-011", fixed | {"xlsx": True}).status_code == 409
    assert call(c, operator(db, scene, permissions={"stock.read"}), "CAP-RPT-011", body).status_code == 404


def test_actual_receipts_task_cycle_export_and_scope(db, scene):
    c, user = http(db), operator(db, scene)
    for qty in (10, 4):
        _stocked(db, c, user, scene, qty)
    for topic in ("inbound", "receipt"):
        body = metric(scene, topic)
        row, = ok(c, user, "CAP-RPT-005", body)["rows"]
        assert D(row["planned"]) == D(row["actual"]) == 14 and row["records"] == "2"
        assert D(row["percent"]) == 100
    view = metric(scene, "tasks", group="person")
    group, = ok(c, user, "CAP-RPT-007", view)["rows"]
    assert group["records"] == group["samples"] == "2" and D(group["actual"]) == 2
    assert group["person"] == "clerk" and D(group["hours"]) >= 0
    body = metric(scene, "receipt", group="detail", limit=1, sort="actual")
    result = ok(c, user, "CAP-RPT-005", body)
    assert result["total"] == 2 and D(result["rows"][0]["actual"]) == 10
    frozen = body | {"until": result["until"], "snapshot": result["snapshot"]}
    assert D(ok(c, user, "CAP-RPT-005", frozen | {"offset": 1})["rows"][0]["actual"]) == 4
    exported = ok(c, user, "CAP-RPT-005", frozen | {"xlsx": True})
    sheet = load_workbook(BytesIO(b64decode(exported["workbook"]))).active
    title, one, two = list(sheet.values)
    assert [one[title.index("接收")], two[title.index("接收")]] == [10, 4]
    assert ok(c, user, "CAP-RPT-005", body | {"search": "%"})["total"] == 0


def test_recount_replaces_prior_observation(db, world):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    loc = world["locs"]["bin_a"].id
    plan = _open(c, manager, world, scope_kind="locations", locations=[loc])["plan_id"]
    _record(c, counter, plan, loc, world["ids"]["l1"], 12)
    body = metric(world, "accuracy")
    assert call(c, counter, "CAP-RPT-008", body).status_code == 404
    assert D(ok(c, manager, "CAP-RPT-008", body)["rows"][0]["percent"]) == 0
    _record(c, counter, plan, loc, world["ids"]["l1"], 10, recount=True)
    final, = ok(c, manager, "CAP-RPT-008", body)["rows"]
    assert D(final["percent"]) == 100 and final["records"] == "1"


def test_incident_is_not_a_loss_without_posting(db, scene):
    from test_p0007_incidents import setup
    c, auth, incident = setup(db, scene)
    ok(c, auth, "CAP-INC-002", incident)
    entry, = ok(c, auth, "CAP-RPT-009", metric(scene, "loss", group="stage"))["rows"]
    assert D(entry["actual"]) == 0 and D(entry["planned"]) == 4 and entry["stage"] == "storage"


def test_supervisor_sees_only_authorised_review_versions(db, scene):
    from test_p0007_document_review import approver, rule, configure, inbound, decision, submit_payload
    client, author = http(db), operator(db, scene)
    sign, role = approver(db, scene)
    outsider, _ = approver(db, scene)
    configure(client, author, rule(scene, [role]))
    key = ok(client, author, "CAP-IN-006", inbound(scene))["inbound_order_id"]
    review = ok(client, author, "CAP-DOC-002", submit_payload(client, author, key))
    body = metric(scene, "review", interval="range")
    assert ok(client, outsider, "CAP-RPT-014", body)["total"] == 0
    waiting, = ok(client, sign, "CAP-RPT-014", body)["rows"]
    assert waiting["hours"] is None and D(waiting["actual"]) == 0
    ok(client, sign, "CAP-DOC-004", decision(review))
    decided, = ok(client, sign, "CAP-RPT-014", body)["rows"]
    assert D(decided["percent"]) == 100 and decided["samples"] == "1"
    assert ok(client, outsider, "CAP-RPT-014", body)["total"] == 0


def test_production_reporting_does_not_merge_need_with_output(db, scene):
    from factoryflow.domain.models import Product
    from test_p00051_capability_http_matrix import uniq
    from test_p0007_production_execution import Run
    from test_p0007_production_notice import start, finished, accept

    run = Run(db, scene, mode="mes")
    task = run.prepare(6)
    run.step("deliver", 6, destination=run.target.code, **task)
    run.step("handover", 6, **task)
    run.step("consume", 2, **task)
    fg = Product(sku=uniq("FG"), name="成品", owner_id=scene["ox"].id, uom="EA")
    db.add(fg)
    db.commit()
    key = start(run, scene, **finished(fg))
    accept(run.client, run.auth, key, 2)
    job, = ok(run.client, run.auth, "CAP-RPT-012", metric(scene, "production"))["rows"]
    assert D(job["planned"]) == 10 and D(job["actual"]) == 6
    result, = ok(run.client, run.auth, "CAP-RPT-013", metric(scene, "returns", group="sku"))["rows"]
    assert result["sku"] == fg.sku and D(result["planned"]) == 5 and D(result["actual"]) == 2


def test_picked_vendor_return_is_not_shipped(db, scene):
    from test_p00051_capability_http_matrix import approve_via_http
    from test_p0007_reverse import READ, DO, filters, vendor, step
    client, user = http(db), operator(db, scene)
    _stocked(db, client, user, scene, 10)
    source, = ok(client, user, READ, filters(scene, "receipt"))["rows"]
    payload = vendor(scene, source, 5)
    approval, _ = approve_via_http(db, client, scene, user, "CAP-RET-002", payload)
    response = call(client, user, "CAP-RET-002", payload, approval=approval)
    key = {"document_id": response.json()["result"]["document_id"]}
    for action in ("reserve", "pick", "ship"):
        count = 3 if action == "ship" else 5
        ok(client, user, DO, step(client, user, key, action, line_no=1, qty=str(count)))
        row, = ok(client, user, "CAP-RPT-011", metric(scene, "supplier"))["rows"]
        assert D(row["planned"]) == 5 and D(row["actual"]) == (3 if action == "ship" else 0)


def test_workbook_keeps_long_decimal_and_untrusted_labels_literal():
    from factoryflow.services.metric_report import _excel
    original = D("1234567890123456.4321")
    data = _excel({"ref": "单号", "qty": "数量"}, [{"ref": "=A2", "qty": original}], "入库")
    sheet = load_workbook(BytesIO(b64decode(data))).active
    assert sheet["A2"].data_type == "s" and sheet["A2"].value == "=A2"
    assert sheet["B2"].value == str(original)
