"""综合仓恢复后继续越库，余料直接用于组套和贴标，再凭原批拆回。"""

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.domain.models import Location, Product, StockBalance, Warehouse
from factoryflow.domain.masterdata import Owner, ReplenishmentRule
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import http, operator, uniq
from test_p0007_receipt import accept, start, ok
from test_p0008_crossdock import test_six_for_despatch_four_for_storage as dispatch
from test_p0008_kitting import approve, balances, done, reverse
import test_p0008_vas as work
from p0008_discrete import put
from p0008_plant import database


def shift(db):
    (rule,) = db.scalars(select(ReplenishmentRule))
    origin = db.get(Location, rule.from_location_id)
    target = db.get(Location, rule.to_location_id)
    wh = db.get(Warehouse, origin.warehouse_id)
    (owner,) = db.scalars(select(Owner).where(Owner.code.like("OX%")))
    (dock,) = db.scalars(select(Location).filter_by(warehouse_id=wh.id, kind="dock"))
    scene = dict(wh=wh, ox=owner, bin=origin, bin2=target, dock=dock)
    c = http(db)
    user = operator(db, scene)

    def before():
        db.expire_all()
        return set(
            db.execute(
                select(
                    StockBalance.id,
                    StockBalance.on_hand,
                    StockBalance.held,
                    StockBalance.reserved,
                )
            )
        )

    existing = before()
    assert existing and not invariant_violations(db)

    def material(name, batch=False):
        row = ok(
            c,
            user,
            "CAP-MD-013",
            dict(
                action="create",
                sku=uniq("XD"),
                name=name,
                uom="EA",
                owner_id=owner.id,
                batch_tracked=batch,
            ),
        )
        return db.get(Product, row["product"]["id"])

    base = material("通用零件")
    cover = material("配套防尘盖")
    kit = material("带盖零件套", True)
    scene["product"] = base
    dispatch(db, scene)
    print("越库直发 6，实存 4", flush=True)
    other = dict(scene, product=cover)
    client, receiver, _, receipt = start(db, other)
    accept(client, receiver, receipt, 10)
    put(db, client, receiver, other, receipt)

    def row(p, slot, n):
        return dict(
            sku=p.sku,
            uom=p.uom,
            version=p.version,
            qty=str(n),
            location_id=slot.id,
            location=slot.code,
        )

    def identity(p, slot):
        (key,) = db.scalars(
            select(StockBalance.identity_id)
            .filter_by(product_id=p.id, location_id=slot.id)
            .where(StockBalance.on_hand > 0)
        )
        return key

    scope = dict(warehouse_id=wh.id, owner_id=owner.id)
    plan = dict(
        scope,
        action="assemble",
        basis="随货防尘组件",
        kit=dict(row(kit, target, 4), lot=uniq("LOT"), product_id=kit.id),
        components=[
            dict(row(p, origin, 4), identity_id=identity(p, origin), lot="", loss="0")
            for p in [base, cover]
        ],
    )
    assert balances(db, plan) == [4, 10, 0]
    assembler = operator(
        db,
        scene,
        permissions=["kit.execute", "masterdata.read", "stock.read", "approval.read"],
    )
    posting = done(c, assembler, plan, approve(db, c, scene, assembler, plan))
    assert balances(db, plan) == [0, 6, 4]
    print("4 套均有批次和来源", flush=True)
    planner = operator(db, scene, permissions=work.vas.BOOK)
    worker = operator(db, scene, permissions=work.vas.PACK)
    job = dict(
        scope,
        action="book",
        number=uniq("TAG"),
        operation="label",
        instruction="逐套核实批次并贴标",
        location_id=target.id,
        rows=[dict(identity_id=identity(kit, target), qty="4")],
    )
    booked = work.ok(c, planner, job)
    claimed = work.ok(c, worker, work.command(job, booked, "claim"))
    evidence = work.finish(job, claimed)
    assert work.send(c, worker, dict(evidence, label="错标")).status_code == 409
    ref = uniq("scan")
    assert work.ok(c, worker, evidence, ref)["state"] == "closed"
    assert work.send(c, worker, evidence, ref).json()["replayed"]
    assert balances(db, plan) == [0, 6, 4]
    undo = reverse(plan, posting, 1)
    done(c, assembler, undo, approve(db, c, scene, assembler, undo))
    assert balances(db, plan) == [3, 10, 0]
    assert existing <= before()
    assert not invariant_violations(db)
    print("贴标核实 4，再拆回 3+4，损耗 1，原库存、冻结与预占未改", flush=True)


if __name__ == "__main__":
    if not __debug__ or not database().endswith("_restored"):
        raise SystemExit("仅限已恢复的隔离工厂，必须启用断言")
    with Session(create_engine(database())) as session:
        shift(session)
