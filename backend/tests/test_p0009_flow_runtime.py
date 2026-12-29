"""真实审批、原业务执行、流程版本与职责分离。"""

# ruff: noqa: F401,F811
from sqlalchemy import select
from factoryflow.domain.models import StockLedger, StockBalance
from factoryflow.approvals import ApprovalRequest
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p0009_flow_rules import designer, reviewer, template, retain
from test_p0009_flow_graph import node, edge
from test_p0007_counting_closure import world
import test_p0007_counting_closure as counting
import test_p0008_opening as opening
import test_p0007_incidents as incidents
import test_p0008_access as access
from test_p00051_lifecycle_api import admin
from test_p0008_access import jobs


def request(c, h, key, payload):
    response = c.post(
        "/v1/approvals", headers=h, json=dict(capability_id=key, payload=payload)
    )
    assert response.status_code == 200, response.text[:256]
    return response.json()["approval_id"]


def detail(c, h, key):
    r = c.get("/v1/approvals/" + key, headers=h)
    assert r.status_code == 200
    return r.json()


def vote(c, h, key, version, approve=True, **options):
    return c.post(
        "/v1/approvals/" + key + "/decide",
        headers=h,
        json=dict(
            approve=approve, flow_version=version, note="核对原始凭证", **options
        ),
    )


def plan_for(topic, *assignees):
    drawing = template(topic)
    drawing["nodes"][1]["seats"] = list(assignees)
    return drawing


def test_opening_multi_step_pinned_and_consumed(db, scene, designer):
    c, h, data = opening.setup(db, scene)
    d = designer("opening")
    a, b, last = [reviewer(db, scene) for _ in range(3)]
    drawing = plan_for("opening", last[3])
    drawing["nodes"].append(
        node("joint", "approval", join="all", seats=[a[3], b[3]], minutes=10)
    )
    drawing["edges"][:1] = [edge("start", "joint"), edge("joint", "sign")]
    published = d.publish(drawing)
    plan = dict(data, digest=opening.ok(call(c, h, opening.PREVIEW, data))["digest"])
    key = request(c, h, opening.KEY, plan)
    current = detail(c, a[2], key)["flow"]
    assert current["revision"] == published["version"] and len(current["pending"]) == 2
    version = current["version"]
    assert vote(c, last[2], key, None).status_code == 409
    assert vote(c, last[2], key, version).status_code == 403
    assert vote(c, a[2], key, version).json()["status"] == "requested"
    assert vote(c, b[2], key, version).status_code == 409
    assert opening.execute(c, h, plan, key).status_code == 400
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=scene["wh"].id))
    d.publish(plan_for("opening", a[3]))
    current = detail(c, b[2], key)["flow"]
    assert current["revision"] == published["version"] and len(current["pending"]) == 1
    assert vote(c, a[2], key, current["version"]).status_code == 403
    assert vote(c, b[2], key, current["version"]).json()["status"] == "requested"
    last_step = detail(c, last[2], key)["flow"]
    assert last_step["title"] == "独立签核"
    r = vote(c, last[2], key, last_step["version"])
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert detail(c, h, key)["flow"]["state"] == "waiting"
    ref = uniq("execute")
    opening.ok(opening.execute(c, h, plan, key, ref))
    assert opening.execute(c, h, plan, key, ref).json()["replayed"]
    after = detail(c, h, key)
    assert after["status"] == "consumed" and after["flow"]["state"] == "done"
    assert [r["actor"] for r in after["flow"]["history"] if r["action"] == "agree"] == [
        a[0],
        b[0],
        last[0],
    ]
    assert (
        db.scalar(
            select(StockBalance.on_hand).filter_by(product_id=scene["product"].id)
        )
        == 12
    )


def test_return_resubmit_and_revoked_membership(db, scene, designer):
    c, h, data = opening.setup(db, scene)
    a, b = reviewer(db, scene), reviewer(db, scene)
    d = designer("opening")
    rule = plan_for("opening", a[3], b[3])
    rule["nodes"][1]["join"] = "any"
    d.publish(rule)
    plan = dict(data, digest=opening.ok(call(c, h, opening.PREVIEW, data))["digest"])
    key = request(c, h, opening.KEY, plan)
    version = detail(c, h, key)["flow"]["version"]
    assert (
        vote(c, a[2], key, version, False, send_back=True).json()["status"]
        == "rejected"
    )
    assert detail(c, h, key)["flow"]["state"] == "returned"
    assert opening.execute(c, h, plan, key).status_code == 400
    later = request(c, h, opening.KEY, plan)
    current = detail(c, h, later)["flow"]
    retain(db, a[1], ["approval.read"])
    assert vote(c, a[2], later, current["version"]).status_code == 403
    assert vote(c, b[2], later, current["version"]).json()["status"] == "approved"
    assert c.post("/v1/approvals/" + later + "/revoke", headers=h).status_code == 200
    assert detail(c, h, later)["flow"]["state"] == "revoked"
    assert opening.execute(c, h, plan, later).status_code == 400


def test_real_scrap_and_physical_disposal(db, scene, designer):
    c, h, body = incidents.setup(db, scene)
    lead = operator(db, scene)
    clerk = reviewer(db, scene)
    d = designer("scrap")
    d.publish(plan_for("scrap", clerk[3]))
    row = incidents.ok(c, h, incidents.WRITE, body)
    facts = incidents.ok(c, h, incidents.WRITE, incidents.step(row, "investigate"))
    decision = incidents.ok(c, lead, incidents.DECIDE, incidents.step(facts, "scrap"))
    payload = incidents.detail(c, h, decision)["scrap"]
    key = request(c, h, incidents.SCRAP, payload)
    view = detail(c, h, key)
    assert (
        vote(c, clerk[2], key, view["flow"]["version"]).json()["status"] == "approved"
    )
    assert incidents.stock(db, body) == (10, 4, 0, [])
    assert call(c, h, incidents.SCRAP, payload, approval=key).status_code == 200
    current = incidents.detail(c, h, decision)
    assert current["state"] == "posted" and detail(c, h, key)["flow"]["state"] == "done"
    assert (
        call(c, h, incidents.WRITE, incidents.step(current, "close")).status_code == 409
    )
    disposed = incidents.ok(c, h, incidents.WRITE, incidents.step(current, "dispose"))
    assert (
        incidents.ok(c, h, incidents.WRITE, incidents.step(disposed, "close"))["state"]
        == "closed"
    )


def test_independent_access_review_cannot_skip_seats(db, scene, designer, jobs):
    c, h, _, _, person, role = jobs
    a, b = [reviewer(db, scene, ["admin.authorize"]) for _ in range(2)]
    d = designer("access")
    d.publish(plan_for("access", a[3], b[3]))

    def grant():
        return c.post(
            f"/v1/admin/principals/{person.code}/roles",
            headers=h,
            json={"role_code": role},
        )

    assert grant().status_code == 409
    key = access.pending(c, h, person.code, "grant")
    assert access.decide(c, a[2], key).status_code == 409

    def handle(actor):
        rows = c.get("/v1/admin/access-reviews", headers=actor).json()["items"]
        view = next(r for r in rows if r["id"] == key)
        return c.post(
            f"/v1/admin/access-reviews/{key}/decide",
            headers=actor,
            json=dict(
                approve=True, note="核实授权", flow_version=view["flow"]["version"]
            ),
        )

    assert handle(a[2]).json()["status"] == "requested"
    assert grant().status_code == 409
    assert handle(b[2]).json()["status"] == "approved"
    assert grant().status_code == 200
    assert (
        db.scalar(select(ApprovalRequest.status).filter_by(approval_id=key))
        == "consumed"
    )


def test_adjustment_only_posts_after_independent_vote(db, world, designer):
    approved_count(db, world, designer)


def approved_count(db, world, designer):
    c = counting.http(db)
    d = designer("adjust")
    manager, _ = counting._staff(db, world, "mgr", counting.MANAGER_PERMS)
    counter, _ = counting._staff(db, world, "count", counting.COUNTER_PERMS)
    auditor, _ = counting._staff(db, world, "verify", counting.REVIEWER_PERMS)
    final = reviewer(db, world)
    rule = plan_for("adjust", final[3])
    rule["nodes"].extend(
        [
            node(
                "loss",
                "decision",
                condition={"field": "variance", "op": "eq", "value": "loss"},
            ),
            node("notice", "notify"),
        ]
    )
    rule["edges"][:1] = [
        edge("start", "loss"),
        edge("loss", "notice", "yes"),
        edge("loss", "sign", "no"),
        edge("notice", "sign"),
    ]
    d.publish(rule)
    loc = world["locs"]["bin_a"].id
    plan = counting._open(c, manager, world, scope_kind="locations", locations=[loc])[
        "plan_id"
    ]
    for unit, value in (("l1", 7), ("l2", 6), ("hu", 4)):
        counting._record(c, counter, plan, loc, world["ids"][unit], value)
    sku = world["ids"]["l1"]
    variance = counting._variance_of(db, plan, sku)
    counting._review(
        c, auditor, variance.id, reason="包装破损", evidence="photo:package"
    )
    payload = dict(
        variance_id=variance.id, command_ref=uniq("adjust"), reason="差异核实"
    )
    key = request(c, manager, "CAP-CNT-009", payload)
    current = detail(c, final[2], key)
    assert [
        e["title"] for e in current["flow"]["history"] if e["action"] == "notify"
    ] == ["notice"]
    assert (
        vote(c, final[2], key, current["flow"]["version"]).json()["status"]
        == "approved"
    )
    approved = call(c, manager, "CAP-CNT-009", payload, approval=key)
    assert approved.status_code == 200
    assert counting._on_hand(db, sku, loc) == 10
    adjustment = approved.json()["result"]["adjustment_id"]
    for replay in (False, True):
        result = call(c, manager, "CAP-CNT-010", dict(adjustment_id=adjustment))
        assert result.status_code == 200
        assert result.json()["result"].get("replayed", False) is replay
        assert counting._on_hand(db, sku, loc) == 7
    assert list(
        db.scalars(
            select(StockLedger.qty_change).filter_by(
                identity_id=sku, movement_type="count_adjustment"
            )
        )
    ) == [-3]
    assert detail(c, manager, key)["flow"]["state"] == "done"
    for other in ("l2", "hu"):
        matched = counting._variance_of(db, plan, world["ids"][other])
        counting._review(c, auditor, matched.id, reason="账实相符")
    assert counting._close(c, manager, plan)["state"] == "closed"
    assert counting._invariants(db, world) == []


def test_partial_vote_rollback_and_concurrent_decision(engine, db, scene, designer):
    from test_p0007_putaway import after_wait
    from factoryflow.services.locks import acquire_admin_lock
    from factoryflow.approvals import decide

    c, h, data = opening.setup(db, scene)
    a, b = reviewer(db, scene), reviewer(db, scene)
    designer("opening").publish(plan_for("opening", a[3], b[3]))
    plan = dict(data, digest=opening.ok(call(c, h, opening.PREVIEW, data))["digest"])
    key = request(c, h, opening.KEY, plan)
    before = detail(c, h, key)["flow"]

    def first():
        acquire_admin_lock(db)
        return decide(
            db,
            approval_id=key,
            approver=a[0],
            approve=True,
            note="已核对",
            flow_version=before["version"],
        )

    assert first().status == "requested"
    db.rollback()
    assert detail(c, h, key)["flow"] == before
    assert first().status == "requested"
    after_wait(engine, db, lambda: vote(c, b[2], key, before["version"]))
    current = detail(c, h, key)["flow"]
    assert [e["actor"] for e in current["history"] if e["action"] == "agree"] == [a[0]]
    assert vote(c, b[2], key, current["version"]).json()["status"] == "approved"
    assert c.post("/v1/approvals/" + key + "/revoke", headers=h).status_code == 200
    assert detail(c, h, key)["flow"]["state"] == "revoked"
    assert opening.execute(c, h, plan, key).status_code == 400
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=scene["wh"].id))


def test_explicit_backup_and_revocation_before_use(db, scene, designer):
    from datetime import timedelta
    from factoryflow.domain.flows import FlowRun
    from factoryflow.identity import grant_role

    c, h, data = opening.setup(db, scene)
    a, b, other = reviewer(db, scene), reviewer(db, scene), reviewer(db, scene)
    for person in (b, other):
        grant_role(db, code=person[0], role_code=a[1])
    db.commit()
    d = designer("opening")
    rule = plan_for("opening", dict(a[3], backup_id=b[3]["person_id"]))
    rule["nodes"][1]["minutes"] = 40
    d.publish(rule)
    plan = dict(data, digest=opening.ok(call(c, h, opening.PREVIEW, data))["digest"])
    key = request(c, h, opening.KEY, plan)
    current = detail(c, h, key)["flow"]
    assert not current["overdue"] and current["pending"][0]["backup"] == b[0]
    assert vote(c, b[2], key, current["version"]).status_code == 403
    # Move only the test reminder epoch. Never use a sleep as proof of elapsed business time.
    run = db.scalar(
        select(FlowRun).join(ApprovalRequest).where(ApprovalRequest.approval_id == key)
    )
    run.since -= timedelta(minutes=41)
    db.commit()
    assert detail(c, h, key)["flow"]["overdue"]
    assert vote(c, other[2], key, current["version"]).status_code == 403
    assert vote(c, b[2], key, current["version"]).json()["status"] == "approved"
    assert [
        e["actor"]
        for e in detail(c, h, key)["flow"]["history"]
        if e["action"] == "takeover"
    ] == [b[0]]
    retain(db, a[1], ["approval.read"])
    assert opening.execute(c, h, plan, key).status_code == 409
    assert detail(c, h, key)["status"] == "approved"
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=scene["wh"].id))
    assert c.post("/v1/approvals/" + key + "/revoke", headers=h).status_code == 200
