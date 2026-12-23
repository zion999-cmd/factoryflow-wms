"""P0007 隔离验证专用。旧版用 pytest 创建事实，新版在独立副本逐表比较后接续。"""
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from factoryflow.config import settings
from factoryflow.domain.integration import Inbox, Route
from factoryflow.domain.models import Product, Warehouse, StockLedger
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.production import ProductionOrder
from test_p00051_capability_http_matrix import http, operator, scene
from test_p00051_http_outbound import _stocked
from test_p0007_integration import handle, link, ok, publish, send
from test_p0007_production import WRITE
from test_p0007_production_reservation import CLAIM, stock
from test_p0007_supply import READ, scenario


def test_prepare(db, scene, link):
    name = db.scalar(text("select current_database()"))
    version = "0071" if name == "factoryflow_test_astra_source" else "0070"
    assert db.scalar(text("select version_num from alembic_version")) == version
    c, user, _, key, msg, _ = link
    _stocked(db, c, user, scene, 10)
    publish(c, user, key, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "executed"
    job = db.scalars(select(ProductionOrder)).one()
    active = ok(c, user, WRITE, dict(action="release", order_id=job.id, version=1))
    ok(c, user, CLAIM, dict(action="reserve", order_id=job.id, version=active["version"]))
    send(link, dict(msg, external_ref="ERP-009", message_id="E9", idempotency_key="E9"))
    assert stock(db, scene)[:2] == (10, 2)


def rows(connection, name):
    table = connection.bind.dialect.identifier_preparer.quote(name)
    return sorted(connection.scalars(text(f"select to_jsonb(t)::text from {table} t")))


def verify():
    from factoryflow.domain.integration import DemandLink

    target = create_engine(settings.database_url)
    url = target.url
    assert url.host in ("127.0.0.1", "localhost")
    if url.port == 55482 and url.database == "factoryflow_test_astra_restored":
        prefix, original, version = "factoryflow_test_astra_", "source", "0071"
    else:
        assert url.port == 55467
        prefix, version = "factoryflow_test_ret67_", "0070"
        pairs = {"drcontinuity": "drlegacy", "drduplicate": "drred", "drrecheck": "drseed"}
        assert url.database.startswith(prefix)
        original = pairs[url.database.removeprefix(prefix)]
    source = create_engine(url.set(database=prefix + original))
    with Session(source) as old, Session(target) as db:
        old.execute(text("set transaction read only"))
        for conn, expected in [(old, version), (db, "0071")]:
            assert conn.scalar(text("select current_database()")) == conn.bind.url.database
            assert conn.scalar(text("select version_num from alembic_version")) == expected
        names = set(inspect(old.connection()).get_table_names(schema="public"))
        assert set(inspect(db.connection()).get_table_names(schema="public")) == names | {"integration_demand_link"}
        if version == "0070":
            names.remove("alembic_version")
        else:
            assert "integration_demand_link" in names
        for name in sorted(names):
            assert rows(db, name) == rows(old, name), name
        assert not db.scalar(select(DemandLink.id))
        print(original, "unchanged", len(names))
        jobs = list(db.scalars(select(ProductionOrder)))
        assert len(jobs) == (2 if original == "drred" else 1)
        assert all(j.state == "released" for j in jobs)
        job = jobs[0]
        area = dict(wh=db.get(Warehouse, job.warehouse_id), ox=db.get(Owner, job.owner_id),
                    product=db.get(Product, job.lines[0].product_id))
        baseline = stock(db, area)
        assert baseline[:2] == (10, 2*len(jobs))
        print("before", baseline)
        if original == "drred":
            return
        c, user = http(db), operator(db, area)
        msg = db.scalars(select(Inbox).filter_by(state="received")).one()
        route = db.get(Route, msg.route_id)
        key = dict(warehouse_id=route.warehouse_id, owner_id=route.owner_id, kind="production")
        assert handle((c, user, None, key, None, None), msg.envelope)["state"] == "executed"
        db.expire_all()
        draft = db.scalars(select(ProductionOrder).filter_by(state="draft")).one()
        assert job.id != draft.id and job.state == "released"
        active = ok(c, user, WRITE, dict(action="release", order_id=draft.id, version=1))
        ok(c, user, CLAIM, dict(action="reserve", order_id=draft.id, version=active["version"]))
        assert stock(db, area) == (10, 4, baseline[2])
        assert rows(old, StockLedger.__tablename__) == rows(db, StockLedger.__tablename__)
        row, = ok(c, user, READ, scenario(area))["rows"]
        from decimal import Decimal
        assert tuple(Decimal(row[k]) for k in ("production", "available", "reserved", "gap")) == (0, 6, 4, 2)
        print("after", stock(db, area), "remaining production", row["production"])


if __name__ == "__main__":
    verify()
