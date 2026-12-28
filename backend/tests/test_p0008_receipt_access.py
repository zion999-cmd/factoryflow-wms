"""所有身份、范围修改都在独立 HTTP 请求之前提交。"""

import pytest
from factoryflow import identity
from factoryflow.approvals import lookup_command
from factoryflow.services import duty
from test_p00051_capability_http_matrix import PASSWORD, http, operator, scene, uniq
from test_p0008_duty import setup, publish, ok, send
import test_p0008_opening as opening
from test_p0008_models import peer
import test_p0008_models as models


def account(db, scene, rights):
    code, role = uniq("staff"), uniq("role")
    identity.create_principal(db, code=code, kind="user", password=PASSWORD)
    identity.create_role(db, code=role, permissions=set(rights))
    identity.grant_role(db, code=code, role_code=role)
    identity.set_scopes(
        db, code=code, warehouse_ids={scene["wh"].id}, owner_ids={scene["ox"].id}
    )
    db.commit()
    token = identity.login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return code, role, {"Authorization": "Bearer " + token}


def retain(db, role, rights):
    identity.replace_role_permissions(
        db, code=role, permissions=set(rights), expected_version=None
    )
    db.commit()


def post(c, h, key, payload, ref):
    return c.post(
        "/v1/capabilities/" + key,
        headers=h,
        json=dict(payload=payload, command_ref=ref),
    )


def read(c, h, ref):
    return c.get("/v1/commands/" + ref, headers=h)


def accepted(c, h, key, payload, ref):
    r = post(c, h, key, payload, ref)
    assert r.status_code == 200, r.status_code
    result = r.json()["result"]
    assert read(c, h, ref).json()["result"] == result
    retry = post(c, h, key, payload, ref)
    assert retry.status_code == 200 and retry.json()["replayed"]
    assert retry.json()["result"] == result
    return result


def refused(c, h, key, payload, ref, code=403):
    history = read(c, h, ref)
    replay = post(c, h, key, payload, ref)
    assert (history.status_code, replay.status_code) == (code, code)
    assert "result" not in history.json() and "result" not in replay.json()


def scenario(db, scene, action, clients=None):
    c, manager, worker, scope, plan, _, _, _, role = setup(db, scene)
    c, other = clients or (c, c)
    if action == "preview":
        payload = dict(plan, action=action)
    else:
        row = publish(c, manager, plan)
        payload = scope if action == "poll" else dict(scope, action=action)
    n = 3 if action == "poll" else 1
    required = duty.rights(n, payload)
    key, ref = f"CAP-SCH-{n:03}", uniq("receipt")
    if n == 1:
        _, role, worker = account(db, scene, required)
    result = accepted(c, worker, key, payload, ref)
    assert result["action"] == action
    if n == 3:
        assert result["data"] == dict(schedule_id=row["schedule_id"], version=1)
    elif action == "preview":
        assert result["data"]["digest"]
    else:
        assert result["data"]["rows"]
    saved = lookup_command(db, ref)
    snapshot = set(saved.required_permissions)
    remaining = required - {"strategy.manage" if action == "preview" else "task.write"}
    retain(db, role, remaining)
    assert (
        set(other.get("/v1/auth/me", headers=worker).json()["permissions"]) == remaining
    )
    fresh = post(other, worker, key, payload, uniq("fresh"))
    assert fresh.status_code == 403
    print(key, action, sorted(snapshot), "new", fresh.status_code, flush=True)
    refused(other, worker, key, payload, ref)
    assert snapshot == required
    retain(db, role, required)
    assert read(other, worker, ref).json()["result"] == result
    if n == 3:
        assert (
            ok(send(other, worker, 4, dict(**scope, **result["data"])))["outcome"]
            == "dispatched"
        )
        assert ok(send(other, worker, 3, scope)) == {}


@pytest.mark.parametrize("action", ["list", "preview", "poll"])
def test_schedule_receipts(db, scene, action):
    scenario(db, scene, action)


def test_cutover_preview_of_outstanding_order(db, scene):
    c, _, payload = opening.setup(db, scene)
    opening.with_order(db, scene, c, operator(db, scene), payload)
    _, group, h = account(db, scene, {*opening.WRITE, "outbound.read"})
    ref = uniq("open")
    assert accepted(c, h, opening.PREVIEW, payload, ref)["digest"]
    retain(db, group, opening.WRITE)
    assert post(c, h, opening.PREVIEW, payload, uniq("new")).status_code == 403
    refused(c, h, opening.PREVIEW, payload, ref)


def test_permission_filtered_knowledge(db, scene):
    _, group, h = account(db, scene, {"copilot.use", "stock.read"})
    c, key, ref = http(db), "CAP-KB-001", uniq("book")
    payload = {"query": "CAP-WEB-003"}
    assert accepted(c, h, key, payload, ref)["total"] == 1
    retain(db, group, {"copilot.use"})
    assert post(c, h, key, payload, uniq("new")).json()["result"]["total"] == 0
    refused(c, h, key, payload, ref)


def test_remote_model_notice(db, scene, peer, monkeypatch):
    from factoryflow.copilot.provider import Provider

    monkeypatch.setattr(
        Provider, "chat", lambda *a: ("", [("check_connection", {"value": "OK"})], 10)
    )
    c, admin = models.setup(db, scene)
    probe, response = models.probe(
        c, admin, connection="cloud", model="external", sharing="goal"
    )
    assert models.result(response)["state"] == "compatible"
    models.result(models.publish(c, admin, probe))
    _, group, h = account(db, scene, {"copilot.use", "copilot.remote"})
    ref = uniq("notice")
    assert accepted(c, h, models.INFO, {}, ref)["consent"]
    retain(db, group, {"copilot.use"})
    assert (
        post(c, h, models.INFO, {}, uniq("new")).json()["result"]["available"] is False
    )
    refused(c, h, models.INFO, {}, ref)


@pytest.mark.parametrize("n", [1, 3])
def test_scope_person_and_status(db, scene, n):
    c, manager, service, p, plan, _, _, code, _ = setup(db, scene)
    publish(c, manager, plan)
    rights = duty.rights(n, p)
    if n == 1:
        p = dict(p, action="workers")
        code, _, h = account(db, scene, rights)
        other = manager
    else:
        h = service
        _, _, other, *_ = setup(db, scene)
    key, ref = f"CAP-SCH-{n:03}", uniq("access")
    result = accepted(c, h, key, p, ref)
    refused(c, other, key, p, ref, 404)
    wh, owner = {p["warehouse_id"]}, {p["owner_id"]}
    for warehouses, owners in [(set(), owner), (wh, set())]:
        identity.set_scopes(db, code=code, warehouse_ids=warehouses, owner_ids=owners)
        db.commit()
        refused(c, h, key, p, ref, 404)
    identity.set_scopes(db, code=code, warehouse_ids=wh, owner_ids=owner)
    db.commit()
    assert read(c, h, ref).json()["result"] == result
    identity.set_status(db, code=code, status="disabled")
    db.commit()
    refused(c, h, key, p, ref, 401)


def test_poll_empty_and_changed_source_rights(db, scene):
    c, manager, h, scope, plan, _, _, _, role = setup(db, scene)
    key, ref = "CAP-SCH-003", uniq("empty")
    assert accepted(c, h, key, scope, ref)["data"] == {}
    publish(c, manager, plan)
    assert ok(send(c, h, 3, scope))["version"] == 1
    assert accepted(c, h, key, scope, ref)["data"] == {}
    retain(db, role, {"schedule.run", "stock.read", "outbound.read", "count.read"})
    assert ok(send(c, h, 3, dict(scope, kind="cycle"))) == {}
    refused(c, h, key, scope, ref)


def test_delegation_cannot_inherit_receipts(db, scene):
    from test_p00051_third_review import _delegated_agent

    c = http(db)
    p = dict(
        action="list",
        warehouse_id=scene["wh"].id,
        owner_id=scene["ox"].id,
        kind="replenish",
    )
    rights = duty.rights(1, p) | {"copilot.use"}
    human, _, h = account(db, scene, rights)
    agent, delegated = _delegated_agent(db, scene, user_code=human, permissions=rights)
    key, ref = "CAP-SCH-001", uniq("personal")
    accepted(c, h, key, p, ref)
    refused(c, delegated, key, p, ref, 404)
    assert post(c, delegated, key, p, uniq("direct")).status_code == 404
    k, ref, query = "CAP-KB-001", uniq("delegated"), dict(query="CAP-WEB-003")
    assert accepted(c, delegated, k, query, ref)["total"] == 1
    identity.revoke_delegation(db, agent_code=agent, delegator_code=human)
    db.commit()
    refused(c, delegated, k, query, ref, 401)
    identity.create_delegation(
        db, agent_code=agent, delegator_code=human, purpose="新班次"
    )
    db.commit()
    refused(c, delegated, k, query, ref, 401)
    fresh = identity.login(db, code=agent, password=PASSWORD)["access_token"]
    db.commit()
    rebound = {"Authorization": "Bearer " + fresh}
    assert post(c, rebound, k, query, uniq("new")).status_code == 200
    refused(c, rebound, k, query, ref, 403)


def test_unrelated_revocation_and_paged_total(db, scene):
    c = http(db)
    _, group, h = account(db, scene, {"copilot.use", "stock.read", "count.read"})
    key, ref = "CAP-KB-001", uniq("kb")
    query = dict(query="CAP-WEB-003", offset=10)
    result = accepted(c, h, key, query, ref)
    assert result["rows"] == [] and result["total"] == 1
    assert "sources" not in result
    retain(db, group, {"copilot.use", "stock.read"})
    assert read(c, h, ref).json()["result"] == result
    retain(db, group, {"copilot.use"})
    refused(c, h, key, query, ref)


@pytest.mark.parametrize(
    "kind,loss", [("risk.production", "inbound.read"), ("cycle", "count.read")]
)
def test_read_rights_follow_topic_even_on_empty_pages(db, scene, kind, loss):
    p = dict(
        kind=kind, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, action="list"
    )
    needed = duty.rights(1, p)
    assert loss in needed
    _, group, h = account(db, scene, needed)
    c, key, ref = http(db), "CAP-SCH-001", uniq("kind")
    assert not accepted(c, h, key, p, ref)["data"]["rows"]
    retain(db, group, needed - {loss})
    assert post(c, h, key, p, uniq("other")).status_code == 403
    refused(c, h, key, p, ref)


def test_preview_without_orders_needs_no_outbound_grant(db, scene):
    c, _, data = opening.setup(db, scene)
    _, _, h = account(db, scene, opening.WRITE)
    ref = uniq("plain")
    assert accepted(c, h, opening.PREVIEW, data, ref)["count"] == 1
    saved = lookup_command(db, ref)
    assert saved.receipt_basis is None
    assert set(saved.required_permissions) == set(opening.WRITE)


def test_empty_poll_without_evidence_is_not_a_proven_empty_result(db, scene):
    from factoryflow.api.receipt_access import authorize
    from factoryflow.api.capability_api import _registry
    from factoryflow.security import PermissionDenied
    from factoryflow.identity import DatabaseCredentialVerifier
    from sqlalchemy.orm import sessionmaker

    c, _, h, scope, _, _, _, _, _ = setup(db, scene)
    ref, key = uniq("proof"), "CAP-SCH-003"
    accepted(c, h, key, scope, ref)
    saved = lookup_command(db, ref)
    assert saved.receipt_basis == dict(kind="replenish", action="poll")
    verifier = DatabaseCredentialVerifier(sessionmaker(bind=db.get_bind()))
    ctx = verifier.verify(h["Authorization"].split()[1])
    for field, value in [
        ("receipt_basis", None),
        ("receipt_basis", dict(kind="unknown", action="poll")),
        ("receipt_basis", dict(kind="cycle", action="preview")),
        ("required_permissions", ["schedule.run"]),
        ("owner_id", None),
    ]:
        with db.begin_nested() as savepoint:
            setattr(saved, field, value)
            with pytest.raises(PermissionDenied):
                authorize(db, saved, ctx, _registry().get(key))
            savepoint.rollback()
    db.rollback()
    assert read(c, h, ref).status_code == 200


def test_revocation_during_duplicate_claim(engine, db, scene, monkeypatch):
    """审批或现场不参与此试验。以唯一索引真实等待证明第二次请求已有旧身份。"""
    from threading import Event
    from time import monotonic
    from sqlalchemy import text
    from factoryflow.api import capability_api
    from test_p0007_review_concurrency import _pid_of, _start

    c, manager, h, scope, plan, _, _, _, role = setup(db, scene)
    publish(c, manager, plan)
    other = http(db)
    entered, release = Event(), Event()
    original = capability_api.audit_business
    key, ref = "CAP-SCH-003", uniq("race")
    holder = []

    def pause(session, **kw):
        original(session, **kw)
        if kw["metadata"].get("command_ref") == ref:
            holder.append(_pid_of(session))
            entered.set()
            assert release.wait(30)

    monkeypatch.setattr(capability_api, "audit_business", pause)
    a, first = _start(lambda: post(c, h, key, scope, ref))
    try:
        assert entered.wait(15)
        b, duplicate = _start(lambda: post(other, h, key, scope, ref))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() "
                    "and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline
        retain(db, role, duty.rights(3, scope) - {"task.write"})
    finally:
        release.set()
    for thread, response in ((a, first), (b, duplicate)):
        thread.join(timeout=20)
        assert response.get("result") == "ok"
    assert first["value"].status_code == 200
    assert duplicate["value"].status_code == 403
    assert "result" not in duplicate["value"].json()
    refused(c, h, key, scope, ref)
