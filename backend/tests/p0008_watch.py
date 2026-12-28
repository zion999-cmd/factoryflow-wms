"""Start after initial pytest fixture in a dedicated plantwatch database. No artificial clock."""

import os
import sys
import subprocess
from datetime import timedelta
from pathlib import Path
from threading import Event
from time import monotonic
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from factoryflow.domain.schedules import Record, Schedule
from factoryflow.domain.alerts import Alert
from factoryflow.domain.models import StockLedger
from factoryflow.identity import (
    create_role,
    create_service_principal,
    grant_role,
    set_scopes,
    revoke_role,
)
from test_p00051_capability_http_matrix import scene, operator, http  # noqa: F401
from test_p0007_alerts import case  # noqa: F401
from test_p0008_duty import send, ok, publish
from p0008_live import database, instances, stop


def test_policy(db, scene, case):  # noqa: F811
    database()
    c, _, _, _, _, area, _ = case
    scope = dict(
        warehouse_id=area["warehouse_id"], owner_id=area["owner_id"], kind="risk.short"
    )
    a, secret = create_service_principal(db, code="watch")
    rights = {"schedule.run", "alert.read", "alert.scan", "stock.read"}
    create_role(db, code="watcher", permissions=rights)
    grant_role(db, code="watch", role_code="watcher")
    set_scopes(
        db,
        code="watch",
        warehouse_ids={scope["warehouse_id"]},
        owner_ids={scope["owner_id"]},
    )
    db.commit()
    folder = Path(os.environ["FFWMS_REHEARSAL"])
    with (folder / "key").open("x") as f:
        os.chmod(f.name, 0o600)
        f.write(secret)
    manager = operator(
        db,
        scene,
        permissions=(rights - {"schedule.run"})
        | {"alert.configure", "schedule.read", "schedule.manage"},
    )
    (row,) = ok(send(c, manager, 1, dict(scope, action="sources")))["rows"]
    job = publish(
        c,
        manager,
        dict(
            scope,
            source_id=row["source_id"],
            worker_id=a.id,
            dispatch=False,
            minutes=1,
            version=0,
        ),
    )
    assert job["version"] == 1


def watch(db, folder, urls):
    (row,) = db.scalars(select(Schedule))
    processes = []

    def start(index):
        home = folder / ("client" + str(len(processes)))
        home.mkdir(mode=0o700)
        command = [
            sys.executable,
            "../tools/wms-ops/duty_worker.py",
            "--warehouse",
            str(row.warehouse_id),
            "--owner",
            str(row.owner_id),
            "--kind",
            row.kind,
            "--idle",
            "5",
        ]
        with (home / "worker.log").open("xb") as log:
            worker = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=dict(
                    HOME=str(home),
                    PATH=os.environ["PATH"],
                    FFWMS_HOME=str(home),
                    FFWMS_URL=urls[index],
                    FFWMS_DUTY_USER="watch",
                    FFWMS_DUTY_SECRET_FILE=str(folder / "key"),
                ),
            )
        processes.append(worker)
        print("启动值守", worker.pid, flush=True)
        return worker

    began = monotonic()
    initial, a, b = None, None, None
    restarted = None
    prior = 1
    limit = began + 2100
    try:
        a, b = start(0), start(1)
        db.rollback()
        while True:
            assert monotonic() < limit
            db.expire_all()
            results = list(db.scalars(select(Record).order_by(Record.version)))
            assert [r.version for r in results] == list(range(1, len(results) + 1))
            assert a.poll() is None and b.poll() is None
            assert row.state == "active" and row.failures == 0
            for record in results[prior:]:
                lag = (record.recorded_at - record.due_at).total_seconds()
                assert record.outcome == "scanned" and record.actor == "watch"
                assert record.evidence["scan"] == dict(
                    created=int(record.version == 2), matches=1, version=1
                )
                print(
                    record.version,
                    record.recorded_at.isoformat(),
                    round(lag, 3),
                    record.evidence,
                    flush=True,
                )
                assert lag >= 0
                if record.version == 5:
                    assert (
                        restarted is not None
                        and record.evidence["missed"] >= 1
                        and monotonic() - restarted <= 120
                    )
                else:
                    assert lag <= 60 and record.evidence["missed"] == 0
                prior = record.version
                assert db.scalar(select(func.count(Alert.id))) == 1 and not db.scalar(
                    select(StockLedger.id)
                )
                if prior == 2:
                    initial = record.recorded_at
                    stop(a)
                    a = start(0)
                elif prior == 4:
                    stop(a)
                    stop(b)
                    missed = row.due_at + timedelta(seconds=62)
                    db.rollback()
                    while True:
                        now = db.scalar(select(func.clock_timestamp()))
                        db.rollback()
                        if now >= missed:
                            break
                        assert monotonic() < limit
                        Event().wait(2)
                    restarted = monotonic()
                    a, b = start(0), start(1)
                if initial and record.recorded_at - initial >= timedelta(minutes=30):
                    revoke_role(db, code="watch", role_code="watcher")
                    db.commit()
                    from factoryflow.domain.models import Warehouse
                    from factoryflow.domain.masterdata import Owner

                    lead = operator(
                        db,
                        dict(
                            wh=db.get(Warehouse, row.warehouse_id),
                            ox=db.get(Owner, row.owner_id),
                        ),
                        permissions={
                            "alert.read",
                            "alert.scan",
                            "stock.read",
                            "alert.configure",
                            "schedule.read",
                            "schedule.manage",
                        },
                    )
                    result = send(
                        http(db),
                        lead,
                        2,
                        dict(
                            action="pause",
                            kind=row.kind,
                            schedule_id=row.id,
                            warehouse_id=row.warehouse_id,
                            owner_id=row.owner_id,
                            version=prior,
                            reason="主管接管",
                        ),
                    )
                    assert result.status_code == 200, result.text
                    db.expire_all()
                    assert row.state == "paused" and row.version == prior + 1
                    print("主管已暂停", row.version, flush=True)
                    return
            db.rollback()
            Event().wait(3)
    finally:
        for proc in processes:
            if proc.poll() is None:
                stop(proc)


if __name__ == "__main__":
    folder = Path(os.environ["FFWMS_REHEARSAL"])
    with Session(create_engine(database())) as db, instances(folder) as urls:
        watch(db, folder, urls)
