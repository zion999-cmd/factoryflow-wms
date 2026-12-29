"""Discrete manufacturing acceptance. Keep both stock and working orders across shifts."""

from decimal import Decimal as D
from copy import deepcopy
from sqlalchemy import select, func, create_engine
from sqlalchemy.orm import Session
from factoryflow.domain.models import (
    StockBalance,
    Product,
    Warehouse,
    Location,
    InventoryIdentity,
)
from factoryflow.domain.masterdata import Owner
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import scene, operator, call, uniq, http
from test_p0007_demand_authority import (
    channel,
    register,
    entry,
    send,
    handle,
    orders,
    detail,
)
from test_p0007_production import WRITE, ok, create
from test_p0007_production_execution import Run, VIEW, EXEC, CLAIM, ANALYSE
from test_p0007_production_settlement import change, CHECK
from test_p0007_production_notice import start, finished
from test_p0007_supply import facts
from test_p0007_document_review import inbound
from test_p0007_receipt import accept, arrive
from test_p0007_putaway import queue, claim, confirm
from test_p0008_opening import setup, prepare, execute, ledger, PREVIEW
from p0008_plant import Desk, database


def amount(db, site, p, *target):
    db.expire_all()
    with Session(db.get_bind()) as check:
        assert not invariant_violations(check, warehouse_id=site["wh"].id)
        row = check.execute(
            select(
                func.sum(StockBalance.on_hand), func.sum(StockBalance.reserved)
            ).filter_by(product_id=p.id)
        ).one()
        assert tuple(row) == target, (p.sku, row, target)
    print(p.sku, *target, flush=True)


def put(db, c, u, scene, receipt):
    ok(c, u, "CAP-WEB-011", dict(receipt_id=receipt))
    for demand in queue(db, receipt):
        t = claim(c, u, scene, [demand])
        confirm(c, u, scene, t, 1, demand.qty)
        ok(c, u, "CAP-PA-005", dict(task_id=t))


def init(db, site, authorize=prepare):
    c, op, data = setup(db, site)
    x = site["product"]
    y, z = [
        Product(
            sku=uniq(s),
            name=s,
            owner_id=site["ox"].id,
            uom="EA",
            serial_controlled=s == "Y",
        )
        for s in ("Y", "Z")
    ]
    db.add_all([y, z])
    db.commit()
    u = operator(db, site)
    pre = uniq("unshipped")
    ok(
        c,
        u,
        "CAP-OUT-001",
        dict(
            order_no=pre,
            warehouse_id=site["wh"].id,
            owner_id=site["ox"].id,
            lines=[dict(product_id=x.id, qty="2")],
        ),
    )
    row = data["rows"][0]
    row.update(lot="", expiry="", held="0", freeze_ref="", reason="", responsible="")
    for n, p, qty in [(2, y, "1"), (3, y, "1"), (4, z, "8")]:
        data["rows"].append(
            dict(
                row,
                line=str(n),
                sku=p.sku,
                serial=uniq("SN") if p == y else "",
                qty=qty,
            )
        )
    row.update(order_no=pre, order_line="1", reserved="2")
    data["controls"][0].update(held="0", reserved="2")
    data["controls"].extend(
        dict(sku=p.sku, uom="EA", held="0", reserved="0", qty=q)
        for p, q in ((y, "2"), (z, "8"))
    )
    bad = deepcopy(data)
    bad["rows"][1]["serial"] = bad["rows"][2]["serial"]
    assert call(c, op, PREVIEW, bad).status_code == 422 and not ledger(db, data)
    plan, grant = authorize(db, site, c, op, data)
    assert execute(c, op, plan, grant).status_code == 200
    amount(db, site, x, 12, 2)
    amount(db, site, y, 2, 0)
    amount(db, site, z, 8, 0)
    return c, u, x, y, z


def run(c, u, site, job):
    r = Run.__new__(Run)
    r.client, r.auth = c, u
    r.key = dict(order_id=job.id, version=job.version)
    r.origin, r.target = site["bin"], site["bin2"]
    return r


def test_discrete(db, scene):
    start_discrete(db, scene, prepare)


def start_discrete(db, scene, authorize):
    database()
    c, u, x, y, z = init(db, scene, authorize)
    erp, mes = [channel(db, scene, c, u, name) for name in ("ERP", "MES")]
    for link, role in ((erp, "authority"), (mes, "reference")):
        msg = link[4]
        msg["data"]["destination"] = scene["bin2"].code
        msg["data"]["lines"][0]["required_qty"] = "12"
        msg["data"]["lines"].append(
            dict(line_ref="0002", material=y.sku, unit="EA", required_qty="2")
        )
        register(link, entry(msg, role=role))
    from test_p0007_integration import later

    unlinked = dict(
        mes[4], message_id="unnamed", external_ref="unmapped", idempotency_key="no-link"
    )
    before = facts(db)
    send(mes, unlinked)
    assert handle(mes, unlinked)["state"] == "waiting"
    assert facts(db) == before and not orders(db, scene)
    assert detail(mes, unlinked)["reason"] == "DEMAND_UNVERIFIED"
    for link in (mes, erp):
        msg = link[4]
        assert not send(link, msg)["duplicate"] and send(link, msg)["duplicate"]
        assert handle(link, msg)["state"] == ("executed" if link is erp else "rejected")
    assert detail(mes, mes[4])["reason"] == "DEMAND_REFERENCE"
    cancel = later(mes[4], 2, action="cancel", data={"reason": "转发旧版撤单"})
    send(mes, cancel)
    assert handle(mes, cancel)["state"] == "rejected"
    (job,) = orders(db, scene)
    alt = channel(db, scene, c, u, "OPS")
    from test_p0007_demand_authority import change as revise

    msg = alt[4]
    register(alt, entry(msg, demand="ALT-01"))
    before = facts(db)
    future = revise(alt)
    send(alt, future)
    assert handle(alt, future)["state"] == "waiting"
    send(alt, msg)
    assert handle(alt, msg)["state"] == "executed"
    assert handle(alt, future, 2)["state"] == "executed"
    original, second = orders(db, scene)
    assert original.id == job.id and (second.version, second.lines[0].qty) == (2, 3)
    stop = later(msg, 3, action="cancel", data=dict(reason="另单撤销"))
    send(alt, stop)
    assert handle(alt, stop)["state"] == "executed"
    assert (orders(db, scene)[1].state, second.version) == ("cancelled", 3)
    assert before == facts(db)
    desk = Desk(db, c, scene)
    r = run(c, u, scene, job)
    issued = desk.step(
        "下达唯一已核对来源的制造工单", WRITE, dict(r.key, action="release")
    )
    r.key["version"] = issued["version"]
    before = facts(db)
    state = r.invoke(ANALYSE)
    assert {m["sku"]: D(m["gap"]) for m in state["rows"]} == {x.sku: 2, y.sku: 0}, state
    assert before == facts(db)
    r.invoke(CLAIM, action="reserve")
    amount(db, scene, x, 12, 12)
    amount(db, scene, y, 2, 2)
    doc = ok(c, u, "CAP-IN-006", inbound(scene, qty="2", dispatch=True))
    receipt = arrive(c, u, scene, doc["inbound_order_id"])
    amount(db, scene, x, 12, 12)
    accept(c, u, receipt, 2)
    put(db, c, u, scene, receipt)
    r.invoke(CLAIM, action="reserve")
    assert r.invoke(ANALYSE)["ready"]
    amount(db, scene, x, 14, 14)
    print("双源一个有效工单，X 补 2 后齐套", flush=True)


def feed(r, pos, qty, desk=None):
    serial = dict(serial=pos["serial"]) if pos["serial"] else {}
    if desk:
        data = dict(
            r.key,
            action="prepare",
            qty=str(qty),
            event_no=uniq("prep"),
            piece_id=pos["piece_id"],
            **serial,
        )
        prepared = desk.step("依据原工单占用安排备料，等待线边签收", EXEC, data)
        r.key["version"] = prepared["version"]
    else:
        prepared = r.step("prepare", qty, piece_id=pos["piece_id"], **serial)
    task = dict(task_id=prepared["task_id"], **serial)
    if serial:
        r.reject(
            "deliver",
            1,
            destination=r.target.code,
            task_id=task["task_id"],
            serial="错误串号",
        )
    r.step("deliver", qty, destination=r.target.code, **task)
    r.step("handover", qty, **task)
    return task


def packed_dispatch(db, c, u, site, stage, q):
    from test_p0007_remaining import demand, allocate, reserve, task
    from test_p0007_packing import open_box, pack, draft, StagingBinding, OutboundLine
    from factoryflow.domain.outbound import ShipmentLine

    oid = demand(c, u, site, stage, [q])
    allocate(c, u, oid)
    reserve(c, u, oid)
    tid = task(c, u, oid, stage)
    ok(
        c,
        u,
        "CAP-TASK-008",
        dict(
            task_id=tid, assignee=c.get("/v1/auth/me", headers=u).json()["principal_id"]
        ),
    )
    ok(c, u, "CAP-OUT-004", dict(task_id=tid, line_no=1))
    ok(c, u, "CAP-OUT-004", dict(task_id=tid))
    (binding,) = db.scalars(
        select(StagingBinding)
        .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
        .where(OutboundLine.order_id == oid)
    )
    box, _ = open_box(db, site, c, u)
    packed = ok(c, u, "CAP-OUT-012", pack(box, oid, binding.id, q))
    ok(c, u, "CAP-OUT-012", dict(action="seal", code=box))
    sid = ok(c, u, "CAP-WEB-010", draft(oid, packed["binding_id"], q))["shipment_id"]
    ok(c, u, "CAP-OUT-012", dict(action="link_shipment", code=box, shipment_id=sid))
    ok(c, u, "CAP-OUT-005", dict(shipment_id=sid))
    (line,) = db.scalars(select(ShipmentLine).filter_by(shipment_id=sid))
    return sid, line.id


def resume(db):
    (wh,) = db.scalars(select(Warehouse))
    (owner,) = db.scalars(select(Owner).where(Owner.code.like("OX%")))
    job, withdrawn = orders(db, {"wh": wh})
    assert withdrawn.state == "cancelled" and withdrawn.version == 3
    place = db.get(Location, job.location_id)
    (origin,) = db.scalars(
        select(Location).where(Location.kind == "bulk", Location.id != place.id)
    )
    (dock,) = db.scalars(select(Location).filter_by(kind="dock"))
    x, y, z = db.scalars(
        select(Product).filter_by(owner_id=owner.id).order_by(Product.id)
    )
    site = dict(wh=wh, ox=owner, bin=origin, bin2=place, dock=dock, product=x)
    c, u = http(db), operator(db, site)
    r = run(c, u, site, job)
    desk = Desk(db, c, site)
    assert r.invoke(ANALYSE)["ready"]
    todo = r.invoke(VIEW)["positions"]
    need = {x.sku: D(10), y.sku: D(1)}
    for i, p in enumerate(todo):
        qty = D(p["qty"])
        key = p["sku"]
        task = feed(r, p, qty, desk if i == 0 else None)
        used = min(need[key], qty)
        if used:
            r.step("consume", used, **task)
            need[key] -= used
        if left := qty - used:
            r.step(
                "return", left, destination=p["from_location"], note="余件核实", **task
            )
    assert not any(need.values())
    from test_p00051_http_outbound import _stage

    stage = _stage(db, site)
    for kind in ("半成品", "成品"):
        master = ok(
            c,
            u,
            "CAP-MD-013",
            dict(
                action="create",
                batch_tracked=True,
                sku=uniq("FG"),
                name=kind,
                uom="EA",
                owner_id=owner.id,
            ),
        )
        fg = db.get(Product, master["product"]["id"])
        lot = uniq("batch")
        ok(c, u, "CAP-MD-011", dict(action="create_lot", product_id=fg.id, code=lot))
        receipt = start(r, site, **finished(fg))
        amount(db, site, fg, None, None)
        for q in ("2", "3"):
            ok(
                c,
                u,
                "CAP-IN-008",
                dict(
                    receipt_id=receipt,
                    line_no=1,
                    qty=q,
                    command_ref=uniq("RC"),
                    lot_code=lot,
                ),
            )
        put(db, c, u, site, receipt)
        amount(db, site, fg, 5, 0)
        if kind == "成品":
            for q in (2, 3):
                packed_dispatch(db, c, u, dict(site, product=fg), stage, q)
                amount(db, site, fg, 3 if q == 2 else 0, 0)
    change(r, "stop")
    assert change(r, "close")["state"] == "closed"
    amount(db, site, x, 4, 2)
    amount(db, site, y, 1, 0)
    (sn,) = db.scalars(
        select(InventoryIdentity.serial_id)
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .where(InventoryIdentity.product_id == y.id, StockBalance.on_hand > 0)
    )
    assert sn is not None
    data = create(site, custody="mes", lines=[dict(product_id=z.id, uom="EA", qty="6")])
    opened = desk.step(
        "建立制造接管工单，供料六件，交接后由制造方核实实耗", WRITE, data
    )
    r.key = dict(order_id=opened["id"], version=opened["version"])
    r.invoke(WRITE, action="release")
    r.invoke(CLAIM, action="reserve")
    task = feed(r, r.invoke(VIEW)["positions"][0], 6)
    amount(db, site, z, 2, 0)
    change(r, "stop")
    r.step("consume", 4, **task)
    amount(db, site, z, 2, 0)
    assert not r.invoke(CHECK)["allowed"]
    receipt = start(r, site, kind="unused", reference=uniq("RT"), qty="2", **task)
    r.reject("consume", 1, **task)
    ok(
        c,
        u,
        "CAP-IN-008",
        dict(
            receipt_id=receipt,
            line_no=1,
            qty="2",
            command_ref=uniq("RCV"),
            quality_status="QUARANTINE",
        ),
    )
    (pending,) = queue(db, receipt)
    from factoryflow.services.inventory_service import available

    assert (
        available(
            db, location_id=pending.location_id, identity_id=pending.identity_id
        ).allocatable
        == 0
    )
    ok(
        c,
        u,
        "CAP-RET-005",
        dict(
            identity_id=pending.identity_id,
            location_id=pending.location_id,
            approve=True,
            qty="1",
            command_ref=uniq("QA"),
            reason="余件合格",
        ),
    )
    ok(
        c,
        u,
        "CAP-RET-005",
        dict(
            identity_id=pending.identity_id,
            location_id=pending.location_id,
            approve=False,
            qty="1",
            command_ref=uniq("QA"),
            reason="实物破裂，不可投线",
        ),
    )
    put(db, c, u, site, receipt)
    assert change(r, "close")["state"] == "closed"
    amount(db, site, z, 4, 0)
    last = r.invoke(CHECK)["history"][-1]["lines"][0]
    assert [D(last[k]) for k in ("issued", "consumed", "returned")] == [6, 4, 2]
    (blocked,) = db.scalars(
        select(StockBalance)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(
            StockBalance.product_id == z.id,
            InventoryIdentity.quality_status == "BLOCKED",
            StockBalance.on_hand == 1,
        )
    )
    assert (
        available(
            db, location_id=blocked.location_id, identity_id=blocked.identity_id
        ).allocatable
        == 0
    )
    from p0008_distribution import loss

    loss(
        db,
        dict(site, bin=db.get(Location, blocked.location_id)),
        c,
        u,
        blocked.identity_id,
        verify=lambda diff: amount(db, site, z, 4 - diff, 0),
    )
    assert r.invoke(CHECK)["history"][-1]["lines"][0] == last
    print("复工后 X4 占用2，Y1 保留串号，Z4 核损1 余3，制造接管余量零", flush=True)


if __name__ == "__main__":
    engine = create_engine(database())
    with Session(engine) as db:
        resume(db)
    engine.dispose()
