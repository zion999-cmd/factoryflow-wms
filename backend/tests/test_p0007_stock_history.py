"""真实库存与生产消耗核对，不把移库、交接当成消耗。"""
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.production import ProductionEvent
from factoryflow.security.authorization import DataScope
from factoryflow.services.stock_history import query
from test_p00051_capability_http_matrix import call, http, operator, scene
from test_p00051_http_outbound import _stocked
from test_p0007_production_execution import Run

HISTORY, USE = "CAP-RPT-002", "CAP-RPT-003"


def period(scene):
    return dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                since="2000-01-01T00:00:00Z", product_id=scene["product"].id)


def read(client, auth, payload, cap=HISTORY):
    response = call(client, auth, cap, payload)
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_position_rollforward_cutoff_and_scope(db, scene):
    c, auth = http(db), operator(db, scene)
    _stocked(db, c, auth, scene, 10)
    key = period(scene)
    report = read(c, auth, dict(key, view="sku"))
    row, = report["rows"]
    assert row["known"] is True
    assert [D(row[k]) for k in ("opening","incoming","outgoing","closing","age_new",
                                "age_middle","age_old","turns")] == [0,10,0,10,10,0,0,0]
    positions = read(c, auth, dict(key, view="position"))["rows"]
    assert sum(D(r["incoming"]) for r in positions) == 20
    assert sum(D(r["outgoing"]) for r in positions) == 10
    assert sum(D(r["closing"]) for r in positions) == 10
    flow = read(c, auth, dict(key, view="flow", limit=1))
    assert flow["total"] == 3 and len(flow["rows"]) == 1
    rest = read(c, auth, dict(key, view="flow", offset=1, until=flow["until"], snapshot=flow["snapshot"]))
    assert len(rest["rows"]) == 2
    assert call(c, auth, HISTORY, dict(key, view="flow", snapshot="old")).status_code == 409
    assert read(c, auth, dict(key, view="flow", offset=3))["rows"] == []
    assert call(c, auth, HISTORY, dict(key, view="sku", warehouse_id=scene["wh"].id + 999)).status_code == 404
    assert call(c, auth, HISTORY, dict(key, view="sku", until="2999-01-01T00:00:00Z")).status_code == 422
    # Exact boundary excludes a complete move at its timestamp, never one side.
    at = flow["rows"][0]["at"]
    before = read(c, auth, dict(key, view="position", until=at))
    assert len(before["rows"]) == 1
    assert D(before["rows"][0]["closing"]) == 10
    after = read(c, auth, dict(key, view="position", since=at))
    assert sum(D(r["opening"]) for r in after["rows"]) == 10
    assert sum(D(r["incoming"]) for r in after["rows"]) == 10
    assert call(c, auth, HISTORY, dict(key, view="sku", since="2026-01-01")).status_code == 422
    foreign = operator(db, scene, owner=scene["oy"].id)
    assert call(c, foreign, HISTORY, dict(key, view="sku")).status_code == 404
    assert read(c, foreign, dict(key, view="sku", owner_id=scene["oy"].id))["total"] == 0
    viewer = operator(db, scene, permissions={"stock.read"})
    assert call(c, viewer, USE, dict(key, interval="month")).status_code == 404
    assert call(c, auth, HISTORY, dict(key, view="consume")).status_code == 400


@pytest.mark.parametrize("mode", ["wms", "mes"])
def test_consumption_is_not_issue(db, scene, mode):
    run = Run(db, scene, mode)
    c, auth = run.client, run.auth
    task = run.prepare(6)
    run.step("deliver", 6, destination=run.target.code, **task)
    run.step("handover", 6, **task)
    key = period(scene)
    assert read(c, auth, dict(key, interval="day"), USE)["total"] == 0
    run.step("consume", 4, **task)
    def facts():
        return (db.scalar(select(func.count()).select_from(StockLedger)),
                db.scalar(select(func.count()).select_from(ProductionEvent)),
                db.execute(select(func.sum(StockBalance.on_hand),func.sum(StockBalance.reserved))).one())
    initial = facts()
    for grain in ("day", "week", "month", "quarter", "year"):
        used, = read(c, auth, dict(key, interval=grain), USE)["rows"]
        assert D(used["consumed"]) == D(used[mode]) == 4
        assert int(used["events"]) == 1
    row, = read(c, auth, dict(key, view="sku"))["rows"]
    assert D(row["closing"]) == D(row["age_new"]) == (4 if mode == "mes" else 6)
    assert D(row["outgoing"]) == (6 if mode == "mes" else 4)
    assert facts() == initial


def test_unreconciled_is_unknown(db, scene):
    c, auth = http(db), operator(db, scene)
    item = _stocked(db, c, auth, scene, 10)
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    # A local rollback-only probe, never hold a write lock while calling HTTP.
    with db.begin_nested() as tx:
        row = db.scalar(select(StockBalance).where(StockBalance.identity_id == item.id,
                                                  StockBalance.on_hand > 0))
        row.on_hand -= 1
        db.flush()
        result, = query(db, scope, dict(period(scene), view="sku"))["rows"]
        assert not result["known"] and result["opening"] is None and result["closing"] is None
        assert result["age_new"] is None and result["turns"] is None
        tx.rollback()


def test_activity_cohort_and_inactive_range(db, scene):
    from test_p0007_reverse import shipped
    from test_p00051_capability_http_matrix import uniq
    from factoryflow.domain.models import Product
    c, auth = http(db), operator(db, scene)
    key = period(scene) | {"view": "sku"}
    _stocked(db, c, auth, scene, 10)
    reference = db.scalar(select(func.clock_timestamp())).isoformat()
    inactive, = read(c, auth, key | {"since": reference})["rows"]
    assert inactive["activity_state"] == "inactive" and inactive["activity_class"] is None
    shipped(db, c, auth, scene, 8)
    second = Product(sku=uniq("small"), name="低频成品", owner_id=scene["ox"].id, uom="EA")
    db.add(second)
    db.commit()
    other = dict(scene, product=second)
    _stocked(db, c, auth, other, 2)
    shipped(db, c, auth, other, 2)
    assert read(c, auth, key)["rows"][0]["activity_class"] == "A"
    selected, = read(c, auth, key | {"product_id": second.id})["rows"]
    assert selected["activity_class"] == "B" and D(selected["outgoing"]) == 2
    del key["product_id"]
    assert {r["activity_class"] for r in read(c, auth, key)["rows"]} == {"A", "B"}


def test_health_uses_warehouse_day_and_current_scope(db, scene):
    from datetime import timedelta

    from factoryflow.services.shelf_life import business_day
    from test_p0007_shelf_life import stocked

    cap = "CAP-RPT-015"
    c, auth, lot, _ = stocked(db, scene)
    data = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, lot=lot.code)
    result = read(c, auth, dict(data, state="near", days=0), cap)
    row, = result["rows"]
    assert row["expires"] == result["business_date"] and row["remaining"] == "0"
    assert D(row["on_hand"]) == 10 and row["loose"] and row["quality"] == "AVAILABLE"
    for state in ("packed", "transit", "held", "expired", "undated", "blocked"):
        assert read(c, auth, dict(data, state=state), cap)["total"] == 0
    assert read(c, auth, dict(data, location=row["location"], offset=1), cap)["rows"] == []
    assert call(c, auth, cap, dict(data, owner_id=scene["ox"].id + 999)).status_code == 404
    assert call(c, operator(db, scene, permissions={"task.read"}), cap, data).status_code == 404
    # 用可回滚的档案变动核对跨页冲突。持锁期间仅同会话调用。
    from factoryflow.errors import ConflictError
    from factoryflow.services import stock_health
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    initial = stock_health.query(db, scope, data)
    lot.expiry_date = business_day(db, data["warehouse_id"]) - timedelta(days=1)
    db.flush()
    with pytest.raises(ConflictError):
        stock_health.query(db, scope, dict(data, snapshot=initial["snapshot"]))
    assert stock_health.query(db, scope, dict(data, state="expired"))["total"] == 1
    db.rollback()
