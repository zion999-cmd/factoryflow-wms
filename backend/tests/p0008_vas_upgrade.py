"""Explicit rehearsal with an open, approved 0073 batch and existing warehouse tasks."""

import os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config
from factoryflow.testing import assert_safe_test_database
from factoryflow.approvals import ApprovalRequest
from factoryflow.identity import login
from test_p00051_capability_http_matrix import scene, http, PASSWORD
from test_p0008_kitting import setup_kit, approve, done, balances


def target():
    url = os.environ["FFWMS_TEST_DATABASE_URL"]
    if os.environ.get("FFWMS_DATABASE_URL") != url or not assert_safe_test_database(
        make_url(url).database
    ).startswith("factoryflow_test_v1_vasold"):
        raise RuntimeError("仅限专用升级演练库")
    return url


def test_seed_0073(db, scene):
    target()
    assert db.scalar(text("select version_num from alembic_version")) == "0073"
    c, auth, data = setup_kit(db, scene)
    approve(db, c, scene, auth, data)
    assert balances(db, data) == [10, 10, 0]


def run():
    engine = create_engine(target())

    def facts():
        with engine.connect() as c:
            return {
                t: c.execute(text(f"select * from {t} order by id")).all()
                for t in (
                    "warehouse_task",
                    "task_line",
                    "task_execution",
                    "stock_balance",
                    "stock_ledger",
                    "inventory_identity",
                    "approval_request",
                    "posting_command",
                    "audit_event",
                )
            }

    with engine.connect() as c:
        assert c.scalar(text("select version_num from alembic_version")) == "0073"
    pre = facts()
    assert all(pre.values())
    command.upgrade(Config("alembic.ini"), "0074")
    assert facts() == pre
    print("unchanged", {k: len(v) for k, v in pre.items()})
    with Session(engine) as db:
        req = (
            db.query(ApprovalRequest)
            .filter_by(capability_id="CAP-KIT-002", status="approved")
            .one()
        )
        plan = req.subject_facts
        auth = {
            "Authorization": "Bearer "
            + login(db, code=req.requested_by, password=PASSWORD)["access_token"]
        }
        db.commit()
        assert done(http(db), auth, plan, req.approval_id)
        assert balances(db, plan) == [4, 7, 3]
    assert facts()["stock_ledger"][: len(pre["stock_ledger"])] == pre["stock_ledger"]
    print("0074 former approval executed, balances 4/7/3; original ledger intact")
    engine.dispose()


if __name__ == "__main__":
    run()
