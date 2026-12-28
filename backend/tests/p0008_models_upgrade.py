"""Run test_seed with 7d5d48e, then run this module as a script from the 0075 build."""

import os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config
from factoryflow.testing import assert_safe_test_database
from factoryflow.identity import login
from test_p00051_capability_http_matrix import scene, http, PASSWORD, operator
from test_p00065_runtime import ROOT, inbound
from test_p00065_rework import offer
from test_p0008_opening import setup, with_order, prepare, execute, ok


# Run both processes with the same source and isolated database.
SOURCE = os.environ.get("FFWMS_UPGRADE_FROM", "0074")
DEST, PREFIX = {"0074": ("0075", "aimup"), "0075": ("0076", "dutyup")}[SOURCE]


def target():
    url = os.environ["FFWMS_TEST_DATABASE_URL"]
    if os.environ.get("FFWMS_DATABASE_URL") != url or not assert_safe_test_database(
        make_url(url).database
    ).startswith("factoryflow_test_v1_" + PREFIX):
        raise RuntimeError("仅限独立模型升级库")
    return url


def test_seed(db, scene):
    target()
    assert db.scalar(text("select version_num from alembic_version")) == SOURCE
    c, user, data = setup(db, scene)
    op = operator(db, scene)
    with_order(db, scene, c, op, data)
    ok(execute(c, user, *prepare(db, scene, c, user, data)))
    assert (
        offer(
            c, op, [dict(key="CAP-IN-006", payload=inbound(scene)) for _ in range(2)]
        ).json()["state"]
        == "waiting_confirmation"
    )


def run():
    engine = create_engine(target())

    def facts():
        with engine.connect() as c:
            return {
                t: c.execute(text(f"select * from {t} order by id")).all()
                for t in (
                    "assistant_thread",
                    "assistant_run",
                    "stock_balance",
                    "inventory_identity",
                    "stock_ledger",
                    "posting_command",
                    "audit_event",
                    "approval_request",
                    "outbound_allocation",
                )
            }

    with engine.connect() as c:
        assert c.scalar(text("select version_num from alembic_version")) == SOURCE
    before = facts()
    assert all(before.values())
    command.upgrade(Config("alembic.ini"), DEST)
    assert facts() == before
    print("unchanged", {k: len(v) for k, v in before.items()})
    with Session(engine) as db:
        assert db.scalar(text("select version_num from alembic_version")) == DEST
        if DEST == "0076":
            assert db.scalar(text("select count(*) from duty_schedule")) == 0
            assert db.scalar(text("select count(*) from duty_record")) == 0
        job = before["assistant_run"][0]
        user = {
            "Authorization": "Bearer "
            + login(db, code=job.boundary["actor"], password=PASSWORD)["access_token"]
        }
        db.commit()
        c = http(db)
        path = ROOT + "/jobs/" + job.id
        assert (
            c.post(
                path + "/confirm", headers=user, json={"revision": job.revision}
            ).status_code
            == 200
        )
        record = c.get(path, headers=user).json()
        assert record["state"] == "succeeded", [e["message"] for e in record["events"]]
        assert (
            len(
                [
                    e
                    for e in record["events"]
                    if e["kind"] == "tool" and e.get("key") == "CAP-IN-006"
                ]
            )
            == 2
        )
        assert (
            c.post(
                path + "/confirm", headers=user, json={"revision": job.revision}
            ).status_code
            == 409
        )
        assert db.execute(
            text("select on_hand,held,reserved from stock_balance where held>0")
        ).one() == (12, 2, 4)
    after = facts()
    for key in (
        "stock_balance",
        "stock_ledger",
        "posting_command",
        "outbound_allocation",
    ):
        assert after[key] == before[key]
    print(DEST, "existing plan succeeded once, two receipts, cutoff unchanged 12/2/4")
    engine.dispose()


if __name__ == "__main__":
    run()
