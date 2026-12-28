"""Run after p0008_volume on a private PostgreSQL instance; see reliability.md."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from math import ceil
from pathlib import Path
from threading import Barrier
from time import monotonic
from uuid import uuid4
import os

import httpx2 as httpx
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.outbound import OutboundOrder
from p0008_plant import database
from p0008_live import instances
from p0008_volume import dimensions


def pressure(db, urls):
    wh, owner, _, places, products = dimensions(db)
    accounts = (
        (Path(os.environ["FFWMS_REHEARSAL"]) / "accounts").read_text().splitlines()
    )
    assert len(accounts) == 12
    run = uuid4().hex
    db.rollback()
    times = {"read": [], "write": []}
    tag = []
    done = []
    barrier = Barrier(12, action=lambda: tag.append(monotonic()), timeout=75)
    errors = []

    def worker(index):
        user, password = accounts[index].split()
        with httpx.Client(
            base_url=urls[index % 2], trust_env=False, timeout=60
        ) as client:
            res = client.post("/v1/auth/login", json=dict(code=user, password=password))
            assert res.status_code == 200, res.status_code
            client.headers["Authorization"] = "Bearer " + res.json()["access_token"]

            def request(cap, payload, track=True):
                body = dict(payload=payload)
                read = cap == "WEB-003"
                if not read:
                    body.update(command_ref=uuid4().hex)
                start = monotonic()
                try:
                    resp = client.post("/v1/capabilities/CAP-" + cap, json=body)
                finally:
                    if track:
                        times["read" if read else "write"].append(monotonic() - start)
                assert resp.status_code == 200, (cap, resp.status_code, resp.text[:150])
                return resp.json()["result"]

            def query(n, mode, track=True):
                payload = dict(warehouse_id=wh, limit=20)
                if mode % 2 == 0:
                    payload.update(owner_id=owner)
                if mode in (0, 1, 2):
                    payload.update(product_id=products[n % 2000])
                    total, offset = 25, (20 if mode == 1 else 0)
                elif mode in (3, 4):
                    payload.update(location_id=places[n % 1000])
                    total, offset = 50, (40 if mode == 3 else 0)
                else:
                    total, offset = 50000, (n * 71 % 2500) * 20
                payload.update(offset=offset)
                result = request("WEB-003", payload, track)
                rows = result["rows"]
                assert result["total"] == total and len(rows) == min(20, total - offset)
                (unit,) = result["range_on_hand_by_uom"]
                assert unit["uom"] == "EA" and Decimal(unit["qty"]) == total * 100
                keys = [(r["location_id"], r["identity_id"]) for r in rows]
                assert keys == sorted(set(keys))
                for row in rows:
                    assert row["owner_id"] == owner and row["warehouse_id"] == wh
                    assert (
                        Decimal(row["on_hand"]) == 100 and Decimal(row["reserved"]) == 0
                    )
                    assert row["other_locations"] == 24
                    for key in ("location_id", "product_id"):
                        if key in payload:
                            assert payload[key] == row[key]

            try:
                query(index, 6, False)
                barrier.wait()
            except BaseException:
                barrier.abort()
                raise
            for batch in range(10):
                seq = index * 10 + batch
                for mode in range(8):
                    try:
                        query(seq * 17 + mode, mode)
                    except Exception as exc:
                        errors.append((seq, mode, repr(exc)))
                code = f"{run}-{seq}"
                try:
                    doc = request(
                        "OUT-001",
                        dict(
                            order_no=code,
                            warehouse_id=wh,
                            owner_id=owner,
                            lines=[dict(product_id=products[seq], qty="1")],
                        ),
                    )
                    request(
                        "OUT-008", dict(order_id=doc["order_id"], reason="计划撤回")
                    )
                except Exception as exc:
                    errors.append((seq, "write", repr(exc)))
                done.append(seq)
                if len(done) % 12 == 0:
                    print(
                        "完成",
                        len(done),
                        "组",
                        len(errors),
                        "异常",
                        round(monotonic() - tag[0], 2),
                        errors[:1],
                        flush=True,
                    )
            return monotonic()

    with ThreadPoolExecutor(max_workers=12) as pool:
        elapsed = max(pool.map(worker, range(12))) - tag[0]
    rate = sum(map(len, times.values())) / elapsed
    print(run, elapsed, rate, len(errors), errors[:3], flush=True)
    valid = True
    for key, limit in [("read", 2.5), ("write", 3)]:
        t = sorted(times[key])
        median, p95, p99, maximum = [
            t[ceil(len(t) * p) - 1] for p in (0.5, 0.95, 0.99, 1)
        ]
        print(key, len(t), median, p95, p99, maximum, flush=True)
        valid &= p95 <= limit and p99 <= 5
    orders = list(
        db.scalars(select(OutboundOrder).where(OutboundOrder.order_no.startswith(run)))
    )
    assert {o.order_no: o.state for o in orders} == {
        f"{run}-{i}": "cancelled" for i in range(120)
    }
    assert all(
        o.warehouse_id == wh
        and o.owner_id == owner
        and o.created_by == f"staff{int(o.order_no.split('-')[1]) // 10}"
        for o in orders
    )
    assert db.scalar(select(func.count(StockLedger.id))) == 52000
    assert db.execute(
        select(
            func.count(),
            func.sum(StockBalance.on_hand),
            func.sum(StockBalance.reserved),
            func.sum(StockBalance.held),
        ).select_from(StockBalance)
    ).one() == (52000, 5026000, 0, 0)
    print("单据、余额、占用与流水已核对", flush=True)
    assert not errors and len(times["read"]) == 960 and len(times["write"]) == 240
    assert valid and rate >= 8


if __name__ == "__main__":
    assert "plantvolume" in database()
    with (
        Session(create_engine(database())) as db,
        instances(Path(os.environ["FFWMS_SAMPLE"])) as urls,
    ):
        pressure(db, urls)
