"""企业原因必选、仓内策略独立审批。"""

from factoryflow.approvals import lookup_command
from factoryflow.services import definition_service as definitions
from test_p00051_capability_http_matrix import scene, uniq, operator, http
from test_p0008_receipt_access import accepted, account, post, refused, retain
from test_p0007_inventory_protection import CHANGE, freeze, stock
from test_p0009_business_reasons import prepare, policy as change
from test_p0009_flow_rules import designer, reviewer
from test_p0009_flow_runtime import plan_for, request, detail, vote
from test_p00065_runtime import station, ROOT
from test_p0008_route import route_data
from test_p0008_strategy import WRITE, target

READ = "CAP-CFG-001"
EDIT = "CAP-CFG-002"
STRATEGY = "CAP-RES-015"


def config(db, scene):
    return account(db, scene, ["config.manage", "masterdata.read", "*.global"])[2]


def test_requirement(db, scene):
    c, h, role, data, key, body = prepare(db, scene)
    rights = ["config.manage", "masterdata.read", "*.global"]
    _, editor_role, cfg = account(db, scene, rights)
    legacy = freeze(data, 1)
    old = uniq("prior")
    result = accepted(c, h, CHANGE, legacy, old)
    assert "business_reason" not in result
    group = key["group"]
    stale = change(c, cfg, group, True)
    extra = dict(group=group, code=uniq("other"))
    accepted(c, cfg, EDIT, dict(extra, action="create", name="要复核"), uniq("create"))
    assert post(c, cfg, EDIT, stale, uniq("prior")).status_code == 409
    rule = change(c, cfg, group, True)
    set_ref = uniq("mode")
    accepted(c, cfg, EDIT, rule, set_ref)
    try:
        retain(db, editor_role, ["config.manage", "*.global"])
        refused(c, cfg, EDIT, rule, set_ref)
        retain(db, editor_role, rights)
        new = uniq("missing")
        assert post(c, h, CHANGE, legacy, new).status_code == 409
        wrong = operator(
            db, scene, permissions=["count.write", "masterdata.read"], owner=scene["oy"].id
        )
        assert post(c, wrong, CHANGE, body, uniq("scope")).status_code == 404
        assert post(c, wrong, EDIT, rule, uniq("access")).status_code == 404
        for ref, status in [
            ("损坏", 400),
            (dict(key, version=2), 409),
            (dict(code="UNKNOWN", group=group, version=1), 409),
            (dict(key, group="reason.cancel", version=1), 400),
        ]:
            assert (
                post(c, h, CHANGE, dict(legacy, business_reason=ref), uniq("bad")).status_code
                == status
            )
        assert lookup_command(db, new) is None
        assert accepted(c, h, CHANGE, legacy, old) == result
        assert post(c, cfg, EDIT, rule, uniq("stale")).status_code == 409
        good = uniq("good")
        receipt = accepted(c, h, CHANGE, body, good)
        assert receipt["business_reason"]["name"] == "包装受潮"
        definitions.set_active(db, **key, expected_version=1, active=False, actor="config")
        db.commit()
        assert post(c, h, CHANGE, body, uniq("stale")).status_code == 409
        assert post(c, h, CHANGE, legacy, uniq("missing")).status_code == 409
        assert accepted(c, h, CHANGE, body, good) == receipt
        assert stock(db, data) == (10, 4, 0, [])
    finally:
        accepted(c, cfg, EDIT, change(c, cfg, group, False), uniq("off"))
    accepted(c, h, CHANGE, legacy, uniq("optional"))
    assert stock(db, data) == (10, 5, 0, [])


def test_approval_topic(db, scene, designer):
    c = http(db)
    h = operator(db, scene, permissions=[*WRITE, "approval.read", "approval.decide"])
    data = route_data(db, scene)
    d = designer("strategy")
    reviewer1 = reviewer(db, scene)
    d.publish(plan_for("strategy", reviewer1[3]))
    assert post(c, h, STRATEGY, data, uniq("raw")).status_code == 409

    area = target(scene)
    key = dict(area, product_id=data["product_id"], action="route")

    def get():
        return accepted(c, h, "CAP-RES-013", key, uniq("read"))["route"]

    assert get()["version"] == 0
    payload = preview(c, h, data)
    before = get()
    req = request(c, h, STRATEGY, payload)
    document = detail(c, h, req)
    assert document["strategy_impact"]["before"] == before
    assert get() == before
    signer = reviewer1[2]
    v = document["flow"]["version"]
    assert vote(c, h, req, v).status_code == 403
    assert vote(c, signer, req, v).json()["status"] == "approved"
    assert get() == before
    bad = dict(payload)
    bad.pop("putaway_zone")
    assert execute(c, h, bad, req).status_code == 409
    ref = uniq("publish")
    published = execute(c, h, payload, req, ref)
    assert published.status_code == 200, published.text[:180]
    assert execute(c, h, payload, req, ref).json()["replayed"]
    assert execute(c, h, payload, req).status_code == 409
    assert get() == document["strategy_impact"]["after"]
    assert detail(c, h, req)["flow"]["state"] == "done"
    rows = accepted(
        c,
        operator(db, scene, permissions=["stock.read", "approval.read"]),
        "CAP-AUD-003",
        dict(area, action="events", topic="approval"),
        uniq("events"),
    )["rows"]
    by_title = {e["title"]: e for e in rows}
    assert "流程办理" in by_title
    for child, parent in [
        ("仓储策略正式发布", "使用批准凭证"),
        ("使用批准凭证", "审批决定"),
        ("审批决定", "提交审批"),
    ]:
        assert by_title[child]["parent_key"] == by_title[parent]["event_key"]
    assert by_title["仓储策略正式发布"]["detail"]["version"] == 1


def preview(c, h, data):
    query = dict(
        warehouse_id=data["warehouse_id"],
        owner_id=data["owner_id"],
        action="preview_change",
        change=data,
    )
    result = accepted(c, h, "CAP-RES-013", query, uniq("preview"))
    return dict(data, impact_digest=result["impact_digest"], rule_version=result["rule_version"])


def execute(c, h, data, approval, ref=None):
    return c.post(
        "/v1/capabilities/" + STRATEGY,
        headers=h,
        json=dict(payload=data, approval_token=approval, command_ref=ref or uniq("set")),
    )


def test_strategy_rejection_revocation_and_pinned_release(db, scene, designer):
    c = http(db)
    _, role, h = account(db, scene, WRITE)
    other = operator(db, scene, permissions=WRITE)
    d = designer("strategy")
    signer, signed_role, approval, seat = reviewer(db, scene)
    original = dict(target(scene), action="set_config", expected_version=0, enabled=True)
    prior = preview(c, h, original)
    assert prior["rule_version"] == 0
    d.publish(plan_for("strategy", seat))
    assert post(c, h, STRATEGY, prior, uniq("stale")).status_code == 409
    plan = preview(c, h, original)
    for back in (True, False):
        req = request(c, h, STRATEGY, plan)
        version = detail(c, h, req)["flow"]["version"]
        assert vote(c, approval, req, version, approve=False, send_back=back).status_code == 200
        assert detail(c, h, req)["flow"]["state"] == ("returned" if back else "rejected")
        assert execute(c, h, plan, req).status_code == 400
    req = request(c, h, STRATEGY, plan)
    detail1 = detail(c, h, req)
    d.publish(plan_for("strategy", reviewer(db, scene)[3]))
    res = c.post("/v1/approvals", headers=h, json=dict(capability_id=STRATEGY, payload=plan))
    assert res.status_code == 409
    assert vote(c, approval, req, detail1["flow"]["version"]).json()["status"] == "approved"
    assert execute(c, other, plan, req).status_code == 404
    retain(db, role, ["stock.read"])
    assert execute(c, h, plan, req).status_code == 404
    retain(db, role, WRITE)
    retain(db, signed_role, ["approval.read"])
    cmd = uniq("revoked")
    assert execute(c, h, plan, req, cmd).status_code == 409
    assert lookup_command(db, cmd) is None
    assert detail(c, h, req)["status"] == "approved"
    assert (
        accepted(c, h, "CAP-RES-013", dict(target(scene), action="get_config"), uniq("read"))[
            "strategy"
        ]["version"]
        is None
    )
    retain(db, signed_role, ["approval.read", "approval.decide"])
    assert execute(c, h, plan, req, cmd).status_code == 200
    assert detail(c, h, req)["status"] == "consumed"


def test_parallel_publication_under_both_locks(db, engine, scene, designer):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import text
    from time import monotonic
    from factoryflow.services.locks import acquire_scope_lock, ADMIN_LOCK_NS

    c = http(db)
    h = operator(db, scene, permissions=WRITE)
    d = designer("strategy")
    _, _, approval, seat = reviewer(db, scene)
    d.publish(plan_for("strategy", seat))
    data = route_data(db, scene)
    plan = preview(c, h, data)
    first, second = [request(c, h, STRATEGY, plan) for _ in range(2)]
    for req in (first, second):
        version = detail(c, h, req)["flow"]["version"]
        assert vote(c, approval, req, version).json()["status"] == "approved"
    acquire_scope_lock(db, data["warehouse_id"])
    pid = db.scalar(text("select pg_backend_pid()"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(execute, c, h, plan, key) for key in (first, second)]
        try:
            with engine.connect() as monitor:
                end = monotonic() + 20
                while not monitor.scalar(
                    text("""
                    select exists(select from pg_locks a join pg_locks b
                     on b.database=a.database and a.pid=any(pg_blocking_pids(b.pid))
                    where a.database=(select oid from pg_database where datname=current_database())
                      and :holder=any(pg_blocking_pids(a.pid)) and a.locktype='advisory'
                      and not a.granted and not b.granted and b.classid=:ns)"""),
                    {"holder": pid, "ns": ADMIN_LOCK_NS},
                ):
                    monitor.rollback()
                    assert monotonic() < end
        finally:
            db.rollback()
        results = [job.result() for job in jobs]
    assert sorted(r.status_code for r in results) == [200, 409]
    assert sorted(detail(c, h, k)["status"] for k in (first, second)) == ["approved", "consumed"]
    history = accepted(
        c,
        h,
        "CAP-RES-013",
        dict(target(scene), action="route_history", product_id=data["product_id"]),
        uniq("history"),
    )
    assert history["total"] == 1


def test_delegation_and_copilot_recheck_at_return_confirmation(db, scene, station):
    from sqlalchemy import select
    from factoryflow.domain.returns import ReturnOrder
    from test_p00051_third_review import _delegated_agent
    from test_p00065_rework import offer
    from test_p0007_reverse import shipped, request as rma, _stocked

    c, h, seq, ask, act, read, _ = station
    cfg = config(db, scene)
    _stocked(db, c, h, scene)
    one = rma(scene, *shipped(db, c, h, scene))
    parent = read("/v1/auth/me")["principal_id"]
    _, agent = _delegated_agent(
        db, scene, user_code=parent, permissions={"return.write", "masterdata.read", "stock.read"}
    )
    key = "CAP-RET-001"
    for user in [h, agent]:
        assert (
            offer(
                c,
                user,
                [
                    dict(
                        key=STRATEGY,
                        payload=dict(
                            target(scene), action="set_config", enabled=True, expected_version=0
                        ),
                    )
                ],
                ref=uniq("illegal"),
            ).status_code
            == 422
        )
    job = offer(c, h, [dict(key=key, payload=one)], ref=uniq("local")).json()
    path = ROOT + "/jobs/" + job["id"]
    assert read(path)["state"] == "waiting_confirmation"
    delegated = offer(c, agent, [dict(key=key, payload=one)], ref=uniq("remote")).json()
    assert delegated["state"] == "waiting_confirmation"
    remote = ROOT + "/jobs/" + delegated["id"]
    (item,) = read(ROOT + "/reviews")
    decision = c.post(
        ROOT + "/reviews/" + delegated["id"],
        headers=h,
        json=dict(accept=True, revision=item["revision"], digest=item["digest"]),
    )
    assert decision.status_code == 200
    group = "reason.return"
    option = dict(group=group, code=uniq("CUSTOMER"))
    accepted(c, cfg, EDIT, dict(option, action="create", name="退回原货"), uniq("create"))
    accepted(c, cfg, EDIT, change(c, cfg, group, True), uniq("enable"))
    try:
        assert act(path, "confirm").status_code == 200
        assert read(path)["steps"][0]["status"] == "failed"
        response = c.post(
            remote + "/resume", headers=agent, json=dict(revision=decision.json()["revision"])
        )
        assert response.status_code == 200
        assert c.get(remote, headers=agent).json()["steps"][0]["status"] == "failed"
        stored = select(ReturnOrder).filter_by(order_no=one["order_no"])
        assert not db.scalar(stored)
        proper = dict(one, business_reason=dict(option, version=1))
        job = offer(c, h, [dict(key=key, payload=proper)], ref=uniq("proper")).json()
        path = ROOT + "/jobs/" + job["id"]
        assert act(path, "confirm").status_code == 200
        assert read(path)["state"] == "succeeded"
        assert db.scalar(stored).shipment_id == one["shipment_id"]
    finally:
        accepted(c, cfg, EDIT, change(c, cfg, group, False), uniq("disable"))
