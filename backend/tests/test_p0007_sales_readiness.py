"""同一订单不重复使用可分配量。跨单争用不等于本行已缺货。"""
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_alerts import ok, READ, CONFIG, SCAN, HANDLE, RIGHTS, _staff
from test_p0007_remaining import demand, allocate, reserve
from test_p0007_supply import facts

PERMS = RIGHTS | {"outbound.read", "production.read"}


def area(scene):
    return dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, kind="readiness")


def test_fulfilment_comparison_is_read_only_and_confined(db, scene):
    c, op, stage = http(db), operator(db, scene), _stage(db, scene)
    viewer = operator(db, scene, permissions=PERMS)
    _stocked(db, c, op, scene, 10)
    key = demand(c, op, scene, stage, [6])
    request = dict(area(scene), action="live", threshold="0")
    def current():
        return ok(c, viewer, READ, request)["rows"]
    assert not current()
    assert call(c, operator(db, scene, permissions=PERMS - {"stock.read"}), READ, request).status_code == 403
    assert call(c, viewer, READ, dict(request, owner_id=scene["oy"].id)).status_code == 404
    demand(c, op, scene, stage, [5])
    before = facts(db)
    rows = current()
    assert len(rows) == 2 and all("存在争用" in r["basis"] for r in rows)
    assert facts(db) == before
    allocate(c, op, key)
    assert len(current()) == 2
    reserve(c, op, key)
    short, = current()
    assert "尚缺 1.0000 EA" in short["basis"]
    _stocked(db, c, op, scene, 2)
    assert not current()
    number = uniq("LOT")
    ok(c, op, "CAP-OUT-001", dict(order_no=number, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
        staging_location_id=stage.id, lines=[dict(product_id=scene["product"].id, qty="1", lot_code="DIFFERENT")]))
    lot, = current()
    assert lot["order_no"] == number and "尚缺 1.0000 EA" in lot["basis"]


def test_same_order_competes_for_stock_and_requires_recheck(db, scene):
    c, op, stage = http(db), operator(db, scene), _stage(db, scene)
    manager, _ = _staff(db, scene, "control", PERMS)
    worker, code = _staff(db, scene, "cover", PERMS - {"alert.scan", "alert.configure"})
    _stocked(db, c, op, scene, 10)
    demand(c, op, scene, stage, [6, 5])
    key = area(scene)
    person, = ok(c, manager, READ, dict(key, action="people", search=code))["rows"]
    setup = dict(key, action="preview", threshold="0", version=0, severity="high", enabled=True, recipient=person["id"])
    preview = ok(c, manager, READ, setup)
    assert preview["matches"] == 1
    ok(c, manager, CONFIG, dict(setup, action="publish", digest=preview["digest"], note="核实出库行"))
    scan = dict(key, action="scan", version=1)
    assert ok(c, manager, SCAN, scan)["created"] == 1
    assert ok(c, manager, SCAN, scan)["created"] == 0
    risk, = ok(c, worker, READ, dict(key, action="inbox", mine=True))["rows"]
    assert "第 2 行" in risk["reference"] and "尚缺 1.0000 EA" in risk["basis"]
    handle = dict(key, alert_id=risk["id"], version=1, action="handle", note="已通知收货")
    ok(c, worker, HANDLE, handle)
    verify = dict(handle, version=2, action="verify", note="核查原单")
    assert call(c, manager, HANDLE, verify).status_code == 409
    _stocked(db, c, op, scene, 1)
    assert ok(c, manager, HANDLE, verify)["state"] == "resolved"
