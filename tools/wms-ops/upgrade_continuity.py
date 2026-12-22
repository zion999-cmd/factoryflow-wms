"""P0007 旧版收货、升级比对与上架接续。仅在新建的隔离测试库运行。"""
import hashlib
import json
import sys
from pathlib import Path

import factoryflow
from factoryflow.config import settings
from factoryflow.testing import assert_safe_test_database
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

TABLES = ("stock_balance", "stock_ledger", "inventory_identity", "warehouse_task", "task_line",
          "inbound_order", "inbound_line", "receipt", "receipt_line", "putaway_demand", "audit_event")


def fingerprint(db, columns=None):
    result = {}
    for name in TABLES:
        # 只比较旧版已有列。标识符来自本地表结构，不能从输入文件注入查询。
        query = text("SELECT column_name FROM information_schema.columns "
                     "WHERE table_schema='public' AND table_name=:name ORDER BY column_name")
        available = list(db.scalars(query, dict(name=name)))
        keys = columns[name]["fields"] if columns else available
        assert keys and set(keys) <= set(available)
        fields = ", ".join(db.bind.dialect.identifier_preparer.quote(k) for k in keys)
        values = db.scalars(text(f"SELECT to_jsonb(t)::text FROM (SELECT {fields} FROM {name}) t"))
        data = sorted(values)
        assert data, name
        result[name] = dict(fields=keys, rows=len(data),
                            digest=hashlib.sha256(json.dumps(data).encode()).hexdigest())
    return result


def run(action, version, path):
    import test_p00051_capability_http_matrix as api

    engine = create_engine(settings.database_url)
    name = assert_safe_test_database(engine.url.database)
    assert name.startswith("factoryflow_test_ret67_cont") and engine.url.host in ("127.0.0.1", "localhost")
    assert engine.url.port == 55467 and version in ("0043", "0045", "0070")
    assert Path(factoryflow.__file__).resolve().is_relative_to(Path.cwd()/"src")
    with Session(engine) as db:
        assert db.scalar(text("select current_database()")) == name
        assert db.scalar(text("select version_num from alembic_version")) == version
        print(name, version, action)
        if action == "check":
            original = json.loads(path.read_text())
            assert fingerprint(db, original) == original
            print("原有列与行全部一致", len(TABLES))
            return
        assert action in ("receive", "continue")
        if action == "receive":
            assert not path.exists()
            assert version in ("0043", "0045")
            for table in TABLES:
                assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
            scene = api.scene.__wrapped__(db)
            headers = api.operator(db, scene)
        else:
            assert version == "0070"
            account = db.execute(text("SELECT code FROM app_principal WHERE code LIKE 'op-%'")).scalar_one()
            token = api.login(db, code=account, password=api.PASSWORD)["access_token"]
            db.commit()
            headers = {"Authorization": f"Bearer {token}"}

        def invoke(cid, **payload):
            response = api.call(client, headers, cid, payload)
            assert response.status_code == 200, (cid, response.status_code, response.json().get("error", {}).get("code"))
            return response.json()["result"]

        with api.http(db) as client:
            if action == "receive":
                wh = scene["wh"].id
                order = invoke("CAP-IN-006", order_no="IN"+version, owner_id=scene["ox"].id,
                               warehouse_id=wh, lines=[dict(product_id=scene["product"].id, expected_qty="10")])
                order_id = order["inbound_order_id"]
                api._dispatch(db, order_id)
                receipt = invoke("CAP-IN-007", receipt_no="R"+version, inbound_order_id=order_id,
                                 dock_location_id=scene["dock"].id)
                invoke("CAP-IN-008", receipt_id=receipt["receipt_id"], line_no=1, qty="10", command_ref="receive"+version)
                invoke("CAP-PA-004", warehouse_id=wh)
                assert db.execute(text("SELECT state FROM warehouse_task")).scalar_one() == "created"
                assert db.execute(text("SELECT on_hand FROM stock_balance")).scalar_one() == 10
                path.write_text(json.dumps(fingerprint(db)))
            else:
                tid = db.execute(text("SELECT id FROM warehouse_task WHERE state='created'")).scalar_one()
                dest = db.execute(text("SELECT id FROM location WHERE pick_sequence=1 AND kind='bulk'")).scalar_one()
                invoke("CAP-TASK-010", task_id=tid, line_no=1, to_location_id=dest, qty="10")
                invoke("CAP-PA-005", task_id=tid)
                assert db.execute(text("SELECT state FROM warehouse_task")).scalar_one() == "posted"
                assert db.execute(text("SELECT location_id,on_hand,reserved FROM stock_balance WHERE on_hand<>0")).one() == (dest, 10, 0)
                assert db.execute(text("SELECT count(*), sum(qty_change) FROM stock_ledger")).one() == (3, 10)
                print("原账号完成旧上架任务，流水 3，净额 10，预占 0")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("核验禁止关闭断言")
    run(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
