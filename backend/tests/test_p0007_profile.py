"""核对同一物料的实物、需求占用、任务和可见来源。"""
from decimal import Decimal as D

from test_p00051_capability_http_matrix import call, http, operator, scene
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_production import ok
from test_p0007_remaining import demand, allocate, reserve, task
from test_p0007_supply import facts
from test_p00055_cross_warehouse import two_warehouses

READ = "CAP-RPT-022"


def test_profile_links_without_double_counting(db, scene):
    c, auth = http(db), operator(db, scene)
    limited = operator(db, scene, permissions={"stock.read"})
    _stocked(db, c, auth, scene, 10)
    stage = _stage(db, scene)
    key = demand(c, auth, scene, stage, [4])
    allocate(c, auth, key)
    reserve(c, auth, key)
    task(c, auth, key, stage)
    before = facts(db)
    body = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, product_id=scene["product"].id)
    assert call(c, limited, READ, body).status_code == 404
    assert call(c, auth, READ, body | {"owner_id": scene["oy"].id}).status_code == 404
    view = ok(c, auth, READ, body)
    summary = view["summary"]
    assert [D(summary[k]) for k in ("physical", "transit", "reserved", "available", "sales",
            "remaining", "prior_gap")] == [10, 0, 4, 6, 0, 6, 0]
    assert summary["consumed"] is None and summary["coverage_days"] is None
    sale, = [s for s in view["rows"] if s["kind"] == "sales"]
    job, = [s for s in view["rows"] if s["kind"] == "task"]
    assert D(job["planned"]) == D(sale["held"]) == 4 and D(job["posted"]) == 0
    page = dict(body, snapshot=view["snapshot"], limit=1)
    assert ok(c, auth, READ, page | {"offset": 1})["rows"] == view["rows"][1:2]
    result = ok(c, auth, READ, page | {"search": sale["number"].lower()})
    assert result["rows"] == [sale] and result["summary"] == summary and facts(db) == before
    demand(c, auth, scene, stage, [9])
    assert call(c, auth, READ, page).status_code == 409
    assert D(ok(c, auth, READ, body)["summary"]["prior_gap"]) == 3


def test_transit_is_not_supply_even_with_an_allocatable_location_override(db, two_warehouses):
    from test_p00055_cross_warehouse import (
        client_and_headers, operator_in, stock_in_warehouse, start_cross_warehouse)
    from test_p00051_capability_http_matrix import PERMISSIONS

    w = two_warehouses
    src, dst, owner = w["source"], w["target"], w["owner"].id
    bucket = w["loc"][src.id]["bucket"]
    bucket.kind = "bulk"
    bucket.allocatable_override = True
    db.commit()
    c, auth, scene = client_and_headers(db, w)
    item = stock_in_warehouse(db, w, scene, 10)
    start_cross_warehouse(db, c, auth, w, item, 10)
    both = operator_in(db, warehouses=[src, dst], owners=[owner], permissions=PERMISSIONS)
    single = operator_in(db, warehouses=[src], owners=[owner], permissions=PERMISSIONS)
    body = dict(warehouse_id=src.id, owner_id=owner, product_id=w["product"].id)
    data = ok(c, both, READ, body)
    assert [D(data["summary"][k]) for k in ("physical", "transit", "available")] == [0, 10, 0]
    assert {r["kind"] for r in data["rows"]} == {"transfer_out", "task"}
    assert ok(c, single, READ, body)["rows"] == []
    prior = facts(db)
    key = demand(c, both, scene, w["loc"][src.id]["stage"], [2])
    attempt = allocate(c, both, key)
    assert not attempt["allocations"] and D(attempt["short"]) == 2
    assert facts(db) == prior
    assert D(ok(c, both, READ, body)["summary"]["prior_gap"]) == 2
