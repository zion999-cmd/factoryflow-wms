"""问题批次追溯只认本仓本货主实物和已执行事实。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.models import Product, StockLedger
from factoryflow.services.masterdata_service import create_lot
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p0007_packing import draft, ok, pick
from test_p0007_shelf_life import stocked

CAP = "CAP-INV-001"


def criteria(scene, **kw):
    return {"action": "lot_trace", "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id, **kw}


def test_receipt_live_claim_shipment_and_empty_history(db, scene):
    client, auth, lot, _ = stocked(db, scene)
    stage = _stage(db, scene)

    def read(view, **kw):
        return ok(client, auth, CAP, criteria(scene, lot_id=lot.id, view=view, **kw))

    def quantity(view):
        return sum(D(row["qty"]) for row in read(view)["rows"])

    row, = read("receipts")["rows"]
    assert row["order_no"] and row["receipt_no"] and D(row["qty"]) == 10
    assert quantity("positions") == 10
    for qty in (4, 6):
        key, binding = pick(db, scene, client, auth, stage, qty)
        doc = draft(key, binding.id, qty)
        sid = ok(client, auth, "CAP-WEB-010", doc)["shipment_id"]
        assert quantity("reserved") == qty
        assert quantity("shipped") == (0 if qty == 4 else 4)
        ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
        assert quantity("reserved") == 0
        shipped = read("shipped", limit=1)
        assert shipped["rows"][0]["shipment_no"] == doc["shipment_no"]
        assert D(shipped["rows"][0]["qty"]) == qty
    count = db.scalar(select(func.count()).select_from(StockLedger))
    assert read("positions")["result"]["total"] == 0
    assert quantity("shipped") == 10
    assert read("shipped", offset=2)["rows"] == []
    assert read("shipped", limit=1)["result"]["total"] == 2
    assert quantity("movements") == 0
    assert read("lots", search=lot.supplier_lot)["rows"][0]["id"] == lot.id
    assert read("lots", search="%")["rows"] == []
    assert db.scalar(select(func.count()).select_from(StockLedger)) == count


def test_actual_lot_not_same_name_master_or_another_owner(db, scene):
    client, auth, lot, _ = stocked(db, scene)
    second = Product(sku=uniq("other"), name="同名批次", uom="EA", owner_id=scene["ox"].id, batch_tracked=True)
    db.add(second)
    db.flush()
    other = create_lot(db, product_id=second.id, code=lot.code)
    db.commit()
    result = ok(client, auth, CAP, criteria(scene, search=lot.code))
    assert [row["product_id"] for row in result["rows"]] == [lot.product_id]
    for bad in [{"lot_id": other.id}, {"lot_id": lot.id, "product_id": second.id}]:
        assert call(client, auth, CAP, criteria(scene, view="positions", **bad)).status_code == 404
    different = operator(db, scene, owner=scene["oy"].id)
    assert call(client, different, CAP, criteria(scene, lot_id=lot.id)).status_code == 404
    hidden = criteria(scene, owner_id=scene["oy"].id, search=lot.code)
    assert ok(client, different, CAP, hidden)["result"]["total"] == 0
    assert call(client, auth, CAP, criteria(scene, warehouse_id=scene["wh"].id + 10000)).status_code == 404
    stock_only = operator(db, scene, permissions={"stock.read"})
    for view in ("receipts", "shipped", "reserved"):
        assert call(client, stock_only, CAP, criteria(scene, lot_id=lot.id, view=view)).status_code == 403
    for view in ("movements", "positions"):
        result = ok(client, stock_only, CAP, criteria(scene, lot_id=lot.id, view=view))
        assert all("customer_ref" not in r and "order_no" not in r for r in result["rows"])
    assert call(client, auth, CAP, criteria(scene, view="shipped")).status_code == 422
    assert call(client, auth, CAP, criteria(scene, limit=0)).status_code == 422


def test_one_order_partially_shipped_keeps_unshipped_claim(db, scene):
    client, auth, lot, _ = stocked(db, scene)
    stage = _stage(db, scene)
    key, binding = pick(db, scene, client, auth, stage, 8)
    sid = ok(client, auth, "CAP-WEB-010", draft(key, binding.id, 3))["shipment_id"]
    ok(client, auth, "CAP-OUT-005", {"shipment_id": sid})
    for view, qty in (("shipped", 3), ("reserved", 5)):
        row, = ok(client, auth, CAP, criteria(scene, lot_id=lot.id, view=view))["rows"]
        assert row["order_id"] == key and D(row["qty"]) == qty
    result = ok(client, auth, CAP, criteria(scene, lot_id=lot.id, view="positions"))
    assert sorted(D(r["qty"]) for r in result["rows"]) == [2, 5]
    assert sum(D(r["reserved"]) for r in result["rows"]) == 5
    assert call(client, auth, CAP, criteria(scene, lot_id=lot.id, view="shipped", hu_id=99)).status_code == 422
