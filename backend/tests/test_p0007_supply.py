"""分时供需使用真实收货、预约、订单占用和工单现场实绩。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.models import Product, StockBalance, StockLedger
from factoryflow.domain.reservation import ReservationAllocation
from factoryflow.domain.task import WarehouseTask
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p00055_cross_warehouse import two_warehouses
from test_p0007_arrival import setup, change, accept
from test_p0007_production import create, ok, WRITE
from test_p0007_production_execution import Run
from test_p0007_remaining import demand, allocate, reserve

READ = "CAP-RPT-004"


def scenario(scene):
    return dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, kind="customer",
                required_at=(datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
                finished=dict(product_id=scene["product"].id, uom="EA", qty="8"), lines=[])


def facts(db):
    return ([tuple(row) for row in db.execute(select(StockBalance.id, StockBalance.on_hand,
            StockBalance.reserved, StockBalance.held).order_by(StockBalance.id))],
            list(db.execute(select(ReservationAllocation.id, ReservationAllocation.qty,
                 ReservationAllocation.fulfilled_qty).order_by(ReservationAllocation.id))),
            db.scalar(select(func.count()).select_from(StockLedger)),
            db.scalar(select(func.count()).select_from(WarehouseTask)))


def test_customer_competition_and_pinned_demand(db, scene):
    client, auth = http(db), operator(db, scene)
    _stocked(db, client, auth, scene, 10)
    key = demand(client, auth, scene, _stage(db, scene), [4])
    body = scenario(scene)
    before = facts(db)
    view = ok(client, auth, READ, body)
    row, = view["rows"]
    assert view["materials_ready"] is None and view["delivery_at"] is None
    assert D(row["physical"]) == 10 and D(row["gap"]) == 2
    assert D(row["at_risk_if_prioritised"]) == 2 and D(row["sales"]) == 4
    assert D(row["curve"][-1]["projected"]) == -2
    assert row["shortage_at"] == body["required_at"] and row["coverage_days"] is None
    assert facts(db) == before
    allocate(client, auth, key)
    reserve(client, auth, key)
    before = facts(db)
    for _ in range(2):
        after, = ok(client, auth, READ, body)["rows"]
        sales, = [s for s in after["sources"] if s["kind"] == "sales"]
        assert D(sales["held"]) == 4 and D(sales["qty"]) == 0
        assert D(after["available"]) == 6 and D(after["gap"]) == 2
        assert D(after["at_risk_if_prioritised"]) == 0 and D(after["reserved"]) == 4
        assert D(after["curve"][-1]["projected"]) == -2 and facts(db) == before
    job = ok(client, auth, WRITE, create(scene, priority="urgent"))
    ok(client, auth, WRITE, dict(action="release", order_id=job["id"], version=1))
    busy, = ok(client, auth, READ, body)["rows"]
    assert D(busy["prior_gap"]) == 4 and D(busy["protected_gap"]) == 8
    assert D(busy["curve"][-1]["original"]) == -4
    assert D(busy["curve"][-1]["projected"]) == -12
    assert [s["priority"] for s in busy["sources"] if s["kind"] == "production"] == ["urgent"]


def test_plan_separate_from_actual_and_cycle(db, scene):
    client, auth, notice, window = setup(db, scene)
    plan = ok(client, auth, "CAP-IN-014", notice)
    body = scenario(scene)
    body.update(kind="production", lines=[body.pop("finished") | {"safety": "2"}])
    first, = ok(client, auth, READ, body)["rows"]
    assert D(first["curve"][-1]["projected"]) == -8 and D(first["curve"][-1]["with_forecast"]) == -2
    assert first["receipts"] == 0 and first["lead_days"] is None
    revised = ok(client, auth, "CAP-IN-014", change(plan, "revise", expected_at=notice["expected_at"],
                  reason="已预约", lines=notice["lines"], **window))
    row, = ok(client, auth, READ, body)["rows"]
    assert D(row["gap"]) == 8 and D(row["protected_gap"]) == 2
    assert D(row["curve"][1]["projected"]) == 6 and D(row["curve"][-1]["projected"]) == -2
    assert row["sufficient_at"] is None
    smaller = body | {"lines": [body["lines"][0] | {"qty": "5"}]}
    estimated = ok(client, auth, READ, smaller)
    assert estimated["estimated_material_at"] == notice["expected_at"]
    assert estimated["materials_ready"] is False and estimated["delivery_at"] is None
    assert D(row["later_or_unknown"]) == 4 and row["safety_at"] == row["curve"][0]["at"]
    short = body | {"required_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()}
    early, = ok(client, auth, READ, short)["rows"]
    assert D(early["protected_gap"]) == 8 and D(early["later_or_unknown"]) == 10
    arrival = ok(client, auth, "CAP-IN-014", change(revised, "arrive", receipt_no=uniq("arr")))
    accept(client, auth, arrival["receipt_id"], 4)
    result, = ok(client, auth, READ, body)["rows"]
    assert D(result["physical"]) == 4 and D(result["scheduled"]) == 0
    assert result["receipts"] == result["notices"] == 1 and D(result["deviation_hours"]) < 0
    assert D(result["lead_days"]) >= 0


def test_expanded_materials_scope_and_missing_authority(db, scene):
    client, auth = http(db), operator(db, scene)
    raw = Product(sku=uniq("raw"), name="辅料", owner_id=scene["ox"].id, uom="KG", decimals_allowed=True)
    db.add(raw)
    db.commit()
    body = scenario(scene) | {"lines": [dict(product_id=raw.id, uom="KG", qty="1.4123")]}
    result = ok(client, auth, READ, body)
    assert result["materials_ready"] is False
    assert [(r["uom"], D(r["gap"])) for r in result["rows"]] == [("EA", 8), ("KG", D("1.4123"))]
    assert call(client, auth, READ, body | {"lines": [body["finished"]]}).status_code == 422
    assert call(client, auth, READ, body | {"required_at": "2020-01-01T00:00:00Z"}).status_code == 422
    assert call(client, auth, READ, body | {"owner_id": scene["oy"].id}).status_code == 404
    limited = operator(db, scene, permissions={"production.read", "outbound.read", "stock.read", "inbound.read"})
    assert call(client, limited, READ, body).status_code == 404


def test_consumption_coverage_uses_physical_events(db, scene):
    run = Run(db, scene, mode="mes")
    task = run.prepare(6)
    run.step("deliver", 6, destination=run.target.code, **task)
    run.step("handover", 6, **task)
    body = scenario(scene)
    first, = ok(run.client, run.auth, READ, body)["rows"]
    assert first["coverage_days"] is None and D(first["physical"]) == 4
    run.step("consume", 3, **task)
    second, = ok(run.client, run.auth, READ, body)["rows"]
    assert D(second["consumed"]) == 3 and D(second["physical"]) == 4
    assert D(second["coverage_days"]) == 0 and D(second["production"]) == 0



def test_transfer_has_one_in_transit_bucket_and_only_whole_order_scope(db, two_warehouses):
    from test_p00055_cross_warehouse import (
        client_and_headers, line_no_of, operator_in, stock_in_warehouse, start_cross_warehouse)
    from test_p00051_capability_http_matrix import PERMISSIONS

    w = two_warehouses
    c, auth, scene = client_and_headers(db, w)
    src, dst = w["source"], w["target"]
    item = stock_in_warehouse(db, w, scene, 10)
    order, tid = start_cross_warehouse(db, c, auth, w, item, 10)
    arrive = dict(order_id=order, task_id=tid, line_no=line_no_of(db, tid),
                  warehouse_id=dst.id, action="receive", qty="4")
    ok(c, auth, "CAP-IE-005", arrive)
    ok(c, auth, "CAP-MV-001", {"task_id": tid})
    both = operator_in(db, warehouses=[src, dst], owners=[w["owner"].id], permissions=PERMISSIONS)
    single = operator_in(db, warehouses=[src], owners=[w["owner"].id], permissions=PERMISSIONS)
    body = scenario(scene)
    source, = ok(c, both, READ, body)["rows"]
    target, = ok(c, both, READ, body | {"warehouse_id": dst.id})["rows"]
    assert D(source["physical"]) == 0 and D(source["transit"]) == 6 and D(target["physical"]) == 4
    assert D(source["curve"][-1]["projected"]) == -8
    assert [(s["kind"], D(s["qty"])) for s in source["sources"]] == [("transfer_out", 6)]
    assert [(s["kind"], D(s["qty"])) for s in target["sources"]] == [("transfer_in", 6)]
    assert ok(c, single, READ, body)["rows"][0]["sources"] == []
    assert call(c, single, READ, body | {"warehouse_id": dst.id}).status_code == 404
