"""在隔离的旧版种子库执行升级、逐行对账和接续验证。"""
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from factoryflow.testing import assert_safe_test_database
from factoryflow.domain.counting import CountItem, CountPlan, CountVariance
from factoryflow.services import count_service as cs


def snapshot(engine):
    tables = ("count_scope count_result count_variance count_adjustment stock_balance "
              "inventory_identity stock_ledger stock_hold stock_hold_allocation "
              "posting_command audit_event").split()
    with engine.connect() as con:
        return {t: con.execute(text(f"select * from {t} order by id")).all() for t in tables}


def refuse_close(session, plan):
    try:
        cs.close_plan(session, plan.id)
    except cs.CountError as error:
        print(plan.plan_no, error)
    else:
        raise AssertionError("未完成计划竟然关闭")
    session.rollback()


def verify():
    url = os.environ["FFWMS_DATABASE_URL"]
    assert_safe_test_database(make_url(url).database)
    engine = create_engine(url)
    with engine.connect() as con:
        assert con.scalar(text("select version_num from alembic_version")) in ("0064", "0065")
        assert set(con.scalars(text("select plan_no from count_plan"))) == {
            "start", "partial", "posted", "closed", "cancel", "empty", "ambiguous"}
    before = snapshot(engine)
    cfg = Config(str(Path.cwd() / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "0066")
    assert snapshot(engine) == before
    print("逐行一致", {key: len(value) for key, value in before.items()})
    with Session(engine) as db:
        for p in db.scalars(select(CountPlan).order_by(CountPlan.id)).all():
            name = p.plan_no
            items = list(db.scalars(select(CountItem).where(CountItem.plan_id == p.id)))
            print(name, p.state, [i.state for i in items], p.recovery_issue)
            if name == "ambiguous":
                assert p.recovery_issue and not items
                refuse_close(db, p)
                continue
            assert not p.recovery_issue
            if name in ("closed", "cancel"):
                assert p.state == ("closed" if name == "closed" else "cancelled")
                assert len(items) == 1
                continue
            assert sum(i.state == "counted" for i in items) == int(name in ("partial", "posted"))
            assert p.state == "counting"
            pending, = [i for i in items if i.state == "pending"]
            refuse_close(db, p)
            assert all(s.state == "active" for s in p.scopes)
            if name == "partial":
                var = db.scalar(select(CountVariance).where(CountVariance.plan_id == p.id))
                cs.review_variance(db, var.id, reviewed_by="reviewer", accept=False,
                                   reason_code="现场复查")
                db.commit()
            for item in items:
                if item.state == "counted" and name == "posted":
                    continue
                qty = 0 if item.identity_id is None else db.scalar(text(
                    "select on_hand from stock_balance where location_id=:l and identity_id=:i"),
                    {"l":item.location_id, "i":item.identity_id})
                result = cs.record_count(db, plan_id=p.id, location_id=item.location_id,
                    identity_id=item.identity_id, counted_qty=qty, command_ref=f"verify-{item.id}",
                    recount=item.state == "counted", counted_by="counter")
                db.commit()
                if item.identity_id:
                    variance = db.scalar(select(CountVariance).where(CountVariance.count_result_id == result.id))
                    cs.review_variance(db, variance.id, reviewed_by="reviewer")
                    db.commit()
            assert cs.close_plan(db, p.id)["state"] == "closed"
            db.commit()
        assert db.scalar(text("select count(*) from stock_ledger")) == len(before["stock_ledger"])
        assert db.scalar(text("select count(*) from count_adjustment where state='posted'")) == 2
    try:
        command.downgrade(cfg, "0064")
    except RuntimeError as error:
        assert "禁止不安全降级" in str(error)
    else:
        raise AssertionError("危险降级成功")
    with engine.connect() as con:
        assert con.scalar(text("select version_num from alembic_version")) == "0066"
        assert con.scalar(text("select count(*) from count_variance where state='superseded'")) == 1
    print("接续和危险降级拒绝通过")


if __name__ == "__main__":
    verify()
