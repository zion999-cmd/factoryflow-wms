"""任务交接中的完整范围、撤权和真实执行人。"""
from sqlalchemy import select

from factoryflow.domain.task import WarehouseTask
from factoryflow.identity import AppPrincipal, set_scopes
from test_p00055_cross_warehouse import (
    two_warehouses, client_and_headers, operator_in, stock_in_warehouse, call,
    start_cross_warehouse, line_no_of,
)


def test_cross_warehouse_search_revocation_and_handover(db, two_warehouses):
    w = two_warehouses
    client, admin, scene = client_and_headers(db, w)
    item = stock_in_warehouse(db, w, scene, 8)
    _, task = start_cross_warehouse(db, client, admin, w, item, 8)
    both = [w["source"], w["target"]]
    owner = w["owner"].id

    def staff(warehouses, permissions=("task.read", "task.execute", "task.post"), oid=owner):
        auth = operator_in(db, warehouses=warehouses, owners=[oid], permissions=permissions)
        person = db.scalar(select(AppPrincipal).order_by(AppPrincipal.id.desc()).limit(1))
        return auth, person.id, person.code
    reader, _, _ = staff(both, ("task.read",))
    _, _, _ = staff(both, oid=w["other"].id)
    _, _, one_side = staff(both[:1])
    worker, account, name = staff(both)
    _, revoked, revoked_code = staff(both)
    listing = dict(task_id=task)
    def search(**filters):
        response = call(client, admin, "CAP-OPS-003", listing | filters)
        assert response.status_code == 200, response.text
        return response.json()["result"]

    assert call(client, reader, "CAP-OPS-003", listing).status_code == 403
    assert search(search=one_side)["total"] == 0
    assert search(limit=1, offset=2)["total"] == 3
    assert len(search(limit=1, offset=2)["rows"]) == 1
    assert search(account_id=account)["rows"][0]["code"] == name
    assert search(account_id=revoked)["total"] == 1
    set_scopes(db, code=revoked_code, warehouse_ids={both[0].id}, owner_ids={owner})
    db.commit()
    assert search(account_id=revoked)["total"] == 0

    def handover(person_id, code, previous=None):
        return call(client, admin, "CAP-TASK-004", dict(task_id=task, action="takeover",
            account_id=person_id, to_actor=code, expected_assignee=previous, reason="换班交接"))
    assert handover(revoked, revoked_code).status_code == 404
    assert handover(revoked, name).status_code == 404
    assert handover(account, name).status_code == 200
    assert handover(account, name).status_code == 409
    db.expire_all()
    assert db.get(WarehouseTask, task).assigned_to == name
    received = dict(action="receive", task_id=task, warehouse_id=both[1].id, line_no=line_no_of(db, task))
    assert call(client, worker, "CAP-IE-005", received).status_code == 200
    assert call(client, worker, "CAP-MV-001", listing).status_code == 200
    db.expire_all()
    assert db.get(WarehouseTask, task).state == "posted"
