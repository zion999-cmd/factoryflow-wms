"""Run test_seed at 207a7e3 and this script at 0077. Only on a fresh private DB."""

import os
import test_p0008_opening as opening
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from factoryflow import identity
from factoryflow.approvals import ApiCommand
from factoryflow.testing import assert_safe_test_database
from test_p00051_capability_http_matrix import PASSWORD, http, scene, operator
from test_p0008_duty import setup, send, ok
from test_p0008_receipt_access import accepted, refused, post, read


def target():
    url = os.environ["FFWMS_TEST_DATABASE_URL"]
    parsed = make_url(url)
    if (
        not __debug__
        or os.environ.get("FFWMS_DATABASE_URL") != url
        or parsed.host != "127.0.0.1"
        or not assert_safe_test_database(parsed.database).startswith(
            "factoryflow_test_v1_plantschrup"
        )
    ):
        raise RuntimeError("仅接受独立回执升级测试库")
    return url


def test_seed(db, scene):
    target()
    assert db.scalar(text("select version_num from alembic_version")) == "0076"
    c, u, h, scope, plan, *_ = setup(db, scene)
    preview = accepted(c, u, "CAP-SCH-001", dict(plan, action="preview"), "old-preview")
    publish = dict(
        plan, action="publish", digest=preview["data"]["digest"], reason="接班"
    )
    accepted(c, u, "CAP-SCH-002", publish, "old-publish")
    accepted(c, u, "CAP-SCH-001", dict(scope, action="list"), "old-list")
    accepted(c, h, "CAP-SCH-003", scope, "old-poll")


def test_legacy_queries(db, scene):
    target()
    assert db.scalar(text("select version_num from alembic_version")) == "0076"
    c, user, data = opening.setup(db, scene)
    accepted(c, user, opening.PREVIEW, data, "open-no-orders")
    opening.with_order(db, scene, c, operator(db, scene), data)
    accepted(c, user, opening.PREVIEW, data, "open-orders")
    reader = operator(db, scene, permissions=["copilot.use", "stock.read"])
    accepted(c, reader, "CAP-KB-001", {"query": "CAP-WEB-003"}, "old-kb")


def snapshot(conn):
    names = conn.execute(
        text(
            "select tablename from pg_tables where schemaname='public' and tablename!='alembic_version' order by tablename"
        )
    ).scalars()
    facts = {}
    for name in names:
        assert name.isidentifier()
        facts[name] = list(
            conn.scalars(
                text(
                    f"""select (to_jsonb(t)-'receipt_basis')::text from "{name}" t order by 1"""
                )
            )
        )
    return facts


def check_downgrade_refused(cfg, engine):
    commands = text("SELECT to_jsonb(c)::text FROM api_command c ORDER BY id")
    with engine.connect() as conn:
        original = list(conn.scalars(commands))
        assert original
    try:
        command.downgrade(cfg, "0076")
    except RuntimeError as exc:
        assert "已有命令回执" in str(exc)
    else:
        raise AssertionError("有历史命令时不允许回到旧读取行为")
    with engine.connect() as conn:
        assert conn.scalar(text("select version_num from alembic_version")) == "0077"
        assert list(conn.scalars(commands)) == original


def verify():
    url = target()
    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.scalar(text("select version_num from alembic_version")) == "0076"
        before = snapshot(conn)
    assert len(before["api_command"]) == 7 and len(before["duty_schedule"]) == 1
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0077")
    with engine.connect() as conn:
        assert conn.scalar(text("select version_num from alembic_version")) == "0077"
        assert snapshot(conn) == before
        assert (
            conn.scalar(
                text("select count(*) from api_command where receipt_basis is not null")
            )
            == 0
        )
        print("原表一致", len(before), "有事实", sum(bool(v) for v in before.values()))
    check_downgrade_refused(cfg, engine)
    with Session(engine) as db:
        c = http(db)
        old = {row.command_ref: row for row in db.scalars(select(ApiCommand))}
        user, service = old["old-list"].principal_id, old["old-poll"].principal_id
        secret = identity.rotate_service_credential(db, code=service)
        db.commit()

        def auth(code, password):
            r = c.post("/v1/auth/login", json=dict(code=code, password=password))
            assert r.status_code == 200
            return {"Authorization": "Bearer " + r.json()["access_token"]}

        u, h = auth(user, PASSWORD), auth(service, secret)
        reader = auth(old["old-kb"].principal_id, PASSWORD)
        refused(c, reader, "CAP-KB-001", {"query": "CAP-WEB-003"}, "old-kb")
        installer = auth(old["open-orders"].principal_id, PASSWORD)
        assert read(c, installer, "open-orders").status_code == 403
        assert (
            read(c, installer, "open-no-orders").json()["result"]
            == old["open-no-orders"].result
        )
        approval = old["old-preview"].result["data"]
        scope = {k: approval[k] for k in ("warehouse_id", "owner_id", "kind")}
        plan = dict(
            scope,
            worker_id=approval["worker_id"],
            source_id=approval["source"]["source_id"],
            version=0,
            minutes=10,
            dispatch=True,
        )
        refused(c, u, "CAP-SCH-001", dict(plan, action="preview"), "old-preview")
        refused(c, u, "CAP-SCH-001", dict(scope, action="list"), "old-list")
        refused(c, h, "CAP-SCH-003", scope, "old-poll")
        payload = dict(plan, action="publish", digest=approval["digest"], reason="接班")
        receipt = old["old-publish"].result
        assert read(c, u, "old-publish").json()["result"] == receipt
        r = post(c, u, "CAP-SCH-002", payload, "old-publish").json()
        assert r["replayed"] and r["result"] == receipt
        ticket = accepted(c, h, "CAP-SCH-003", scope, "new-poll")["data"]
        assert ticket == old["old-poll"].result["data"]
        tick = ok(send(c, h, 4, dict(**scope, **ticket), "new-tick"))
        assert tick["outcome"] == "dispatched"
        assert ok(send(c, h, 3, scope)) == {}
        assert db.scalar(text("select count(*) from duty_record")) == 2
        assert db.scalar(text("select count(*) from warehouse_task")) == 1
        with engine.connect() as conn:
            after = snapshot(conn)
        for name in ("stock_balance", "stock_ledger", "inventory_identity"):
            assert before[name] == after[name]
        assert set(before["api_command"]) <= set(after["api_command"])
        print(
            "三组旧调度读、旧知识及含预占预演拒绝，无预占预演可读、发布可重放、排程续派一次、库存不变"
        )
    with engine.connect() as conn:
        assert conn.scalar(text("select count(*) from api_command where receipt_basis is not null")) > 0
    check_downgrade_refused(cfg, engine)
    print("仅旧回执、接续产生新依据后均拒绝降级，版本及全部命令字段不变")


if __name__ == "__main__":
    verify()
