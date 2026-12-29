"""Multi-owner operations from opening to inter-warehouse delivery and returns."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from decimal import Decimal as D
from sqlalchemy import select, create_engine, func, text
from sqlalchemy.orm import Session
from factoryflow.domain.models import (
    Warehouse,
    Product,
    InventoryIdentity,
    Location,
    StockBalance,
)
from factoryflow.domain.masterdata import Owner, Zone, ReplenishmentRule
from factoryflow.domain.outbound import ShipmentLine, StagingBinding, OutboundLine
from factoryflow.domain.task import WarehouseTask
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import (
    scene,
    call,
    operator,
    uniq,
    http,
    approve_via_http,
)
from test_p00051_capability_http_matrix import PERMISSIONS
from test_p00051_http_outbound import _stage
from test_p0007_packing import open_box, pack, draft, ok
from test_p0007_document_review import inbound
from test_p0007_disposition import impact, APPLY
from test_p0007_receipt import arrive, accept
from test_p0007_putaway import claim, confirm, queue
from test_p0008_opening import setup, prepare, execute
from test_p0008_duty import duty_for, publish, send, ok as tick
from test_p0008_replenishment import proof, role
from test_p0008_waves import ok as wave
from p0008_plant import Desk, database


def total(db, s, num, res=0):
    with Session(db.get_bind()) as oracle:
        oracle.execute(
            text("set transaction isolation level repeatable read, read only")
        )
        assert not invariant_violations(oracle, warehouse_id=s["wh"].id)
        amounts = oracle.execute(
            select(func.sum(StockBalance.on_hand), func.sum(StockBalance.reserved))
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                InventoryIdentity.owner_id == s["ox"].id,
                InventoryIdentity.product_id == s["product"].id,
            )
        ).one()
        assert amounts == (num, res), (amounts, num, res)
        print("交易物料", s["ox"].code, num, res, flush=True)


def receive(db, s, c, u):
    other = s["ox"].code.startswith("OY")
    doc = ok(c, u, "CAP-IN-006", inbound(s, "30" if other else "100", dispatch=True))
    for parts in [(30,)] if other else [(4, 56), (40,)]:
        rid = arrive(c, u, s, doc["inbound_order_id"])
        for qty in parts:
            accept(c, u, rid, qty)
        if sum(parts) == 60:
            assert call(c, u, "CAP-WEB-011", dict(receipt_id=rid)).status_code == 422
            ok(c, u, "CAP-WEB-011", dict(receipt_id=rid, finish_batch=True))
        else:
            ok(c, u, "CAP-WEB-011", dict(receipt_id=rid))
        for d in queue(db, rid):
            tid = claim(c, u, s, [d])
            dest = s["bin2"] if d.qty == 4 else s["bin"]
            confirm(c, u, dict(s, bin=dest), tid, 1, d.qty)
            ok(c, u, "CAP-PA-005", dict(task_id=tid))
    return doc


def replenish(db, c, u, s, scope):
    source, target = s["bin"], s["bin2"]
    rule = ok(
        c,
        u,
        "CAP-IE-001",
        dict(
            scope,
            action="create_rule",
            product_id=s["product"].id,
            from_location_id=source.id,
            to_location_id=target.id,
            min_level="5",
            target_level="20",
            safety_stock="10",
            batch_qty="1",
            uom="EA",
        ),
    )["rule"]
    rule = db.get(ReplenishmentRule, rule["id"])
    for _ in range(2):
        ev = ok(c, u, "CAP-IE-001", dict(action="evaluate", rule_id=rule.id))[
            "evaluation"
        ]
        assert D(ev["suggested_qty"]) == 16, ev
    c, lead, h, query, plan, *_ = duty_for(db, s, rule, source, target)
    publish(c, lead, plan)
    payload = dict(**query, **tick(send(c, h, 3, query)))
    clients = [http(db), http(db)]
    gate = Barrier(2)

    def submit(cl):
        gate.wait(10)
        return send(cl, h, 4, payload)

    with ThreadPoolExecutor(2) as pool:
        attempts = list(pool.map(submit, clients))
    assert sorted(r.status_code for r in attempts) == [200, 409]
    (won,) = [tick(r) for r in attempts if r.status_code == 200]
    assert won["outcome"] == "dispatched"
    staff = role(db, s, "movement-posting")
    manifest = proof(c, staff, rule, won["evidence"]["task"]["task_id"])
    assert D(manifest["qty"]) == 16
    body = dict(payload=manifest, command_ref=uniq("move"))
    first = c.post("/v1/capabilities/CAP-IE-007", headers=staff, json=body)
    assert first.status_code == 200, first.text
    again = http(db).post("/v1/capabilities/CAP-IE-007", headers=staff, json=body)
    assert again.json()["replayed"] and first.json()["result"] == again.json()["result"]
    db.expire_all()
    for loc, n in [(source, 80), (target, 20)]:
        assert (
            db.scalar(
                select(func.sum(StockBalance.on_hand))
                .join(
                    InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id
                )
                .where(
                    StockBalance.location_id == loc.id,
                    InventoryIdentity.owner_id == s["ox"].id,
                    InventoryIdentity.product_id == s["product"].id,
                )
            )
            == n
        )


def test_distribution(db, scene):
    start_distribution(db, scene, prepare)


def start_distribution(db, scene, authorize):
    database()
    scene["bin"].pick_sequence = 200
    scene["bin2"].kind = "pickface"
    scene["bin2"].pick_sequence = 1
    shared = Product(sku=uniq("COMMON"), name="通用件", uom="EA")
    db.add(shared)
    db.commit()
    c, op, data = setup(db, scene)
    from datetime import timedelta
    from test_p0007_shelf_life import today

    data["rows"][0]["expiry"] = (today() + timedelta(days=7)).isoformat()
    plan, grant = authorize(db, scene, c, op, data)
    assert execute(c, op, plan, grant).status_code == 200
    s = dict(scene, product=shared)
    from test_p0008_route import route_data, change as configure

    u = operator(db, s)
    config = route_data(db, s)
    del config["putaway_zone"]
    response = configure(c, u, config)
    assert response.status_code == 200, response.text
    other = dict(
        s,
        ox=s["oy"],
        bin=Location(
            code=uniq("OTHER"),
            name="乙位",
            kind="bulk",
            zone_id=s["bin"].zone_id,
            warehouse_id=s["wh"].id,
        ),
    )
    db.add(other["bin"])
    db.commit()
    second = operator(db, other)
    receive(db, s, c, u)
    receive(db, other, c, second)
    total(db, s, 100)
    total(db, other, 30)
    scope = dict(warehouse_id=s["wh"].id, owner_id=s["ox"].id)
    replenish(db, c, u, s, scope)
    (loose,) = db.scalars(
        select(StockBalance.identity_id).filter_by(location_id=s["bin2"].id, on_hand=20)
    )
    pallet = ok(c, u, "CAP-WEB-016", dict(scope, action="create", code=uniq("PALLET")))[
        "hu_id"
    ]
    ok(
        c,
        u,
        "CAP-WEB-016",
        dict(
            action="load",
            hu_id=pallet,
            identity_id=loose,
            qty="20",
            location_id=s["bin2"].id,
            command_ref=uniq("load"),
        ),
    )
    stage = _stage(db, s)
    desk = Desk(
        db,
        c,
        s,
        rights={"copilot.use", "stock.read", "outbound.write", "outbound.read"},
    )
    order = desk.step(
        "建立二十件通用件出货需求",
        "CAP-OUT-001",
        dict(
            scope,
            order_no=uniq("SO"),
            staging_location_id=stage.id,
            lines=[dict(product_id=shared.id, qty="20")],
        ),
    )
    oid = order["order_id"]
    w = desk.step(
        "组织当天欠货波次",
        "CAP-OUT-014",
        dict(scope, action="create", wave_no=uniq("WAVE")),
    )["wave"]["id"]
    wave(c, u, "add_orders", w, order_ids=[oid])
    result = wave(c, u, "release", w, staging_location_id=stage.id)
    tid = result["released"][0]["task_id"]
    total(db, s, 100, 20)
    rows = db.get(WarehouseTask, tid).lines
    assert [(r.from_location_id, r.qty) for r in rows] == [(s["bin2"].id, 20)]
    ok(
        c,
        u,
        "CAP-TASK-008",
        dict(
            task_id=tid, assignee=c.get("/v1/auth/me", headers=u).json()["principal_id"]
        ),
    )
    ok(c, u, "CAP-OUT-004", dict(task_id=tid, line_no=1, qty="16"))
    ok(c, u, "CAP-OUT-004", dict(task_id=tid))
    (binding,) = db.scalars(
        select(StagingBinding)
        .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
        .where(OutboundLine.order_id == oid)
    )
    assert not binding.hu_id and binding.pick_command_id
    assert (
        db.scalar(
            select(StockBalance.on_hand)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                InventoryIdentity.hu_id == pallet,
                StockBalance.location_id == s["bin2"].id,
            )
        )
        == 4
    )
    code, _ = open_box(db, s, c, u)
    key = "CAP-OUT-012"
    packed = ok(c, u, key, pack(code, oid, binding.id, 16))
    loose = ok(c, u, key, pack(code, oid, packed["binding_id"], 16, unload=True))
    packed = ok(c, u, key, pack(code, oid, loose["binding_id"], 16))
    ok(c, u, key, dict(action="seal", code=code))
    sid = ok(c, u, "CAP-WEB-010", draft(oid, packed["binding_id"], 16))["shipment_id"]
    ok(c, u, key, dict(action="link_shipment", code=code, shipment_id=sid))
    assert call(c, second, "CAP-OUT-005", dict(shipment_id=sid)).status_code == 404
    ok(c, u, "CAP-OUT-005", dict(shipment_id=sid))
    assert ok(c, u, APPLY, impact(c, u, oid))["state"] == "closed"
    total(db, s, 84)
    total(db, other, 30)


def transfer(db, s, c, u, identity):
    from test_p00055_cross_warehouse import operator_in, line_no_of, on_hand

    source = s["wh"]
    second = Warehouse(code=uniq("W2"), name="二仓")
    db.add(second)
    db.flush()
    extra = []
    for wh, kind in ((source, "in_transit"), (second, "bulk")):
        zone = Zone(warehouse_id=wh.id, code=uniq("Z"), name=kind, kind=kind)
        db.add(zone)
        db.flush()
        loc = Location(
            code=uniq("L"), name=kind, warehouse_id=wh.id, zone_id=zone.id, kind=kind
        )
        db.add(loc)
        extra.append(loc)
    db.commit()
    transit, dest = extra
    both = operator_in(
        db,
        warehouses=[source, second],
        owners=[s["ox"].id],
        permissions=PERMISSIONS,
    )
    data = dict(
        order_no=uniq("TR"),
        warehouse_id=source.id,
        kind="cross_warehouse",
        to_warehouse_id=second.id,
        lines=[
            dict(
                identity_id=identity,
                from_location_id=s["bin"].id,
                to_location_id=dest.id,
                qty="10",
            )
        ],
    )
    assert call(c, u, "CAP-WEB-015", data).status_code == 404
    order = ok(c, both, "CAP-WEB-015", data)["order_id"]
    tid = ok(c, both, "CAP-MV-003", dict(order_id=order))["task_id"]
    ok(c, both, "CAP-TASK-011", dict(task_id=tid))
    key = dict(order_id=order, task_id=tid, line_no=line_no_of(db, tid))

    def snapshot():
        db.expire_all()
        return tuple(on_hand(db, identity, loc.id) for loc in (s["bin"], transit, dest))

    assert snapshot() == (70, 10, 0)
    ok(
        c,
        both,
        "CAP-IE-005",
        dict(key, warehouse_id=second.id, action="receive", qty="4"),
    )
    ok(c, both, "CAP-MV-001", dict(task_id=tid))
    assert snapshot() == (70, 6, 4)
    back = dict(
        key,
        warehouse_id=source.id,
        action="return_remaining",
        qty="6",
        source_code=s["bin"].code,
        reason="未到余量原车返源",
    )
    assert call(c, u, "CAP-IE-005", back).status_code == 404
    ok(c, both, "CAP-IE-005", back)
    assert snapshot() == (76, 0, 4)
    total(db, s, 84)
    assert not invariant_violations(db, warehouse_id=second.id)


def reverse(db, s, c, u):
    from test_p0007_reverse import (
        READ,
        END,
        DO,
        QA,
        filters,
        receipt,
        request,
        step,
        vendor,
    )

    (line,) = db.scalars(select(ShipmentLine))
    qa = operator(db, s, permissions={"return.quality", "return.read"})
    payload = request(s, line.shipment_id, line.id, qty="3")
    order = ok(c, u, "CAP-RET-001", payload)
    key = dict(order_id=order["return_order_id"])
    total(db, s, 84)
    ok(c, u, "CAP-RET-003", receipt(s, key["order_id"], 3))
    intake = ok(c, qa, READ, key)["events"][-1]
    for cmd in ("pass", "release"):
        ok(c, qa, QA, step(c, qa, key, cmd, intake_id=intake["id"]))
    ok(c, u, END, step(c, u, key, "close"))
    total(db, s, 87)
    source = next(
        r
        for r in ok(c, u, READ, filters(s, "receipt"))["rows"]
        if r["location_id"] == s["bin"].id and D(r["remaining"]) >= 2
    )
    data = vendor(s, source, 2)
    grant, _ = approve_via_http(db, c, s, u, "CAP-RET-002", data)
    res = call(c, u, "CAP-RET-002", data, approval=grant)
    assert res.status_code == 200, res.text
    key = dict(document_id=res.json()["result"]["document_id"])
    for cmd in ("reserve", "pick", "ship"):
        ok(c, u, DO, step(c, u, key, cmd, line_no=1, qty="2"))
        total(db, s, 85 if cmd == "ship" else 87, 0 if cmd == "ship" else 2)
    ok(c, u, DO, step(c, u, key, "close"))


def loss(db, s, c, u, identity, verify=None):
    from test_p0007_incidents import WRITE, DECIDE, SCRAP, step, detail

    data = dict(
        action="report",
        reference=uniq("DAMAGE"),
        stage="storage",
        category="damage",
        location_id=s["bin"].id,
        identity_id=identity,
        owner_id=s["ox"].id,
        warehouse_id=s["wh"].id,
        qty="1",
        note="包装破损",
        evidence=uniq("PHOTO"),
    )
    row = ok(c, u, WRITE, data)
    row = ok(c, u, WRITE, step(row, "investigate"))
    lead = operator(
        db, s, permissions={"incident.decide", "incident.read", "stock.read"}
    )
    row = ok(c, lead, DECIDE, step(row, "scrap"))
    verify(0) if verify else total(db, s, 85)
    proof = detail(c, u, row)["scrap"]
    grant, _ = approve_via_http(db, c, s, u, SCRAP, proof)
    assert call(c, u, SCRAP, proof, approval=grant).status_code == 200
    actual = ok(c, u, WRITE, step(detail(c, u, row), "dispose"))
    assert ok(c, u, WRITE, step(actual, "close"))["state"] == "closed"
    verify(1) if verify else total(db, s, 84)


def count_short(db, s, c, u):
    from test_p0007_counting_closure import (
        _open,
        _staff,
        _record,
        _variance_of,
        _approve_and_post,
        _review,
        _close,
        COUNTER_PERMS,
        REVIEWER_PERMS,
    )

    counter, person = _staff(db, s, "blind", COUNTER_PERMS)
    supervisor, _ = _staff(db, s, "review", REVIEWER_PERMS)
    loc = s["bin2"].id
    items = list(
        db.scalars(
            select(StockBalance).where(
                StockBalance.location_id == loc, StockBalance.on_hand > 0
            )
        )
    )
    assert sum(row.on_hand for row in items) == 7
    items.sort(key=lambda r: -r.on_hand)
    assert len(items) == 2 and db.get(InventoryIdentity, items[0].identity_id).hu_id
    plan = _open(c, u, s, scope_kind="locations", locations=[loc])["plan_id"]
    ok(c, u, "CAP-CNT-014", dict(plan_id=plan, assignee=person))
    ok(c, counter, "CAP-CNT-015", dict(plan_id=plan))
    pending = call(c, u, "CAP-CNT-011", dict(plan_id=plan, close=True, reason="未实盘"))
    assert pending.status_code == 422 and "pending item" in pending.text
    for i, row in enumerate(items):
        observed = row.on_hand - int(i == 0)
        key = row.identity_id
        _record(c, counter, plan, loc, key, observed)
        if not i:
            _record(c, counter, plan, loc, key, observed, recount=True)
        variance = _variance_of(db, plan, key)
        assert variance.delta == -int(i == 0)
        _review(c, supervisor, variance.id, reason="复盘实数", evidence=uniq("CHK"))
        if not i:
            _approve_and_post(db, c, s, u, variance.id)
    _close(c, u, plan)
    total(db, s, 83)


def ageing(db, s, c, u):
    from datetime import datetime, timezone, timedelta
    from test_p0007_counting_closure import _staff
    from test_p0007_alerts import READ, CONFIG, SCAN, HANDLE, RIGHTS
    from test_p0007_remaining import allocate, reserve
    from test_p0007_supply import facts

    scope = dict(warehouse_id=s["wh"].id, owner_id=s["ox"].id)
    lead, _ = _staff(db, s, "ops", RIGHTS | {"outbound.read"})
    _, old = _staff(db, s, "first", {"alert.read", "alert.handle", "outbound.read"})
    staff, new = _staff(
        db, s, "second", {"alert.read", "alert.handle", "outbound.read"}
    )
    exp = ok(c, lead, READ, dict(scope, kind="expiry", threshold="10", action="live"))
    assert len(exp["rows"]) == 1, exp
    due = datetime.now(timezone.utc) - timedelta(days=5)
    stage = db.scalar(select(Location).filter_by(kind="staging"))
    doc = ok(
        c,
        u,
        "CAP-OUT-001",
        dict(
            scope,
            order_no=uniq("OVERDUE"),
            promised_at=due.isoformat(),
            staging_location_id=stage.id,
            lines=[dict(product_id=s["product"].id, qty="1")],
        ),
    )
    oid = doc["order_id"]
    allocate(c, u, oid)
    reserve(c, u, oid)
    total(db, s, 83, 1)
    before = facts(db)
    area = dict(scope, kind="late")

    def person(name):
        people = ok(c, lead, READ, dict(area, action="people", search=name))
        (found,) = people["rows"]
        return found["id"]

    setup = dict(
        area,
        action="preview",
        threshold="72",
        version=0,
        severity="high",
        enabled=True,
        recipient=person(old),
    )
    preview = ok(c, lead, READ, setup)
    assert preview["matches"] == 1
    ok(
        c,
        lead,
        CONFIG,
        dict(setup, action="publish", digest=preview["digest"], note="检查积压"),
    )
    for created in (1, 0):
        assert (
            ok(c, lead, SCAN, dict(area, action="scan", version=1))["created"]
            == created
        )
        c = http(db)
    (row,) = ok(c, lead, READ, dict(area, action="inbox"))["rows"]
    assert row["assignee"] == old
    key = dict(area, alert_id=row["id"])
    ok(
        c,
        lead,
        CONFIG,
        dict(key, action="assign", version=1, recipient=person(new), note="换班接管"),
    )
    ok(
        c,
        staff,
        HANDLE,
        dict(key, action="handle", version=2, note="客户确认撤单，待经办"),
    )
    verify = dict(key, action="verify", version=3, note="复查未发")
    assert call(c, lead, HANDLE, verify).status_code == 409
    assert before == facts(db)
    ok(c, u, "CAP-OUT-008", dict(order_id=oid, reason="客户已确认撤销"))
    assert ok(c, lead, HANDLE, verify)["state"] == "resolved"
    total(db, s, 83)


def resume(db):
    (wh,) = db.scalars(select(Warehouse))
    (owner,) = db.scalars(select(Owner).where(Owner.code.like("OX%")))
    (other,) = db.scalars(select(Owner).where(Owner.code.like("OY%")))
    (product,) = db.scalars(select(Product).where(Product.sku.like("COMMON%")))
    (rule,) = db.scalars(select(ReplenishmentRule))
    s = dict(
        wh=wh,
        ox=owner,
        oy=other,
        product=product,
        bin=db.get(Location, rule.from_location_id),
        bin2=db.get(Location, rule.to_location_id),
    )
    c, u = http(db), operator(db, s)
    (identity,) = db.scalars(
        select(StockBalance.identity_id).where(
            StockBalance.location_id == s["bin"].id,
            StockBalance.product_id == product.id,
            StockBalance.on_hand > 0,
        )
    )
    transfer(db, s, c, u, identity)
    reverse(db, s, c, u)
    loss(db, s, c, u, identity)
    count_short(db, s, c, u)
    ageing(db, s, c, u)
    total(db, dict(s, ox=other), 30)


if __name__ == "__main__":
    engine = create_engine(database())
    with Session(engine) as db:
        resume(db)
    engine.dispose()
