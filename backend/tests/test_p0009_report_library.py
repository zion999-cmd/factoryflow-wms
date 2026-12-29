"""End-to-end versions, duty races and revocation while rendering."""

import base64
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy import select, func
from factoryflow.domain.reporting import ReportRevision, ReportRun
from factoryflow.services import report_library as lib
from test_p00051_capability_http_matrix import scene, http, uniq, call
from test_p0007_receipt import start, accept
from test_p0008_duty import setup, send, ok, due
from test_p0008_receipt_access import accepted, refused, post, read, account, retain

RIGHTS = {"stock.read", "report.design", "schedule.read", "schedule.manage"}


def request(s, action, topic="balance", **values):
    return dict(
        warehouse_id=s["wh"].id,
        owner_id=s["ox"].id,
        topic=topic,
        action=action,
        **values,
    )


def new(s, topic="balance", share=False):
    return request(
        s,
        "save",
        topic,
        title=uniq("summary"),
        version=0,
        shared=share,
        archived=False,
        days=30,
        design=dict(
            topic=topic,
            view="summary",
            columns=["on_hand" if topic == "balance" else "actual"],
        ),
    )


def write(c, h, body):
    return accepted(c, h, lib.WRITE, body, uniq("report"))["data"]


def lookup(c, h, p):
    return ok(call(c, h, lib.READ, p))


def test_shared_visibility_and_private_files(db, scene):
    c, h, _, rec = start(db, scene)
    accept(c, h, rec, 2)
    _, role, a = account(db, scene, RIGHTS | {"report.publish", "inbound.read"})
    _, _, b = account(db, scene, RIGHTS | {"inbound.read"})
    p = new(scene, "inbound", True)
    assert post(c, b, lib.WRITE, p, uniq("denied")).status_code == 403
    entry = write(c, a, p)
    data = request(scene, "library", "inbound")
    shared = uniq("shared")
    assert accepted(c, b, lib.READ, data, shared)["data"]["rows"] == [entry]
    assert lookup(c, b, request(scene, "versions", "inbound"))["rows"] == []
    build = request(
        scene, "generate", "inbound", revision_id=entry["revision_id"], format="csv"
    )
    result = write(c, a, build)
    link = request(scene, "download", "inbound", run_id=result["run_id"])
    assert call(c, b, lib.READ, link).status_code == 404
    ref = uniq("file")
    file = accepted(c, a, lib.READ, link, ref)["data"]["file"]
    assert "2.0000" in base64.b64decode(file).decode()
    assert write(c, b, build)["run_id"] != result["run_id"]
    next_version = write(c, a, dict(p, shared=False, version=1))
    assert next_version["version"] == 2
    assert post(c, a, lib.WRITE, p, uniq("stale")).status_code == 409
    assert read(c, b, shared).status_code == 403
    assert not lookup(c, b, data)["rows"]
    assert post(c, b, lib.WRITE, build, uniq("deny")).status_code == 409
    assert len(lookup(c, a, request(scene, "versions", "inbound"))["rows"]) == 2
    write(c, a, dict(p, version=2, shared=False, archived=True))
    assert not lookup(c, a, data)["rows"]
    retain(db, role, (RIGHTS | {"inbound.read"}) - {"report.design"})
    refused(c, a, lib.READ, link, ref)
    retain(db, role, RIGHTS)
    refused(c, a, lib.READ, link, ref)
    assert call(c, a, lib.READ, request(scene, "runs", "inbound")).status_code == 403


def scheduled(db, s, minutes=10):
    c, _, worker, _, rule, _, _, _, service_role = setup(db, s)
    _, role, user = account(db, s, RIGHTS)
    entry = write(c, user, new(s))
    scope = dict(warehouse_id=s["wh"].id, owner_id=s["ox"].id, kind="r.balance")
    base = request(
        s,
        "preview",
        worker_id=rule["worker_id"],
        revision_id=entry["revision_id"],
        version=0,
        minutes=minutes,
        format="csv",
    )
    people = lookup(c, user, request(s, "workers"))
    assert rule["worker_id"] in [x["worker_id"] for x in people["rows"]]
    digest = lookup(c, user, base)["digest"]
    publish = dict(base, action="publish", digest=digest, reason="核对交接")
    assert (
        post(c, user, lib.WRITE, dict(publish, minutes=20), uniq("bad")).status_code
        == 409
    )
    job = write(c, user, publish)
    assert job["state"] == "active"
    poll = ok(send(c, worker, 3, scope))
    assert poll["schedule_id"] == job["schedule_id"]
    return c, user, role, worker, service_role, entry, dict(**scope, **poll)


@pytest.mark.parametrize("change", ["issuer", "worker", "pause"])
def test_during_render(db, scene, monkeypatch, change):
    c, u, role, w, service_role, entry, ticket = scheduled(db, scene)
    entered, go = Event(), Event()
    original = lib.produce

    def stopped(*a, **kw):
        result = original(*a, **kw)
        entered.set()
        assert go.wait(15)
        return result

    monkeypatch.setattr(lib, "produce", stopped)
    ref = uniq("tick")
    c2 = http(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        response = pool.submit(send, c2, w, 4, ticket, ref)
        try:
            assert entered.wait(15)
            if change == "issuer":
                retain(db, role, RIGHTS - {"report.design"})
            elif change == "worker":
                retain(db, service_role, {"schedule.run"})
            else:
                pause = request(
                    scene,
                    "pause",
                    revision_id=entry["revision_id"],
                    version=ticket["version"],
                    reason="停止",
                )
                assert write(c, u, pause)["state"] == "paused"
        finally:
            go.set()
        outcome = response.result(timeout=20)
    if change == "issuer":
        assert ok(outcome)["outcome"] == "attention"
    else:
        assert outcome.status_code == (403 if change == "worker" else 409)
    assert not db.scalar(
        select(func.count())
        .select_from(ReportRun)
        .where(ReportRun.revision_id == entry["revision_id"])
    )


@pytest.mark.parametrize("minutes", [0, 15])
def test_once_recurring_and_resume(db, scene, minutes):
    c, u, role, w, service_role, entry, ticket = scheduled(db, scene, minutes)
    result = accepted(c, w, "CAP-SCH-004", ticket, uniq("run"))["data"]
    assert result["outcome"] == "generated"
    assert result["state"] == ("active" if minutes else "paused")
    assert send(c, w, 4, ticket).status_code == 409
    assert not ok(
        send(c, w, 3, {k: ticket[k] for k in ("warehouse_id", "owner_id", "kind")})
    )
    (run,) = lookup(c, u, request(scene, "runs"))["rows"]
    assert run["run_id"] == result["evidence"]["run_id"]
    assert run["worker"] and run["total"] == 1
    target = dict(
        revision_id=entry["revision_id"], version=result["version"], reason="调整班次"
    )
    if minutes:
        target["version"] = write(c, u, request(scene, "pause", **target))["version"]
    resumed = write(c, u, request(scene, "resume", **target))
    assert resumed["state"] == "active"
    attempts = lookup(
        c, u, request(scene, "attempts", revision_id=entry["revision_id"])
    )
    assert [r["outcome"] for r in attempts["rows"]][-2:] == ["generated", "publish"]


def test_failed_commit_reuses_ticket_once(db, scene, monkeypatch):
    from factoryflow.services import duty

    c, u, _, w, _, entry, ticket = scheduled(db, scene)
    ref = uniq("recover")

    def fail(*a, **kw):
        raise RuntimeError("受控审计失败")

    with monkeypatch.context() as patch:
        patch.setattr(duty, "record_audit", fail)
        assert send(c, w, 4, ticket, ref).status_code == 500
    assert not lookup(c, u, request(scene, "runs"))["rows"]
    assert not db.scalar(
        select(func.count())
        .select_from(ReportRun)
        .where(ReportRun.revision_id == entry["revision_id"])
    )
    assert ok(
        send(c, w, 3, {k: ticket[k] for k in ("warehouse_id", "owner_id", "kind")})
    ) == {k: ticket[k] for k in ("schedule_id", "version")}
    accepted(c, w, "CAP-SCH-004", ticket, ref)
    assert len(lookup(c, u, request(scene, "runs"))["rows"]) == 1
