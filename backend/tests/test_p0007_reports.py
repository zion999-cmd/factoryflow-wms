"""多来源运营报表，授权过滤先于排序、计数、分页。"""
from test_p00051_capability_http_matrix import _dispatch, call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p00055_cross_warehouse import (
    two_warehouses, operator_in, start_cross_warehouse, approve_cross, stock_in_warehouse,
)
from test_p00063_query import _inbound_order
from test_p0007_document_review import ok
from test_p0007_remaining import demand
from test_p00051_capability_http_matrix import PERMISSIONS

READ = "CAP-WEB-009"


def test_document_pages_are_one_ordered_range(db, scene):
    client, auth = http(db), operator(db, scene)
    order = _inbound_order(db, scene)
    _dispatch(db, order)
    receipt = ok(client, auth, "CAP-IN-007", {
        "inbound_order_id": order, "receipt_no": uniq("RCV"), "dock_location_id": scene["dock"].id})
    outbound = demand(client, auth, scene, _stage(db, scene), [1])
    body = {"kind": "documents", "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id}
    full = ok(client, auth, READ, body)
    assert full["total"] == 3
    assert {(r["kind"], r["document_id"]) for r in full["rows"]} == {
        ("inbound_order", order), ("receipt", receipt["receipt_id"]), ("outbound_order", outbound)}
    for offset in range(4):
        page = ok(client, auth, READ, body | {"offset": offset, "limit": 1})
        assert page["total"] == 3 and page["rows"] == full["rows"][offset:offset + 1]
    name = full["orders"]["rows"][0]["order_no"]
    linked = ok(client, auth, READ, body | {"search": name})
    assert linked["total"] == 2 and {r["kind"] for r in linked["rows"]} == {"inbound_order", "receipt"}
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, READ, {"kind": "documents", "search": name})["total"] == 0
    limited = operator(db, scene, permissions={"stock.read", "inbound.read"})
    for kind in ("documents", "tasks"):
        response = call(client, limited, READ, body | {"kind": kind})
        assert response.status_code == 403, response.text


def test_approval_report_participant_and_whole_scope(db, two_warehouses):
    w = two_warehouses
    client = http(db)
    src, dst = w["source"], w["target"]
    def user(permissions, warehouses=(src, dst)):
        return operator_in(db, warehouses=warehouses, owners=[w["owner"].id], permissions=permissions)

    auth = user(PERMISSIONS)
    item = stock_in_warehouse(db, w, {}, 10)
    _, task = start_cross_warehouse(db, client, auth, w, item, 10)
    grant, _ = approve_cross(db, client, w, auth, "CAP-TASK-005",
                             dict(action="mark_lost", task_id=task, reason="未按约到达"))
    body = {"kind": "approvals", "limit": 1}
    assert ok(client, auth, READ, body)["rows"][0]["approval_id"] == grant
    assert ok(client, user({"stock.read"}), READ, body)["total"] == 0
    decider = {"stock.read", "approval.read", "approval.decide"}
    assert ok(client, user(decider), READ, body)["total"] == 1
    assert ok(client, user(decider, [src]), READ, body)["total"] == 0
    assert ok(client, auth, READ, body | {"warehouse_id": src.id})["total"] == 0
    assert ok(client, auth, READ, body | {"owner_id": w["owner"].id})["total"] == 1
