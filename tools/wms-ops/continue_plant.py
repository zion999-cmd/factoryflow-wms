"""§12 仅用于本机独立测试实例。接续 test_plant_continuity 的单测库副本。"""
import sys
from decimal import Decimal as D

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.services import inventory_service, masterdata_service as md, return_service
from factoryflow.testing import assert_safe_test_database
from test_p00051_capability_http_matrix import PERMISSIONS, call, http, operator, uniq
from test_p00055_cross_warehouse import line_no_of, on_hand, operator_in, start_cross_warehouse
from test_p0007_combined import putaway
from test_p0007_document_review import inbound, ok
from test_p0007_metrics import metric
from test_p0007_production_execution import Run
from test_p0007_production_reservation import stock
from test_p0007_production_settlement import change
from test_p0007_putaway import queue
from test_p0007_receipt import accept, arrive
from test_p0007_supply import facts, scenario


def purchase(db, c, user, scene):
    order = inbound(scene, "6", dispatch=True)
    order["lines"].append({"product_id": scene["fg"].id, "expected_qty": "3"})
    key = ok(c, user, "CAP-IN-006", order)["inbound_order_id"]
    rid = arrive(c, user, scene, key)
    ok(c, user, "CAP-IN-008", dict(receipt_id=rid, line_no=1, qty="6",
                                   quality_status="QUARANTINE", command_ref=uniq("rcv")))
    accept(c, user, rid, 3, line=2)
    raw, finished = queue(db, rid)
    assert db.get(InventoryIdentity, raw.identity_id).quality_status == "QUARANTINE"
    assert db.get(InventoryIdentity, finished.identity_id).product_id == scene["fg"].id
    qa = operator(db, scene, permissions={"return.quality", "return.read"})
    check = dict(method="percent", value="50", sampled="3", defective="0", report=uniq("QA"))
    ok(c, qa, "CAP-RET-005", dict(identity_id=raw.identity_id, location_id=raw.location_id,
                                  approve=True, qty="6", inspection=check, command_ref=uniq("QC"),
                                  reason="到货抽检合格"))
    raw_id, = [row.identity_id for row in queue(db, rid) if row.qty == 6]
    assert db.get(InventoryIdentity, raw_id).quality_status == "AVAILABLE"
    putaway(db, c, user, scene, rid)
    assert stock(db, scene)[:2] == (21, 0)
    return raw_id


def location(db, warehouse, kind):
    zone = md.create_zone(db, warehouse_id=warehouse.id, code=uniq("Z"), name="周转", kind=kind)
    return md.create_location(db, warehouse_id=warehouse.id, code=uniq("P"), zone_id=zone.id,
                              name="周转位", kind=kind)


def transfer(db, c, user, scene, item):
    src, origin = scene["wh"], scene["bin"]
    dst = md.create_warehouse(db, code=uniq("W"), site_id=src.site_id, name="分仓")
    bucket, target = location(db, src, "in_transit"), location(db, dst, "bulk")
    db.commit()
    both = operator_in(db, warehouses=[src, dst], owners=[scene["ox"].id], permissions=PERMISSIONS)
    sites = dict(source=src, target=dst, loc={src.id: {"bin": origin}, dst.id: {"bin": target}})
    order, tid = start_cross_warehouse(db, c, both, sites, item, 6, source="bin")
    key = dict(order_id=order, task_id=tid, line_no=line_no_of(db, tid))
    receive = dict(key, warehouse_id=dst.id, action="receive", qty="4")
    assert call(c, user, "CAP-IE-005", receive).status_code == 404
    ok(c, both, "CAP-IE-005", receive)
    assert on_hand(db, item, bucket.id) == 6 and on_hand(db, item, target.id) == 0
    ok(c, both, "CAP-MV-001", dict(task_id=tid))
    assert on_hand(db, item, bucket.id) == 2 and on_hand(db, item, target.id) == 4
    ok(c, both, "CAP-IE-005", dict(key, warehouse_id=src.id, action="return_remaining",
                                   qty="2", source_code=origin.code, reason=uniq("POD")))
    assert stock(db, scene)[:2] == (17, 0)
    assert stock(db, dict(scene, wh=dst))[:2] == (4, 0)
    assert on_hand(db, item, bucket.id) == 0
    assert not inventory_service.invariant_violations(db, warehouse_id=dst.id)


def refill(db, c, user, scene, item):
    # 线边保管。已送达的预占切片与按水位补入的自由量必须可分别核对。
    run = Run(db, scene, stocked=False)
    initial = run.prepare(6)
    run.step("deliver", 6, destination=run.target.code, **initial)
    run.step("handover", 6, **initial)
    assert stock(db, scene)[:2] == (17, 10)
    cap = "CAP-IE-001"
    rule = ok(c, user, cap, dict(action="create_rule", warehouse_id=scene["wh"].id,
              owner_id=scene["ox"].id, product_id=scene["product"].id, uom="EA",
              from_location_id=run.origin.id, to_location_id=run.target.id,
              min_level="2", target_level="12", safety_stock="3", batch_qty="2"))["rule"]["id"]
    evaluate = dict(action="evaluate", rule_id=rule)
    view = ok(c, user, cap, evaluate)["evaluation"]
    assert tuple(D(view[k]) for k in ("present", "reserved", "free", "suggested_qty")) == (6, 6, 0, 4), view
    task = ok(c, user, cap, dict(action="create_task", rule_id=rule, qty="4"))["task"]["task_id"]
    follow = ok(c, user, cap, evaluate)["evaluation"]
    assert D(follow["booked"]) == 4 and D(follow["suggested_qty"]) == 0
    ok(c, user, cap, dict(action="confirm_task", task_id=task))
    assert stock(db, scene)[:2] == (17, 10)
    assert on_hand(db, item, run.origin.id) == 7 and on_hand(db, item, run.target.id) == 10
    run.step("consume", 6, **initial)
    extra = run.prepare(2)
    run.step("deliver", 2, destination=run.target.code, **extra)
    run.step("handover", 2, **extra)
    run.step("consume", 2, **extra)
    assert stock(db, scene)[:2] == (9, 2)
    change(run, "stop")
    assert change(run, "close")["state"] == "closed"
    assert stock(db, scene)[:2] == (9, 0)
    assert on_hand(db, item, run.origin.id) == 5 and on_hand(db, item, run.target.id) == 4


def run(db):
    wh = db.scalars(select(Warehouse)).one()
    raw, fg = db.scalars(select(Product).order_by(Product.id))
    assert raw.owner_id == fg.owner_id
    bin_a, bin_b = db.scalars(select(Location).filter_by(kind="bulk").order_by(Location.pick_sequence))
    dock = db.scalars(select(Location).filter_by(kind="dock")).one()
    scene = dict(wh=wh, ox=db.get(Owner, raw.owner_id), product=raw, fg=fg, dock=dock, bin=bin_a, bin2=bin_b)
    goods = dict(scene, product=fg)
    assert stock(db, scene) == (15, 0, 24) and stock(db, goods) == (3, 2, 24)
    prior = db.execute(text("select * from stock_ledger order by id")).all()
    with http(db) as c:
        user = operator(db, scene)
        item = purchase(db, c, user, scene)
        transfer(db, c, user, scene, item)
        print("调拨后", stock(db, scene), stock(db, goods))
        refill(db, c, user, scene, item)
        before = facts(db)
        row, = ok(c, user, "CAP-RPT-004", scenario(goods))["rows"]
        assert tuple(D(row[k]) for k in ("physical", "reserved", "available", "gap")) == (6, 2, 4, 4)
        loss, = ok(c, user, "CAP-RPT-009", metric(scene, "loss"))["rows"]
        assert D(loss["actual"]) == 1 and facts(db) == before
    assert db.execute(text("select * from stock_ledger order by id limit 24")).all() == prior
    assert not return_service.reverse_invariant_violations(db)
    assert not inventory_service.invariant_violations(db, warehouse_id=wh.id)
    print("原仓原料、成品及全局流水数", stock(db, scene), stock(db, goods), "分仓原料 4，损耗 1，旧流水一致")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("核验禁止关闭断言")
    engine = create_engine(settings.database_url)
    name = assert_safe_test_database(engine.url.database)
    assert engine.url.port == 55467 and engine.url.host in ("localhost", "127.0.0.1")
    assert name == sys.argv[1] and name.startswith("factoryflow_test_ret67_plantnext")
    with Session(engine) as session:
        assert session.scalar(text("select current_database()")) == name
        assert session.scalar(text("select version_num from alembic_version")) == "0070"
        run(session)
