"""三班原桶核清后续验。只可在已恢复的流程厂副本显式运行。"""

from sqlalchemy import select, func, create_engine
from sqlalchemy.orm import Session
from p0008_plant import (
    database,
    verify,
    StockBalance,
    StockLedger,
    InventoryIdentity,
    ProductionOrder,
    Location,
    Product,
    Warehouse,
    Owner,
    HandlingUnit,
    http,
    call,
    uniq,
)
from test_p00051_capability_http_matrix import operator
from test_p0007_incidents import WRITE, DECIDE, step, stock, ok
from test_p0007_document_review import inbound
from test_p0007_receipt import arrive
from p0008_discrete import put, amount
from test_p00055_cross_warehouse import line_no_of


def verify_and_move(db):
    (order,) = db.scalars(select(ProductionOrder))
    assert order.state == "closed"
    (hu,) = db.scalars(select(HandlingUnit))
    (i,) = db.scalars(select(InventoryIdentity).filter_by(hu_id=hu.id))
    loc = db.get(Location, hu.location_id)
    dest = db.get(Location, order.location_id)
    s = dict(
        wh=db.get(Warehouse, order.warehouse_id),
        ox=db.get(Owner, order.owner_id),
        bin=loc,
        bin2=dest,
        dock=db.scalars(select(Location).filter_by(kind="dock")).one(),
        hu=hu,
        lot=i.lot_id,
        product=db.get(Product, i.product_id),
    )
    verify(db, s, 184, loc, 0)
    area = dict(warehouse_id=order.warehouse_id, owner_id=order.owner_id)
    c, u = http(db), operator(db, s)
    lead = operator(
        db, s, permissions={"incident.decide", "incident.read", "stock.read"}
    )
    audit = dict(
        **area,
        action="report",
        reference=uniq("case"),
        stage="storage",
        category="damage",
        location_id=loc.id,
        identity_id=i.id,
        qty="184",
        note="桶盖松动，复核退料",
        evidence=uniq("photo"),
    )
    row = ok(c, u, WRITE, audit)
    assert stock(db, audit) == (184, 184, 0, [])
    attempt = dict(
        action="unload",
        identity_id=i.id,
        hu_id=hu.id,
        qty="1",
        command_ref=uniq("skip"),
    )
    assert call(c, u, "CAP-WEB-016", attempt).status_code == 409
    row = ok(c, u, WRITE, step(row, "investigate"))
    assert call(c, u, DECIDE, step(row, "restore")).status_code == 403
    row = ok(c, lead, DECIDE, step(row, "restore"))
    assert stock(db, audit) == (184, 184, 0, [])
    row = ok(c, u, WRITE, step(row, "recover"))
    assert ok(c, u, WRITE, step(row, "close"))["state"] == "closed"
    verify(db, s, 184, loc, 0)
    print("本桶 184 单案解冻，旧批 2 不变", flush=True)

    def material(name, units, weight):
        body = dict(
            action="create",
            name=name,
            sku=uniq("v1"),
            owner_id=order.owner_id,
            uom=units,
            batch_tracked=True,
            unit_net_weight_kg=weight,
        )
        key = ok(c, u, "CAP-MD-013", body)["product"]["id"]
        return db.get(Product, key)

    def receive(p, units):
        order_id = ok(
            c, u, "CAP-IN-006", inbound(dict(s, product=p), str(sum(units)), True)
        )["inbound_order_id"]
        receipt = arrive(c, u, s, order_id)
        for n in units:
            lot = uniq("new")
            ok(c, u, "CAP-MD-011", dict(action="create_lot", product_id=p.id, code=lot))
            ok(
                c,
                u,
                "CAP-IN-008",
                dict(
                    receipt_id=receipt,
                    line_no=1,
                    qty=str(n),
                    command_ref=uniq("rc"),
                    lot_code=lot,
                ),
            )
        put(db, c, u, s, receipt)
        amount(db, s, p, sum(units), 0)
        return db.scalars(
            select(StockBalance.identity_id)
            .filter_by(location_id=loc.id, product_id=p.id)
            .where(StockBalance.on_hand > 0)
            .order_by(StockBalance.on_hand)
        ).all()

    wrap = material("包装材料", "EA", "0.2")
    mid = material("中间品", "KG", "1")
    a, b = receive(wrap, (2, 3))
    first, other = receive(mid, (8, 12))

    def create_hu(**policy):
        code = uniq("type")
        ok(
            c,
            u,
            "CAP-HU-008",
            dict(action="create", code=code, name="周转箱", **policy),
        )
        return ok(
            c,
            u,
            "CAP-WEB-016",
            dict(**area, action="create", code=uniq("box"), hu_type=code),
        )["hu_id"]

    def load(key, ident, n, expected=None):
        body = dict(
            action="load",
            location_id=loc.id,
            identity_id=ident,
            hu_id=key,
            qty=str(n),
            command_ref=uniq("load"),
        )
        if not expected:
            return ok(c, u, "CAP-WEB-016", body)
        prior = db.scalar(select(func.count(StockLedger.id)))
        from unittest import TestCase

        with TestCase().assertLogs("factoryflow", level="WARNING") as log:
            result = call(c, u, "CAP-WEB-016", body)
        assert (
            result.status_code == 422
            and result.json()["error"]["code"] == "EQUIPMENT_RULE_VIOLATION"
        ), result.text
        reasons = [
            getattr(r, "details", {}).get("internal_message", "") for r in log.records
        ]
        assert expected in result.text or any(
            expected in reason for reason in reasons
        ), reasons
        print("按实拒绝", reasons, flush=True)
        assert db.scalar(select(func.count(StockLedger.id))) == prior

    def balance(key, pos):
        db.expire_all()
        return db.execute(
            select(InventoryIdentity, StockBalance.on_hand)
            .join(StockBalance, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                InventoryIdentity.hu_id == key,
                StockBalance.location_id == pos.id,
                StockBalance.on_hand > 0,
            )
        ).one()

    load(
        create_hu(max_weight_kg="5", tare_weight_kg="1"),
        first,
        8,
        "container_weight_exceeded",
    )
    load(create_hu(max_weight_kg="20"), first, 8, "container_weight_unknown")
    drum = create_hu(
        max_weight_kg="20", tare_weight_kg="1", mixing_policy="SINGLE_IDENTITY"
    )
    load(drum, first, 8)
    load(drum, other, 1, "EQUIPMENT_RULE_VIOLATION")
    origin, n = balance(drum, loc)
    assert n == 8
    target = create_hu(max_weight_kg="20", tare_weight_kg="1")
    cmd = dict(
        action="repack",
        hu_id=drum,
        to_hu_id=target,
        qty="3",
        identity_id=origin.id,
        command_ref=uniq("split"),
    )
    ref = uniq("recover")

    def submit(client):
        return client.post(
            "/v1/capabilities/CAP-WEB-016",
            headers=u,
            json=dict(command_ref=ref, payload=cmd),
        )

    assert submit(c).status_code == 200
    again = submit(http(db))
    assert again.status_code == 200 and again.json()["replayed"]
    part, n = balance(target, loc)
    assert n == 3 and part.lot_id == origin.lot_id and part.uom == origin.uom
    transfer = ok(
        c,
        u,
        "CAP-WEB-015",
        dict(
            order_no=uniq("tr"),
            warehouse_id=s["wh"].id,
            kind="internal",
            lines=[
                dict(
                    identity_id=part.id,
                    from_location_id=loc.id,
                    to_location_id=dest.id,
                    qty="3",
                )
            ],
        ),
    )
    tid = ok(c, u, "CAP-MV-003", dict(order_id=transfer["order_id"]))["task_id"]
    ok(c, u, "CAP-TASK-011", dict(task_id=tid))
    ok(
        c,
        u,
        "CAP-TASK-010",
        dict(task_id=tid, line_no=line_no_of(db, tid), to_location_id=dest.id),
    )
    ok(c, u, "CAP-MV-001", dict(task_id=tid))
    assert balance(target, dest)[1] == 3 and balance(drum, loc)[1] == 5
    assert db.get(HandlingUnit, target).status == "loading"
    carton = ok(
        c,
        u,
        "CAP-WEB-016",
        dict(**area, action="create", code=uniq("child"), hu_type="carton"),
    )["hu_id"]
    pallet = ok(
        c,
        u,
        "CAP-WEB-016",
        dict(**area, action="create", code=uniq("parent"), hu_type="pallet"),
    )["hu_id"]
    load(carton, a, 2)
    ok(
        c,
        u,
        "CAP-WEB-016",
        dict(
            action="nest", command_ref=uniq("nest"), hu_id=carton, parent_hu_id=pallet
        ),
    )
    db.expire_all()
    assert db.get(HandlingUnit, carton).parent_hu_id == pallet
    assert balance(carton, loc)[1] == 2
    amount(db, s, mid, 20, 0)
    amount(db, s, wrap, 5, 0)
    verify(db, s, 184, loc, 0)
    print(
        "二批包材 5 件，二批中间品 20 kg，分离 5+3、不同批 12。装托、原桶及流水均已核对",
        flush=True,
    )


if __name__ == "__main__":
    engine = create_engine(database())
    with Session(engine) as db:
        verify_and_move(db)
    engine.dispose()
