"""使用真实岗位、范围和实物。写入仅证明请求，不能证明打印机已完成。"""
from sqlalchemy import select

from factoryflow.audit.models import AuditEvent
from factoryflow.identity import set_scopes
from test_p00055_cross_warehouse import two_warehouses, operator_in, http, call, uniq
from test_p0007_counting_closure import world, _open, _staff, MANAGER_PERMS

READ = "CAP-OPS-001"
PRINT = "CAP-OPS-002"
PERMS = {"task.read", "task.print", "masterdata.read", "stock.read"}


def read(c, auth, data):
    response = call(c, auth, READ, data)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_print_evidence_repeat_and_revoke(db, world):
    c = http(db)
    user, code = _staff(db, world, "printer", PERMS)
    wh = world["wh"].id
    loc = world["locs"]["bin_a"]
    key = dict(warehouse_id=wh, kind="location", object_id=loc.id)
    row, = read(c, user, key)["rows"]
    assert row["code"] == loc.code and row["previous"] == 0
    result = read(c, user, dict(warehouse_id=wh, kind="location", search=row["scan"]))
    assert result["total"] == 1 and result["rows"][0]["id"] == loc.id
    body = dict(command_ref=uniq("print"), payload=dict(key, digest=row["digest"], reason="核对货位"))
    def submit(body):
        return c.post("/v1/capabilities/" + PRINT, headers=user, json=body)
    assert submit(body).json()["result"]["ordinal"] == 1
    assert submit(body).json()["replayed"]
    assert submit(dict(body, command_ref=uniq("new"))).status_code == 409
    updated, = read(c, user, key)["rows"]
    assert updated["scan"] == row["scan"] and updated["previous"] == 1
    again = dict(key, digest=updated["digest"], reason=" ")
    assert call(c, user, PRINT, again).status_code == 422
    assert call(c, user, PRINT, dict(again, reason="标签破损")).json()["result"]["ordinal"] == 2
    events = list(db.scalars(select(AuditEvent).where(AuditEvent.actor_id == code,
        AuditEvent.action == "operations.print_requested").order_by(AuditEvent.id)))
    assert [e.sanitized_metadata["reason"] for e in events] == ["核对货位", "标签破损"]
    set_scopes(db, code=code, warehouse_ids=set(), owner_ids={world["ox"].id})
    db.commit()
    assert submit(body).status_code == 404
    assert call(c, user, READ, key).status_code == 404


def test_whole_plan_blind_and_domain_permissions(db, world):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", set(MANAGER_PERMS) | PERMS)
    pid = _open(c, manager, world, scope_kind="locations",
                locations=[world["locs"]["bin_a"].id])["plan_id"]
    key = dict(warehouse_id=world["wh"].id, kind="count", object_id=pid)
    print_only, _ = _staff(db, world, "print", PERMS)
    assert call(c, print_only, READ, key).status_code == 403
    row, = read(c, manager, key)["rows"]
    assert len(row["lines"]) == 3
    assert all(len(line) == 3 and line[2] == "实盘 __________" for line in row["lines"])
    assert "book" not in row and "variance" not in row
    auth, _ = _staff(db, world, "staff", PERMS | {"count.read", "outbound.read", "inbound.read"})
    for kind in ("product", "carrier", "hu", "receipt", "shipment", "package", "task", "count"):
        page = read(c, auth, dict(warehouse_id=world["wh"].id, kind=kind, limit=1))
        assert len(page["rows"]) == min(page["total"], 1)
        if page["rows"]:
            assert read(c, auth, dict(key, kind=kind, object_id=page["rows"][0]["id"]))["rows"][0]["lines"]


def test_print_cross_warehouse_and_owner(db, two_warehouses):
    w, c = two_warehouses, http(db)
    wh, other = w["source"], w["target"]
    auth = operator_in(db, warehouses=[wh], owners=[w["other"].id], permissions=PERMS)
    assert read(c, auth, dict(warehouse_id=wh.id, kind="product", search=w["product"].sku))["total"] == 0
    assert call(c, auth, READ, dict(warehouse_id=wh.id, kind="product",
                                   object_id=w["product"].id)).status_code == 404
    assert call(c, auth, READ, dict(warehouse_id=wh.id, kind="location",
                                   object_id=w["loc"][other.id]["dock"].id)).status_code == 404
    assert call(c, auth, READ, dict(warehouse_id=wh.id, kind="location",
                                   search=f"FF1:location:{other.code}:TEST")).status_code == 422
    viewer = operator_in(db, warehouses=[wh], owners=[w["owner"].id], permissions=PERMS - {"task.print"})
    key = dict(warehouse_id=wh.id, kind="product", object_id=w["product"].id)
    row, = read(c, viewer, key)["rows"]
    # Capability discovery and invocation both hide capabilities outside the role.
    assert call(c, viewer, PRINT, dict(key, reason="test", digest=row["digest"])).status_code == 404
    assert read(c, viewer, key)["rows"][0]["previous"] == 0


def test_competing_requests_and_stale_label(db, world, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from factoryflow.services import printing

    c = http(db)
    user, code = _staff(db, world, "print", PERMS)
    loc = world["locs"]["bin_a"]
    key = dict(warehouse_id=world["wh"].id, kind="location", object_id=loc.id)
    preview, = read(c, user, key)["rows"]
    loc.name = "新库位名"
    db.commit()
    assert call(c, user, PRINT, dict(key, digest=preview["digest"], reason="首印")).status_code == 409
    fresh, = read(c, user, key)["rows"]
    assert fresh["lines"][0][0] == "新库位名"
    fence = Barrier(2, timeout=20)
    acquire = printing.acquire_admin_lock
    def meet(session):
        fence.wait()
        acquire(session)
    monkeypatch.setattr(printing, "acquire_admin_lock", meet)
    clients = [http(db), http(db)]
    def send(peer):
        return call(peer, user, PRINT, dict(key, reason="首印", digest=fresh["digest"])).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, clients)) == [200, 409]
    assert read(c, user, key)["rows"][0]["previous"] == 1
    assert len(list(db.scalars(select(AuditEvent).where(AuditEvent.actor_id == code,
        AuditEvent.action == printing.EVENT)))) == 1
