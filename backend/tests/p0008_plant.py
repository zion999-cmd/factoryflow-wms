"""V1 continuous synthetic operations, opt-in only. Seed with pytest; resume without pytest schema reset."""

from decimal import Decimal as D
import os
from pathlib import Path
from copy import deepcopy
import json
import subprocess
import socket
import threading
from contextlib import contextmanager

from sqlalchemy import select, func, text, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from factoryflow.testing import assert_safe_test_database
from factoryflow.domain.models import (
    StockLedger,
    StockBalance,
    InventoryIdentity,
    Location,
    Product,
    Warehouse,
)
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Uom, Owner
from factoryflow.domain.production import ProductionOrder, ProductionEvent
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import (
    scene,
    call,
    http,
    uniq,
)
from test_p00051_third_review import _delegated_agent
from test_p0007_counting_closure import _staff
from test_p0007_production_execution import Run, WRITE, VIEW, CLAIM, EXEC
from test_p0007_production_settlement import change
from test_p0007_production import create
from test_p0008_opening import setup, container, prepare, execute, ok, ledger, PREVIEW
from test_p00065_runtime import ROOT


def database():
    url = os.environ["FFWMS_TEST_DATABASE_URL"]
    assert os.environ["FFWMS_DATABASE_URL"] == url
    name = assert_safe_test_database(make_url(url).database)
    local = (name == "factoryflow_test" and make_url(url).username == "ff_test"
             and make_url(url).port == 55680 and os.getenv("FFWMS_LOCAL_INSTANCE"))
    assert local or name.startswith("factoryflow_test_v1_plant")
    assert make_url(url).host == "127.0.0.1"
    return url


def verify(db, site, expected, location, reserved):
    db.expire_all()
    with Session(db.get_bind()) as oracle:
        oracle.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        assert not invariant_violations(oracle, warehouse_id=site["wh"].id)
        assert not oracle.execute(
            text("""
        with actual as (select location_id,identity_id,sum(qty_change) n from stock_ledger group by 1,2)
        select 1 from actual full join stock_balance using(location_id,identity_id)
        where coalesce(n,0) <> coalesce(on_hand,0) limit 1""")
        ).first()
        assert not oracle.execute(
            text("""select i.hu_id from stock_balance b join inventory_identity i on i.id=b.identity_id
        join handling_unit h on h.id=i.hu_id where b.on_hand>0 group by i.hu_id,h.location_id
        having count(distinct b.location_id)>1 or max(b.location_id) is distinct from h.location_id""")
        ).first()
        hu = site["hu"]
        buckets = list(
            oracle.execute(
                select(StockBalance, InventoryIdentity)
                .join(
                    InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id
                )
                .where(InventoryIdentity.hu_id == hu.id, StockBalance.on_hand > 0)
            )
        )
        assert len(buckets) == 1
        b, i = buckets[0]
        assert (
            b.location_id,
            b.on_hand,
            b.reserved,
            i.owner_id,
            i.product_id,
            i.uom,
        ) == (location.id, expected, reserved, site["ox"].id, site["product"].id, "KG")
        assert i.lot_id == site["lot"]
        total = oracle.scalar(
            select(func.sum(StockLedger.qty_change)).filter_by(identity_id=i.id)
        )
        assert total == expected
        assert (
            oracle.scalar(
                select(func.sum(StockBalance.held)).filter_by(product_id=i.product_id)
            )
            == 2
        )
        print(
            "原桶",
            hu.code,
            location.code,
            str(total),
            "预占",
            str(b.reserved),
            flush=True,
        )


@contextmanager
def endpoint(c):
    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(c.app, log_level="error", access_log=False)
        )
        t = threading.Thread(
            target=server.run, kwargs=dict(sockets=[sock]), daemon=True
        )
        t.start()
        try:
            from time import monotonic

            end = monotonic() + 10
            while not server.started:
                assert monotonic() < end and t.is_alive()
                threading.Event().wait(0.05)
            yield "http://127.0.0.1:" + str(port)
        finally:
            server.should_exit = True
            t.join(12)
            assert not t.is_alive()


class Desk:
    def __init__(self, db, c, site, *, rights=None):
        self.client = c
        perms = rights or {
            "production.write",
            "production.read",
            "task.write",
            "task.read",
            "task.execute",
            "task.post",
            "stock.read",
            "outbound.read",
            "copilot.use",
        }
        self.manager, self.name = _staff(db, site, "plan", perms)
        self.agent = None
        if os.getenv("FFWMS_PLANT_CHANNEL") == "mcp":
            _, self.agent = _delegated_agent(
                db, site, user_code=self.name, permissions=perms
            )

    def step(self, goal, key, payload):
        assert "CAP-" not in goal
        ref = uniq("plan")
        args = dict(
            template="propose_steps",
            client_ref=ref,
            goal=goal,
            arguments=dict(steps=[dict(key=key, payload=payload)]),
        )
        c, u = self.client, self.manager
        if self.agent:
            with endpoint(c) as url:
                return self.remote(url, args)
        offered = c.post(ROOT + "/plans", headers=u, json=args)
        assert offered.status_code == 200, offered.text[:300]
        job = offered.json()
        path = ROOT + "/jobs/" + job["id"]
        assert job["state"] == "waiting_confirmation", job["state"]
        assert job["steps"][0]["payload"] == payload
        accepted = c.post(
            path + "/confirm", headers=u, json=dict(revision=job["revision"])
        )
        assert accepted.status_code == 200, accepted.text[:300]
        result = c.get(path, headers=u).json()
        assert result["state"] == "succeeded", [
            (e["kind"], e["message"]) for e in result["events"]
        ]
        (event,) = [e for e in result["events"] if e["kind"] == "tool"]
        assert event["key"] == key
        return c.get(path + "/receipts/" + event["ref"], headers=u).json()["result"]

    def remote(self, url, args):
        script = Path(__file__).resolve().parents[2] / "cli/tests/v1_plant.py"
        inputs = dict(
            args,
            server=url,
            agent=self.agent["Authorization"].split()[1],
            manager=self.manager["Authorization"].split()[1],
        )
        r = subprocess.run(
            [os.environ["FFWMS_PLANT_PYTHON"], str(script)],
            input=json.dumps(inputs),
            text=True,
            capture_output=True,
            timeout=75,
            env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        )
        if r.returncode:
            raise AssertionError("委托入口未完成 " + r.stderr[-440:])
        return json.loads(r.stdout)


def field(db, site):
    return _staff(
        db,
        site,
        "floor",
        {
            "stock.read",
            "production.read",
            "production.write",
            "task.read",
            "task.write",
            "task.post",
            "task.execute",
            "inbound.read",
            "production.close",
        },
    )[0]


def carry(r, desk, db, site, base, qty):
    piece = r.invoke(VIEW)["positions"][0]["piece_id"]
    body = dict(
        **r.key, action="prepare", qty=str(base), event_no=uniq("prep"), piece_id=piece
    )
    result = desk.step(
        f"安排原桶再次供料并核实剩余，按已预占的原桶备料 {base} 千克", EXEC, body
    )
    r.key["version"] = result["version"]
    task = dict(task_id=result["task_id"])
    r.step("deliver", base, destination=r.target.code, **task)
    r.step("handover", base, **task)
    verify(db, site, base, r.target, base)
    consumed = dict(
        **r.key, action="consume", qty=str(qty), event_no=uniq("consume"), **task
    )
    command = dict(payload=consumed, command_ref=uniq("lost"))
    first = r.client.post("/v1/capabilities/" + EXEC, headers=r.auth, json=command)
    assert first.status_code == 200, first.text
    r.client = http(db)
    repeated = r.client.post("/v1/capabilities/" + EXEC, headers=r.auth, json=command)
    assert repeated.status_code == 200 and repeated.json()["replayed"]
    assert ok(repeated) == ok(first)
    r.key["version"] = ok(repeated)["version"]
    verify(db, site, base - qty, r.target, base - qty)
    r.reject("return", base - qty + 1, destination=r.origin.code, note="超额", **task)
    r.step("return", base - qty, destination=r.origin.code, note="原桶退回", **task)
    verify(db, site, base - qty, r.origin, base - qty)


def run_for(db, site):
    r = Run.__new__(Run)
    r.client, r.auth = http(db), field(db, site)
    r.origin, r.target = site["bin"], site["bin2"]
    return r


def test_process(db, scene):
    start_process(db, scene, prepare)


def start_process(db, scene, authorize):
    database()
    c, u, data = setup(db, scene)
    if not db.scalar(select(Uom).filter_by(code="KG")):
        db.add(Uom(code="KG", name="千克", decimals_allowed=True))
    p = scene["product"]
    p.batch_tracked = p.decimals_allowed = True
    p.uom = "KG"
    scene["hu"] = container(db, scene, data, 220)
    p.unit_net_weight_kg = D("1")
    secondary = Location(
        warehouse_id=scene["wh"].id,
        zone_id=scene["bin"].zone_id,
        kind="bulk",
        code=uniq("QC"),
        name="待检与保护",
    )
    db.add(secondary)
    db.commit()
    row = data["rows"][0]
    row.update(qty="200", uom="KG", held="0", freeze_ref="", responsible="", reason="")
    for i in range(2, 16):
        line = dict(
            row,
            line=str(i),
            qty="2",
            location=secondary.code,
            hu="",
            lot=uniq("QC"),
            quality="QUARANTINE",
        )
        if i == 2:
            line.update(
                held="2",
                quality="AVAILABLE",
                freeze_ref="F1",
                reason="旧批冻结",
                responsible="甲班",
            )
        data["rows"].append(line)
    data["controls"][0].update(uom="KG", qty="228", held="2")
    bad = deepcopy(data)
    bad["rows"][-1]["uom"] = "EA"
    assert call(c, u, PREVIEW, bad).status_code == 422
    assert not ledger(db, data)
    plan, grant = authorize(db, scene, c, u, data)
    ref = uniq("cut")
    assert ok(execute(c, u, plan, grant, ref))["count"] == 15
    assert execute(c, u, plan, grant, ref).json()["replayed"]
    rows = ledger(db, data)
    assert len(rows) == 15
    scene["lot"] = db.get(
        InventoryIdentity, next(x.identity_id for x in rows if x.hu_id)
    ).lot_id
    r = run_for(db, scene)
    desk = Desk(db, c, scene)
    verify(db, scene, 200, r.origin, 0)
    body = create(
        scene,
        custody="wms",
        location_id=r.target.id,
        lines=[dict(product_id=p.id, qty="200", uom="KG")],
    )
    order = desk.step("登记原桶生产供料需求，线边由仓库管理，数量二百千克", WRITE, body)
    r.key = dict(order_id=order["id"], version=1)
    r.invoke(WRITE, action="release")
    r.invoke(CLAIM, action="reserve")
    verify(db, scene, 200, r.origin, 200)
    carry(r, desk, db, scene, 200, 10)
    carry(r, desk, db, scene, 190, 5)
    print("交班前末次核对完成", flush=True)


def resume_process():
    engine = create_engine(database())
    with Session(engine) as db:
        assert (
            db.scalar(text("select current_database()"))
            == make_url(database()).database
        )
        (order,) = db.scalars(select(ProductionOrder))
        assert order.state == "released"
        (hu,) = db.scalars(select(HandlingUnit))
        (item,) = db.scalars(select(InventoryIdentity).filter_by(hu_id=hu.id))
        site = dict(
            hu=hu,
            product=db.get(Product, item.product_id),
            wh=db.get(Warehouse, order.warehouse_id),
            ox=db.get(Owner, order.owner_id),
            lot=item.lot_id,
            bin=db.get(Location, hu.location_id),
            bin2=db.get(Location, order.location_id),
        )
        r = run_for(db, site)
        r.key = dict(order_id=order.id, version=order.version)
        verify(db, site, 185, r.origin, 185)
        desk = Desk(db, r.client, site)
        carry(r, desk, db, site, 185, 1)
        assert change(r, "stop")["state"] == "released"
        assert change(r, "close")["state"] == "closed"
        verify(db, site, 184, r.origin, 0)
        db.expire_all()
        assert db.scalar(select(func.sum(ProductionEvent.issued_qty))) == 16
        assert db.scalar(select(func.count(StockLedger.id))) == 30
        print("三班实际消耗 16 kg，原桶 184 kg，预占归零，30 行库存流水", flush=True)
    engine.dispose()


if __name__ == "__main__":
    resume_process()
