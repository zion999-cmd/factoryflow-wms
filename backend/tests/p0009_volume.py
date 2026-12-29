"""P0009 additional measurements, after the unchanged P0008 comparison."""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
import csv
from decimal import Decimal
import io
import os
from pathlib import Path
import secrets
from threading import Barrier
from time import monotonic
from uuid import uuid4

import httpx2 as httpx
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from factoryflow.identity import create_principal, create_role, grant_role
from p0008_live import instances
from p0008_plant import database
from p0008_volume import dimensions


def account(client, url, line):
    code, pw = line.split()
    r = client.post(url + "/v1/auth/login", json=dict(code=code, password=pw))
    assert r.status_code == 200
    return {"authorization": "Bearer " + r.json()["access_token"]}


def measure(db, folder):
    wh, owner, other, places, products = dimensions(db)
    log = folder / "reports"
    log.mkdir()
    create_role(
        db,
        code="designer",
        permissions={"masterdata.read", "config.manage", "*.global"},
    )
    users = []
    for n in range(2):
        key = "designer" + str(n)
        password = secrets.token_hex(16)
        create_principal(db, code=key, password=password)
        grant_role(db, code=key, role_code="designer")
        users.append(key + " " + password)
    db.commit()
    with (
        instances(log) as urls,
        httpx.Client(trust_env=False, timeout=90) as c,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        accounts = (folder / "accounts").read_text().splitlines()
        readers = [account(c, url, line) for url, line in zip(urls, accounts)]
        designers = [account(c, url, line) for url, line in zip(urls, users)]

        def call(i, cap, payload, status=200):
            auth = designers if cap.startswith("CFG") else readers
            request = dict(payload=payload)
            if cap in {"CFG-002", "OUT-001", "OUT-008"}:
                request["command_ref"] = uuid4().hex
            response = c.post(
                urls[i] + "/v1/capabilities/CAP-" + cap, headers=auth[i], json=request
            )
            actual = response.status_code
            if status is None:
                return actual
            assert actual == status, (cap, actual, response.headers.get("x-error-code"))
            if actual == 200:
                return response.json()["result"]
            assert "result" not in response.json()

        key = dict(group="product.category", code="SAMPLE")
        call(0, "CFG-002", dict(key, action="create", name="初版"))
        barrier = Barrier(2, timeout=30)

        def publish(i):
            barrier.wait()
            return call(
                i,
                "CFG-002",
                dict(
                    key, action="update", expected_version=1, name=["新品", "耗材"][i]
                ),
                None,
            )

        codes = list(pool.map(publish, [0, 1]))
        assert sorted(codes) == [200, 409], codes
        for i in range(2):
            state = call(i, "CFG-001", dict(key, action="describe", limit=5, offset=0))
            assert state["item"]["version"] == 2 and state["history"]["total"] == 2
            assert state["item"]["name"] == ["新品", "耗材"][codes.index(200)]
        print("多实例发布", codes, "两端读回同一版本", flush=True)

        scope = dict(warehouse_id=wh, owner_id=owner)
        params = dict(
            scope,
            action="query",
            design=dict(
                topic="balance", view="summary", groups=["sku"], columns=["on_hand"]
            ),
            limit=100,
        )
        # Outside the caller's data scope is hidden (api/errors.py).
        call(0, "RPT-023", dict(params, owner_id=other), 404)
        t = monotonic()
        future = pool.submit(call, 0, "RPT-023", params)
        # No held business locks. Observe the real report transaction via its slot.
        sql = text("""select exists(select from pg_locks l join pg_stat_activity a on l.pid=a.pid
        where a.datname=current_database() and l.locktype='advisory' and l.classid=90023 and l.granted and a.state='active')""")
        while not db.scalar(sql):
            db.rollback()
            assert not future.done() and monotonic() - t < 30, future.result() is None
        db.rollback()
        observed = monotonic()
        doc = call(
            1,
            "OUT-001",
            dict(
                scope,
                order_no="PAR-" + uuid4().hex,
                lines=[dict(product_id=products[0], qty="1")],
            ),
        )
        elapsed = monotonic() - observed
        report = future.result(timeout=90)
        print(
            "报表查询及并发下单总秒数",
            monotonic() - t,
            "并发下单秒数",
            elapsed,
            flush=True,
        )
        call(1, "OUT-008", dict(order_id=doc["order_id"], reason="负载演练结束"))
        assert (
            report["matched"] == 50000
            and report["total"] == 2000
            and len(report["rows"]) == 100
        )
        t = monotonic()
        file = call(
            0, "RPT-023", dict(params, snapshot=report["snapshot"], format="csv")
        )
        content = b64decode(file["file"]).decode("utf-8-sig")
        fields, *rows = csv.reader(io.StringIO(content))
        assert len(rows) == 2000 and len(set(r[0] for r in rows)) == 2000
        assert {Decimal(r[1]) for r in rows} == {2500} and {r[2] for r in rows} == {
            "EA"
        }
        print(
            "完整导出",
            fields,
            len(rows),
            "行，5000000 EA，秒数",
            monotonic() - t,
            flush=True,
        )


if __name__ == "__main__":
    assert "plantvolume" in database()
    with Session(create_engine(database())) as db:
        measure(db, Path(os.environ["FFWMS_SAMPLE"]))
