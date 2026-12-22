"""同一时点的仓内与在途必须按库存健康和实际跨仓调拨口径分桶。"""
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import func, select

from factoryflow.services.integration_business import compare
from test_p00055_cross_warehouse import (
    two_warehouses, client_and_headers, stock_in_warehouse, start_cross_warehouse,
    on_hand, call, line_no_of,
)


def test_zone_bucket_follows_actual_transit(db, two_warehouses):
    w = two_warehouses
    source, target = w["source"], w["target"]
    bucket = w["loc"][source.id]["bucket"]
    # 调拨按在途区选择活动库位。先配置普通库位，后发起实际调拨。
    bucket.kind = "bulk"
    db.commit()
    client, auth, scene = client_and_headers(db, w)
    item = stock_in_warehouse(db, w, scene, 10)
    order, tid = start_cross_warehouse(db, client, auth, w, item, 10)
    assert on_hand(db, item, bucket.id) == 10
    route = SimpleNamespace(warehouse_id=source.id, owner_id=w["owner"].id)
    line = dict(material=w["product"].sku, unit="EA", lot=None, quality="AVAILABLE")
    def snapshot(qty):
        return dict(as_of=db.scalar(select(func.clock_timestamp())).isoformat(), lines=[
            dict(line, bucket="warehouse", on_hand="0", line_ref="0001"),
            dict(line, bucket="transit", on_hand=str(qty), line_ref="0002")])
    def check(data, qty):
        result = compare(db, route, data)
        assert [Decimal(r["actual_qty"]) for r in result["lines"]] == [0, qty]
        assert result["state"] == "matched"
    prior = snapshot(10)
    check(prior, 10)
    assert call(client, auth, "CAP-IE-005", dict(order_id=order, task_id=tid, line_no=line_no_of(db, tid),
        warehouse_id=target.id, action="receive", qty="4")).status_code == 200
    assert call(client, auth, "CAP-MV-001", {"task_id": tid}).status_code == 200
    assert on_hand(db, item, bucket.id) == 6
    check(snapshot(6), 6)
    check(prior, 10)
