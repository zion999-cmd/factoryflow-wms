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


def test_pending_loss_uses_both_warehouses_in_all_views(db, two_warehouses):
    from sqlalchemy import select
    from factoryflow.approvals import ApprovalRequest

    w = two_warehouses
    client = http(db)
    src, dst = w["source"], w["target"]
    def actor(warehouses):
        return operator_in(db, warehouses=warehouses, owners=[w["owner"].id], permissions=PERMISSIONS)

    requester, both, one = actor([src, dst]), actor([src, dst]), actor([src])
    item = stock_in_warehouse(db, w, {}, 10)
    _, task = start_cross_warehouse(db, client, requester, w, item, 10)
    from factoryflow.domain.task import WarehouseTask

    query = {"search": db.get(WarehouseTask, task).task_no}
    assert ok(client, requester, "CAP-WEB-004", query)["rows"][0]["loss_actions"] == ["mark_lost"]
    assert ok(client, one, "CAP-WEB-004", query)["total"] == 0
    payload = dict(action="mark_lost", task_id=task, reason="在途差异核查")
    request = dict(capability_id="CAP-TASK-005", payload=payload)
    response = client.post("/v1/approvals", headers=requester, json=request)
    assert response.status_code == 200
    key = response.json()["approval_id"]
    path = f"/v1/approvals/{key}"
    def listing(user):
        response = client.get("/v1/approvals", headers=user, params={
            "capability_id": "CAP-TASK-005", "view": "pending", "limit": 1})
        assert response.status_code == 200
        return response.json()
    assert listing(both)["total"] == 1
    assert listing(one)["total"] == 0
    assert client.get(path, headers=one).status_code == 404
    assert client.get(path, headers=both).status_code == 200
    row = db.scalar(select(ApprovalRequest).filter_by(approval_id=key))
    assert row.warehouse_ids == sorted([src.id, dst.id]) and row.warehouse_id is None
    from factoryflow.services import overview_service
    from factoryflow.security.authorization import DataScope

    def pending(warehouses, selection=None):
        scope = DataScope(warehouse_ids=frozenset(site.id for site in warehouses),
                          owner_ids=frozenset({w["owner"].id}))
        result = overview_service.overview(db, scope=scope, principal=row.requested_by,
                                           permissions={"stock.read"}, warehouse_id=selection)
        return result["approvals"]["pending"]
    assert pending([src, dst]) == 1
    assert pending([src]) == pending([src, dst], src.id) == 0
    # 旧单证明只有发起仓。仅在当前连接的回滚边界内核实，不持写锁发起 HTTP。
    with db.begin_nested() as old:
        row.warehouse_ids = [src.id]
        row.warehouse_id = src.id
        db.flush()
        assert pending([src]) == 0 and pending([src, dst]) == 1
        old.rollback()
    for approve in (False, True):
        assert client.post(path + "/decide", headers=one, json={"approve": approve}).status_code == 404
    db.refresh(row)
    assert row.status == "requested"
    assert client.post(path + "/decide", headers=both, json={"approve": True}).status_code == 200
    import pytest
    from datetime import datetime, timezone
    from factoryflow.api.capability_api import _present_approval
    from factoryflow.approvals import DatabaseApprovalVerifier
    from factoryflow.capabilities.approval import ApprovalError
    db.refresh(row)
    assert _present_approval(db, row, datetime.now(timezone.utc))["executable"]
    with db.begin_nested() as old:
        row.warehouse_ids = [src.id]
        row.warehouse_id = src.id
        db.flush()
        assert not _present_approval(db, row, datetime.now(timezone.utc))["executable"]
        with pytest.raises(ApprovalError, match="全部仓库"):
            DatabaseApprovalVerifier(db).verify(key, row.approved_for)
        assert row.status == "approved"
        old.rollback()
    assert call(client, requester, "CAP-TASK-005", payload, approval=key).status_code == 200
    db.refresh(row)
    assert row.status == "consumed"


def test_partial_arrival_invalidates_pending_loss_until_reapproval(db, two_warehouses):
    from test_p00055_cross_warehouse import line_no_of, on_hand

    w, client = two_warehouses, http(db)
    auth = operator_in(db, warehouses=[w["source"], w["target"]],
                       owners=[w["owner"].id], permissions=PERMISSIONS)
    item = stock_in_warehouse(db, w, {}, 10)
    order, task = start_cross_warehouse(db, client, auth, w, item, 10)
    payload = dict(action="mark_lost", task_id=task, reason="复核在途")
    key, _ = approve_cross(db, client, w, auth, "CAP-TASK-005", payload)
    url = f"/v1/approvals/{key}"
    prior = client.get(url, headers=auth).json()
    assert prior["executable"] and set(prior["task_review"]["warehouses"]) == {w["source"].code, w["target"].code}
    ok(client, auth, "CAP-IE-005", dict(order_id=order, task_id=task, line_no=line_no_of(db, task),
                                        warehouse_id=w["target"].id, action="receive", qty="4"))
    ok(client, auth, "CAP-MV-001", {"task_id": task})
    current = client.get(url, headers=auth).json()
    assert current["status"] == "approved" and not current["executable"]
    assert not current["task_review"]["covered"]
    result = call(client, auth, "CAP-TASK-005", payload, approval=key)
    assert result.status_code == 400, result.text
    assert result.json()["error"] == "approval_invalid"
    assert client.get(url, headers=auth).json()["consumed_at"] is None
    assert on_hand(db, item, w["loc"][w["source"].id]["bucket"].id) == 6
    assert on_hand(db, item, w["loc"][w["target"].id]["bin"].id) == 4
    fresh, _ = approve_cross(db, client, w, auth, "CAP-TASK-005", payload)
    assert call(client, auth, "CAP-TASK-005", payload, approval=fresh).status_code == 200
