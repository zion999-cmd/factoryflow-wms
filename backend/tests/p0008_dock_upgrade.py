"""Run explicitly under 0072 before upgrading the private database. Do not reuse a live DB."""

from sqlalchemy import text

from test_p00051_capability_http_matrix import scene, uniq
from test_p00051_http_outbound import _stage
from test_p0007_receipt import start, accept, ok
from test_p0007_putaway import queue


def test_prepare_old_dock(db, scene):
    assert db.scalar(text("select version_num from alembic_version")) == "0072"
    client, auth, _, receipt = start(db, scene)
    accept(client, auth, receipt, 10)
    stage = _stage(db, scene)
    order = ok(
        client,
        auth,
        "CAP-OUT-001",
        {
            "order_no": uniq("OUT"),
            "warehouse_id": scene["wh"].id,
            "owner_id": scene["ox"].id,
            "staging_location_id": stage.id,
            "lines": [{"product_id": scene["product"].id, "qty": "6"}],
        },
    )["order_id"]
    for cap in ("CAP-OUT-002", "CAP-OUT-003"):
        ref = uniq("claim")
        res = client.post(
            "/v1/capabilities/" + cap,
            headers=auth,
            json={
                "command_ref": ref,
                "payload": {"order_id": order, "command_ref": ref},
            },
        )
        assert res.status_code == 200, res.text
        result = res.json()["result"]
    from decimal import Decimal

    assert Decimal(result["reserved"]) == 6
    (demand,) = queue(db, receipt)
    assert (demand.state, demand.qty) == ("pending", 10)
    print("0072", demand.state, demand.qty, "reserved", result["reserved"], flush=True)


def verify_upgrade(destination="0073"):
    """Run once after test_prepare_old_dock with the new code and same test URL."""
    import os
    from sqlalchemy import create_engine, make_url
    from sqlalchemy.orm import Session
    from alembic import command
    from alembic.config import Config
    from factoryflow.testing import assert_safe_test_database
    from factoryflow.domain.models import Warehouse
    from factoryflow.domain.masterdata import Owner
    from test_p00051_capability_http_matrix import http, operator
    from test_p0008_crossdock import bound, picked, progress

    url = os.environ["FFWMS_TEST_DATABASE_URL"]
    if os.environ.get("FFWMS_DATABASE_URL") != url or not assert_safe_test_database(
        make_url(url).database
    ).startswith("factoryflow_test_v1_xdold"):
        raise RuntimeError("越库升级只允许独立专项库")
    engine = create_engine(url)

    def facts():
        with engine.connect() as con:
            return {
                table: list(
                    con.scalars(
                        text(
                            f"select to_jsonb(t) - 'dock_demand_id' from {table} t order by id"
                        )
                    )
                )
                for table in (
                    "receipt",
                    "receipt_line",
                    "putaway_demand",
                    "stock_balance",
                    "stock_ledger",
                    "inventory_identity",
                    "outbound_order",
                    "outbound_line",
                    "outbound_allocation",
                    "reservation_group",
                    "reservation_allocation",
                    "api_command",
                    "audit_event",
                )
            }

    with engine.connect() as con:
        if con.scalar(text("select version_num from alembic_version")) != "0072":
            raise RuntimeError("只接受真实 0072 测试基线")
    before = facts()
    assert all(before.values())
    assert destination in ("0073", "0076")
    from sqlalchemy import inspect

    tables = set(inspect(engine).get_table_names(schema="public")) - {"alembic_version"}

    def snapshot():
        with engine.connect() as con:

            def rows(t):
                assert t.isidentifier()
                return sorted(
                    con.scalars(
                        text(
                            f"""select (to_jsonb(r)-'dock_demand_id')::text from public."{t}" r"""
                        )
                    )
                )

            return {t: rows(t) for t in tables}

    baseline = snapshot()
    command.upgrade(Config("alembic.ini"), destination)
    with engine.connect() as con:
        assert (
            con.scalar(text("select version_num from alembic_version")) == destination
        )
        if destination == "0076":
            for table in ("assistant_publication", "duty_schedule", "duty_record"):
                assert con.scalar(text(f"select count(*) from {table}")) == 0
    assert snapshot() == baseline
    print(
        "原表数",
        len(tables),
        "有事实的表",
        sum(bool(rows) for rows in baseline.values()),
    )
    assert facts() == before
    print("unchanged", {k: len(v) for k, v in before.items()})
    with Session(engine) as db:
        assert (
            db.scalar(
                text(
                    "select count(*) from outbound_allocation where dock_demand_id is not null"
                )
            )
            == 0
        )
        (order,) = before["outbound_order"]
        (row,) = before["putaway_demand"]
        user = operator(
            db,
            {
                "wh": db.get(Warehouse, order["warehouse_id"]),
                "ox": db.get(Owner, order["owner_id"]),
            },
        )
        c = http(db)
        ok(
            c,
            user,
            "CAP-OUT-008",
            dict(order_id=order["id"], reason="存量订单撤单，重新核实来源"),
        )
        base = {
            k: order[k] for k in ("warehouse_id", "owner_id", "staging_location_id")
        }
        (line,) = before["outbound_line"]
        key = ok(
            c,
            user,
            "CAP-OUT-001",
            dict(
                base,
                order_no=uniq("XDNEW"),
                lines=[dict(product_id=line["product_id"], qty="6")],
            ),
        )["order_id"]
        data = dict(
            base,
            order_id=key,
            line_no=1,
            demand_id=row["id"],
            identity_id=row["identity_id"],
            qty="6",
        )
        bound(c, user, data)
        picked(c, user, data, 6)
        assert progress(c, user, row["receipt_id"]) == dict(
            pending=4, claimed=0, done=0, crossdocked=6
        )
        assert db.scalar(text("select sum(on_hand) from stock_balance")) == 10
        assert db.scalar(text("select sum(reserved) from stock_balance")) == 6
        assert db.scalar(text("select sum(qty_change) from stock_ledger")) == 10
        assert (
            facts()["stock_ledger"][: len(before["stock_ledger"])]
            == before["stock_ledger"]
        )
        print(destination, "moved 6 pending 4 reserved 6 total 10")
    engine.dispose()


if __name__ == "__main__":
    import sys

    verify_upgrade(*sys.argv[1:])
