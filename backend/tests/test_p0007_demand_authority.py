"""跨系统需求。以两套实际认证身份接入，库存和占用走原有业务。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.domain.integration import DemandLink, Inbox
from factoryflow.domain.production import ProductionOrder
from factoryflow.identity import create_role, create_service_principal, grant_role, login, set_scopes
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked
from test_p0007_integration import CONFIG, EXCHANGE, PROCESS, READ, handle, later, ok, publish, send
from test_p0007_production import WRITE
from test_p0007_production_reservation import CLAIM, stock
from test_p0007_standard_mapping import document
from test_p0007_supply import READ as SIMULATE, scenario


def channel(db, scene, c, user, system):
    code, role = uniq(system), uniq("plan")
    _, secret = create_service_principal(db, code=code)
    create_role(db, code=role, permissions={"integration.exchange"})
    grant_role(db, code=code, role_code=role)
    wh, owner = scene["wh"], scene["ox"]
    set_scopes(db, code=code, warehouse_ids={wh.id}, owner_ids={owner.id})
    db.commit()
    token = login(db, code=code, password=secret)["access_token"]
    db.commit()
    key = dict(warehouse_id=wh.id, owner_id=owner.id, kind="production")
    msg = document(source=code, warehouse=wh.code, owner=owner.code, message_id=system+"-1",
                   external_ref=system+"-008", correlation_id="PLAN-0008")
    msg["data"]["destination"] = scene["bin"].code
    msg["data"]["lines"][0].update(unit="EA", required_qty="2", material=scene["product"].sku)
    return c, user, {"Authorization": f"Bearer {token}"}, key, msg, role


def orders(db, scene):
    db.expire_all()
    return list(db.scalars(select(ProductionOrder).filter_by(warehouse_id=scene["wh"].id)
                           .order_by(ProductionOrder.id)))


def released(c, user, job):
    return ok(c, user, WRITE, dict(action="release", order_id=job.id, version=job.version))


def claim(c, user, job):
    return ok(c, user, CLAIM, dict(action="reserve", order_id=job["id"], version=job["version"]))


def projection(c, user, scene):
    row, = ok(c, user, SIMULATE, scenario(scene))["rows"]
    return tuple(D(row[k]) for k in ("production", "available", "reserved", "gap"))


def entry(msg, demand="000008", role="authority"):
    return dict(external_ref=msg["external_ref"], demand_id=demand, role=role)


def register(link, *links, version=0):
    c, user, _, key, msg, _ = link
    publish(c, user, key, msg, version, mapping={"demand_links": list(links)} if links else {})


def pair(db, scene):
    c, user = http(db), operator(db, scene)
    _stocked(db, c, user, scene, 10)
    return [channel(db, scene, c, user, label) for label in ("ERP", "MES")]


def detail(link, msg):
    return ok(*link[:2], READ, dict(link[3], action="detail", peer=msg["source"], message_id=msg["message_id"]))


def test_two_feeds_one_requirement(db, scene):
    a, b = pair(db, scene)
    c, user = a[:2]
    register(a, entry(a[4]))
    register(b, entry(b[4], role="reference"))
    start = stock(db, scene)
    for link in (b, a):
        msg = link[4]
        assert not send(link, msg)["duplicate"]
        assert send(link, msg)["duplicate"]
        expected = "executed" if link is a else "rejected"
        assert handle(link, msg)["state"] == expected
        assert send(link, msg) == dict(kind="production", message_id=msg["message_id"],
                                       state=expected, duplicate=True)
        view = detail(link, msg)
        assert view["demand"]["demand_id"] == "000008"
        assert view["envelope"]["external_ref"] == msg["external_ref"]
        assert len(view["events"]) == 1
        if link is b:
            assert view["reason"] == "DEMAND_REFERENCE" and view["result"] is None
            assert view["authority"]["number"] is None
            assert view["events"][0]["payload"]["data"]["feedback"] is None
            assert not orders(db, scene)
    job, = orders(db, scene)
    assert detail(b, b[4])["authority"] == dict(source=a[4]["source"], external_ref="ERP-008",
                                               revision=1, number=job.order_no)
    active = released(c, user, job)
    assert projection(c, user, scene) == (2, 10, 0, 0)
    claim(c, user, active)
    for _ in range(2):
        assert projection(c, user, scene) == (0, 8, 2, 0)
        assert stock(db, scene) == (10, 2, start[2])


def test_same_external_number_and_contents_different_requirements(db, scene):
    a, b = pair(db, scene)
    b[4].update(external_ref=a[4]["external_ref"], message_id=a[4]["message_id"])
    for link, key in [(a, "08"), (b, "8")]:
        register(link, entry(link[4], key))
        send(link, link[4])
        assert handle(link, link[4])["state"] == "executed"
    jobs = [released(*a[:2], job) for job in orders(db, scene)]
    assert len(jobs) == 2
    assert projection(*a[:2], scene) == (4, 10, 0, 2)
    for job in jobs:
        claim(*a[:2], job)
    assert projection(*a[:2], scene) == (0, 6, 4, 2)


def test_unverified_cannot_execute_even_if_accepted_before_second_channel(db, scene):
    a, b = pair(db, scene)
    register(a)
    send(a, a[4])
    register(b)
    send(b, b[4])
    for link in (a, b):
        assert handle(link, link[4])["state"] == "waiting"
        assert detail(link, link[4])["reason"] == "DEMAND_UNVERIFIED"
    assert not orders(db, scene)
    assert stock(db, scene)[:2] == (10, 0)
    register(b, entry(b[4]), version=1)
    register(a, entry(a[4], role="reference"), version=1)
    assert handle(a, a[4], 2)["state"] == "rejected"
    assert handle(b, b[4], 2)["state"] == "executed"
    job, = orders(db, scene)
    assert job.order_no == detail(b, b[4])["result"]["number"]


def proposal(link, links, version=0):
    msg = link[4]
    return dict(link[3], action="preview", peer=msg["source"], enabled=True, version=version, sample=msg,
                negative=dict(msg, schema_version="1.1"), mapping={"demand_links": links})


def test_conflicting_authority_stale_preview_scope_and_restore(db, scene):
    a, b = pair(db, scene)
    c, user = a[:2]
    preview = proposal(b, [entry(b[4])])
    same = ok(c, user, READ, preview)
    different = proposal(b, [entry(b[4], "other")])
    stale = ok(c, user, READ, different)
    register(a, entry(a[4]))
    for request, proof in [(preview, same), (different, stale)]:
        commit = dict(request, action="publish", digest=proof["digest"], note="提交前发生变更")
        assert call(c, user, CONFIG, commit).status_code == 409
    assert call(c, user, READ, preview).status_code == 409
    assert call(c, user, READ, proposal(a, [entry(a[4], "other")], 1)).status_code == 409
    assert call(c, user, READ, proposal(b, [entry(b[4], "missing", "reference")])).status_code == 409
    assert call(c, user, READ, proposal(b, [entry(b[4], "1"), entry(b[4], "2")])).status_code == 422
    assert call(c, user, READ, proposal(b, [entry(b[4], "2"), dict(entry(b[4], "2"),
                                                                external_ref="003")])).status_code == 409
    low = operator(db, scene, permissions={"integration.read", "production.read"})
    assert call(c, low, READ, different).status_code == 403
    assert call(c, b[2], READ, different).status_code == 404
    assert call(c, user, READ, dict(different, owner_id=scene["oy"].id)).status_code == 404
    assert not orders(db, scene)
    register(b)
    register(b, entry(b[4], role="reference"), version=1)
    publish(c, user, b[3], b[4], 2, restore=1)
    assert call(c, b[2], EXCHANGE, dict(b[3], action="accept", message=dict(b[4], demand_id="fake"))).status_code == 422
    send(b, b[4])
    assert handle(b, b[4])["state"] == "rejected"
    assert detail(b, b[4])["demand"] == {"role": "reference", "demand_id": "000008", "mapping_version": 2}
    assert len(list(db.scalars(select(DemandLink).filter_by(warehouse_id=scene["wh"].id)))) == 2
    assert not orders(db, scene)


def change(link, revision=2):
    msg = link[4]
    return later(msg, revision, action="revise", data=dict(msg["data"], reason="补齐用量",
                        lines=[dict(msg["data"]["lines"][0], required_qty="3")]))


def test_cannot_revise_or_cancel_through_reference_or_replace_revision(db, scene):
    a, b = pair(db, scene)
    register(a, entry(a[4]))
    register(b, entry(b[4], role="reference"))
    revise = change(a)
    send(a, revise)
    assert handle(a, revise)["state"] == "waiting"
    send(a, a[4])
    assert handle(a, a[4])["state"] == "executed"
    for foreign in [later(b[4], 3, action="cancel", data={"reason": "转发撤单"}), change(b), b[4]]:
        send(b, foreign)
        assert handle(b, foreign)["state"] == "rejected"
        assert detail(b, foreign)["events"][0]["payload"]["data"]["reason"] == "DEMAND_REFERENCE"
    job, = orders(db, scene)
    assert (job.version, job.state, job.lines[0].qty) == (1, "draft", 2)
    assert handle(a, revise, 2)["state"] == "executed"
    job, = orders(db, scene)
    assert (job.version, job.lines[0].qty) == (2, 3)
    cancel = later(a[4], 3, action="cancel", data={"reason": "主报撤销"})
    send(a, cancel)
    assert handle(a, cancel)["state"] == "executed"
    job, = orders(db, scene)
    assert (job.state, job.version) == ("cancelled", 3)
    assert detail(b, b[4])["authority"]["revision"] == 3
    assert stock(db, scene)[:2] == (10, 0)


def test_concurrent_submissions_lock_recheck_and_atomic_failure(db, scene, engine, monkeypatch):
    from time import monotonic
    from sqlalchemy import text
    from factoryflow.services import document_review_service, integration_execution

    a, b = pair(db, scene)
    register(a, entry(a[4]))
    register(b, entry(b[4], role="reference"))
    gate = Barrier(2)

    def deliver(link):
        gate.wait(timeout=20)
        return send(link, link[4])["state"]

    with ThreadPoolExecutor(2) as workers:
        assert list(workers.map(deliver, (a, b))) == ["received", "received"]
    cmd = dict(a[3], action="process", peer=a[4]["source"], message_id=a[4]["message_id"],
               version=1, note="核对主报")
    with monkeypatch.context() as m:
        def interrupt(*args):
            raise RuntimeError("未生成回执")
        m.setattr(integration_execution, "_emit", interrupt)
        assert call(*a[:2], PROCESS, cmd).status_code == 500
    assert not orders(db, scene)
    assert detail(a, a[4])["events"] == [] and detail(a, a[4])["version"] == 1
    assert stock(db, scene)[:2] == (10, 0)
    # 独立连接仅持 advisory 锁。两个请求均到达锁后才释放，未持有未提交行写锁。
    with ThreadPoolExecutor(2) as workers:
        document_review_service._lock(db, scene["wh"].id)
        pid = db.scalar(text("select pg_backend_pid()"))
        try:
            futures = [workers.submit(handle, link, link[4]) for link in (a, b)]
            with engine.connect() as observer:
                deadline = monotonic()+20
                while observer.scalar(text("""
                    SELECT count(*) FROM pg_stat_activity
                    WHERE datname=current_database() AND :pid = ANY(pg_blocking_pids(pid))
                    AND wait_event_type='Lock' AND query LIKE '%pg_advisory_xact_lock(%'
                """), dict(pid=pid)) != 2:
                    observer.rollback()
                    assert monotonic() < deadline, "未观测到两个真实等待者"
        finally:
            db.rollback()
        assert [f.result(timeout=20)["state"] for f in futures] == ["executed", "rejected"]
    job, = orders(db, scene)
    claim(*a[:2], released(*a[:2], job))
    assert projection(*a[:2], scene) == (0, 8, 2, 0)
    assert call(*a[:2], PROCESS, cmd).status_code == 409
    assert stock(db, scene)[:2] == (10, 2)


def test_unclassified_live_order_and_new_source_do_not_compete(db, scene):
    a, b = pair(db, scene)
    register(a)
    send(a, a[4])
    assert handle(a, a[4])["state"] == "executed"
    job, = orders(db, scene)
    claim(*a[:2], released(*a[:2], job))
    held = stock(db, scene)
    register(b, entry(b[4], "other"))
    send(b, b[4])
    assert handle(b, b[4])["state"] == "waiting"
    assert detail(b, b[4])["reason"] == "DEMAND_LEGACY"
    assert call(*a[:2], READ, proposal(a, [entry(a[4], "other", "reference")], 1)).status_code == 409
    assert stock(db, scene) == held
    register(a, entry(a[4]), version=1)
    assert handle(b, b[4], 2)["state"] == "executed"
    assert [job.state for job in orders(db, scene)] == ["released", "draft"]
    assert stock(db, scene) == held


def test_revocation_and_wrong_owner_do_not_leave_effects(db, scene):
    from factoryflow.identity import revoke_role

    a, b = pair(db, scene)
    c, user = a[:2]
    register(a, entry(a[4]))
    register(b, entry(b[4], role="reference"))
    send(a, a[4])
    low = operator(db, scene, permissions={"integration.read", "production.read", "integration.process"})
    cmd = dict(a[3], action="process", peer=a[4]["source"], message_id=a[4]["message_id"],
               version=1, note="来源复核")
    assert call(c, low, PROCESS, cmd).status_code == 403
    assert call(c, user, PROCESS, dict(cmd, owner_id=scene["oy"].id)).status_code == 404
    revoke_role(db, code=a[4]["source"], role_code=a[5])
    db.commit()
    assert call(c, user, PROCESS, cmd).status_code == 403
    assert not orders(db, scene)
    view = detail(a, a[4])
    assert view["version"] == 1 and view["state"] == "received" and not view["events"]
    assert stock(db, scene)[:2] == (10, 0)
