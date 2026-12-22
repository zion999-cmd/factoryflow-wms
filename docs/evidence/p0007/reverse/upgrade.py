"""用原版业务服务建立在办单，再由当前版本核对和接续。见 README。"""
import os
import sys
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from factoryflow.testing import assert_safe_test_database
from factoryflow.domain.models import StockLedger
from factoryflow.domain.returns import ReturnOrder, ReverseDocument
from test_p00051_capability_http_matrix import scene, http, operator, call, approve_via_http, uniq
from test_p00051_http_outbound import _stocked, _stage
from test_p0007_packing import pick, open_box, pack, draft, ok

url = os.environ["FFWMS_DATABASE_URL"]
engine = create_engine(url)
assert_safe_test_database(engine.url.database)
assert engine.url.database.endswith("_reverse_upgrade")
tables = ("return_order return_line return_receipt shipment shipment_line reverse_document reverse_line "
          "stock_balance inventory_identity stock_ledger posting_command reservation_group "
          "reservation_allocation stock_hold audit_event approval_request").split()


def snapshot():
    with engine.connect() as conn:
        return {t: conn.execute(text(f"select * from {t} order by 1")).all() for t in tables}


def seed(db):
    from factoryflow.domain.inbound import Receipt
    from factoryflow.domain.outbound import ShipmentLine
    assert not db.scalar(select(ReturnOrder.id))
    f = scene.__wrapped__(db)
    c, a = http(db), operator(db, f)
    item = _stocked(db, c, a, f, 15)
    order, binding = pick(db, f, c, a, _stage(db, f), 5)
    code, _ = open_box(db, f, c, a)
    packed = ok(c, a, "CAP-OUT-012", pack(code, order, binding.id, 5))
    ok(c, a, "CAP-OUT-012", {"action": "seal", "code": code})
    sid = ok(c, a, "CAP-WEB-010", draft(order, packed["binding_id"], 5))["shipment_id"]
    ok(c, a, "CAP-OUT-012", {"action": "link_shipment", "code": code, "shipment_id": sid})
    ok(c, a, "CAP-OUT-005", {"shipment_id": sid})
    line = db.scalar(select(ShipmentLine).where(ShipmentLine.shipment_id == sid))
    oid = ok(c, a, "CAP-RET-001", dict(order_no="old-customer", shipment_id=sid,
        warehouse_id=f["wh"].id, owner_id=f["ox"].id, lines=[dict(product_id=item.product_id,
        shipment_line_id=line.id, qty="4")]))["return_order_id"]
    ok(c, a, "CAP-RET-003", dict(return_order_id=oid, receipt_no="old-part",
       location_id=f["bin2"].id, lines=[dict(line_no=1, qty="2")]))
    request = dict(doc_no="old-supplier", reason="原采购退货", post=False,
        warehouse_id=f["wh"].id, receipt_id=db.scalar(select(Receipt.id)),
        lines=[dict(identity_id=item.id, location_id=f["bin"].id, qty="3")])
    approval, _ = approve_via_http(db, c, f, a, "CAP-RET-002", request)
    result = call(c, a, "CAP-RET-002", request, approval=approval)
    assert result.status_code == 200, result.text
    assert result.json()["result"]["state"] == "approved"
    print("0066 部分实收及已审批未发运就绪")


def upgrade(db):
    from alembic import command
    from alembic.config import Config
    from factoryflow.domain.models import Location, Warehouse
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.returns import ReturnReceipt
    from test_p0007_reverse import READ, END, DO, QA, step
    before = snapshot()
    command.upgrade(Config("alembic.ini"), "0067")
    assert snapshot() == before
    print("逐行一致", {k:len(v) for k,v in before.items()})
    order = db.scalar(select(ReturnOrder).where(ReturnOrder.order_no == "old-customer"))
    assert order.state == "receiving" and order.lines[0].received_qty == 2
    doc = db.scalar(select(ReverseDocument).where(ReverseDocument.doc_no == "old-supplier"))
    f = {"wh":db.get(Warehouse, order.warehouse_id), "ox":db.get(Owner, order.owner_id)}
    c, auth = http(db), operator(db, f)
    key = dict(order_id=order.id)
    fact, = ok(c, auth, READ, key)["events"]
    assert fact["action"] == "receive" and fact["receipt"] == "old-part"
    location = db.scalar(select(ReturnReceipt.location_id))
    ok(c, auth, "CAP-RET-003", dict(return_order_id=order.id, receipt_no=uniq("new"),
       location_id=location, lines=[dict(line_no=1, qty="2")]))
    for received in ok(c, auth, READ, key)["events"]:
        for action in ("pass", "release"):
            ok(c, auth, QA, step(c, auth, key, action, intake_id=received["id"]))
    ok(c, auth, END, step(c, auth, key, "close"))
    vendor = dict(document_id=doc.id)
    assert call(c, auth, DO, step(c, auth, vendor, "reserve", line_no=1, qty="3")).status_code == 409
    ok(c, auth, DO, step(c, auth, vendor, "cancel"))
    db.expire_all()
    assert doc.state == "cancelled" and doc.approval_grant_id
    assert order.state == "closed" and order.lines[0].received_qty == 4
    assert not db.scalar(select(StockLedger.id).where(StockLedger.movement_type == "supplier_return"))
    print("客户补收、两笔检验恢复及关单成功。旧退供批准未升级为发运授权，取消后无扣账。")


with Session(engine) as db:
    assert db.scalar(text("select version_num from alembic_version")) == "0066"
    db.rollback()
    {"seed": seed, "upgrade": upgrade}[sys.argv[1]](db)
