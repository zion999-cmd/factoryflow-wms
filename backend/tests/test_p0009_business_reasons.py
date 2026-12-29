"""真实命令、配置生命周期与库存保护共享事务。"""
from factoryflow.approvals import lookup_command
from factoryflow.services import definition_service as definitions
from test_p00051_capability_http_matrix import scene, uniq  # noqa: F401
from test_p0007_counting_closure import world  # noqa: F401
from test_p0007_inventory_protection import CHANGE, freeze, setup, stock, after_wait
from test_p0008_receipt_access import account, accepted, post, refused, retain


def prepare(db, scene):
    client, _, data = setup(db, scene)
    _, role, auth = account(db, scene, ["count.write", "masterdata.read"])
    key = {"code": uniq("CLASS"), "group": "reason.freeze"}
    definitions.create_item(db, **key, name="包装受潮", actor="config")
    db.commit()
    payload = dict(freeze(data, 3), business_reason=dict(key, version=1))
    return client, auth, role, data, key, payload


def test_classification_is_bound_to_actual_write_and_replay(db, scene):  # noqa: F811
    client, auth, role, data, key, payload = prepare(db, scene)
    ref = uniq("freeze")
    result = accepted(client, auth, CHANGE, payload, ref)
    assert result["business_reason"] == dict(key, version=1, name="包装受潮")
    assert stock(db, data) == (10, 3, 0, [])
    record = lookup_command(db, ref)
    assert set(record.required_permissions) == {"count.write", "masterdata.read"}
    definitions.update_item(db, **key, expected_version=1, name="包装待确认", actor="config")
    definitions.set_active(db, **key, active=False, expected_version=2, actor="config")
    db.commit()
    assert accepted(client, auth, CHANGE, payload, ref) == result
    for version in (1, 3):
        args = dict(payload, business_reason=dict(key, version=version))
        assert post(client, auth, CHANGE, args, uniq("closed")).status_code == 409
    retain(db, role, ["count.write"])
    refused(client, auth, CHANGE, payload, ref)
    assert post(client, auth, CHANGE, payload, uniq("denied")).status_code == 403
    legacy = accepted(client, auth, CHANGE, freeze(data, 2), uniq("legacy"))
    assert "business_reason" not in legacy
    assert stock(db, data) == (10, 5, 0, [])


def test_wrong_group_action_stale_and_failed_write_leave_no_receipt(db, scene):  # noqa: F811
    c, user, _, data, key, body = prepare(db, scene)
    ref = body["business_reason"]
    for bad, status in [
        (dict(body, business_reason=dict(ref, group="reason.cancel")), 400),
        (dict(body, business_reason=dict(ref, name="伪造名称")), 400),
        (dict(body, business_reason=dict(ref, code="nonexistent")), 409),
        (dict(body, business_reason=dict(ref, version=2)), 409),
        (dict(body, action="list"), 400),
        (dict(body, qty="11"), 409),
    ]:
        cmd = uniq("invalid")
        response = post(c, user, CHANGE, bad, cmd)
        assert response.status_code == status, response.text
        assert lookup_command(db, cmd) is None
    assert c.post("/v1/capabilities/" + CHANGE, headers=user, json={"payload": body}).status_code == 422
    assert stock(db, data) == (10, 0, 0, [])


def test_waiting_freeze_rechecks_just_retired_code(engine, db, scene):  # noqa: F811
    c, user, _, data, key, body = prepare(db, scene)
    cmd = uniq("retiring")
    definitions.set_active(db, **key, active=False, expected_version=1, actor="config")
    # Independent HTTP worker. Observer proves real lock wait before the holder commits.
    after_wait(engine, db, lambda: post(c, user, CHANGE, body, cmd))
    assert lookup_command(db, cmd) is None
    assert stock(db, data) == (10, 0, 0, [])


def test_personal_usage_filtered_before_count_even_for_cached_queries(db, scene):  # noqa: F811
    from factoryflow import identity

    c, user, role, data, key, body = prepare(db, scene)
    actor, _, other = account(db, scene, ["count.write", "masterdata.read"])
    accepted(c, user, CHANGE, body, uniq("one"))
    accepted(c, other, CHANGE, body, uniq("two"))
    definitions.update_item(db, **key, expected_version=1, name="受潮", actor="config")
    db.commit()
    accepted(c, user, CHANGE, dict(body, business_reason=dict(key, version=2)), uniq("three"))
    query = dict(key, action="my_uses", offset=0, limit=1)
    ref = uniq("usage")
    cap = "CAP-CFG-001"
    top = accepted(c, user, cap, query, ref)
    assert top["total"] == 2 and len(top["rows"]) == 1 and top["rows"][0]["name"] == "受潮"
    old = accepted(c, user, cap, dict(query, offset=1), uniq("past"))
    assert old["rows"][0]["name"] == "包装受潮" and old["rows"][0]["version"] == 1
    single = uniq("single")
    assert accepted(c, other, cap, query, single)["total"] == 1
    identity.set_scopes(db, code=actor, warehouse_ids={scene["wh"].id}, owner_ids={scene["oy"].id})
    db.commit()
    refused(c, other, cap, query, single, 404)
    assert accepted(c, other, cap, query, uniq("scoped"))["total"] == 0
    retain(db, role, ["masterdata.read"])
    refused(c, user, cap, query, ref)
    assert post(c, user, cap, query, uniq("no")).status_code == 403
    assert stock(db, data) == (10, 9, 0, [])


def global_editor(db):
    from factoryflow import identity
    from test_p00051_capability_http_matrix import PASSWORD
    code, role = uniq("director"), uniq("policy")
    identity.create_principal(db, code=code, kind="user", password=PASSWORD)
    identity.create_role(db, code=role, permissions={"config.manage", "*.global", "masterdata.read"})
    identity.grant_role(db, code=code, role_code=role)
    db.commit()
    token = identity.login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": "Bearer " + token}


def policy(c, h, group, required):
    state = accepted(c, h, "CAP-CFG-001", dict(action="list_items", group=group, limit=1), uniq("rules"))
    current = state["requirement"]
    return dict(action="set_requirement", group=group, required=required,
                expected_version=current["version"], impact_digest=current["digest"],
                change_reason="岗位执行要求")


def classified(db, client, auth, capability, suffix, **body):
    key = dict(group="reason." + suffix, code=uniq("R"))
    definitions.create_item(db, **key, name="专项复核", actor="setup")
    db.commit()
    payload = dict(body, business_reason=dict(key, version=1))
    cfg = global_editor(db)
    mode = "CAP-CFG-002"
    group = key["group"]
    accepted(client, cfg, mode, policy(client, cfg, group, True), uniq("on"))
    try:
        missing = uniq("omission")
        assert post(client, auth, capability, body, missing).status_code == 409
        assert lookup_command(db, missing) is None
        if suffix == "exception":
            accepted(client, cfg, mode, dict(key, action="disable",expected_version=1), uniq("off"))
            state = accepted(client, cfg, "CAP-CFG-001",
                             dict(action="list_items",group=group,active=True), uniq("list"))
            assert state["requirement"]["required"] and state["total"] == 0
            ref = uniq("nochoice")
            assert post(client, auth, capability, body, ref).status_code == 409
            assert lookup_command(db, ref) is None
            assert post(client, auth, capability, payload, uniq("retired")).status_code == 409
            key = dict(group=group, code=uniq("NEW"))
            accepted(client, cfg, mode, dict(key, action="create", name="专项复核"), uniq("replace"))
            payload = dict(body, business_reason=dict(key, version=1))
        result = accepted(client, auth, capability, payload, uniq("apply"))
    finally:
        accepted(client, cfg, mode, policy(client, cfg, group, False), uniq("reset"))
    assert result["business_reason"] == dict(key, name="专项复核", version=1)
    return result


def test_receipt_and_task_uses_are_separate(db, scene):  # noqa: F811
    from sqlalchemy import select
    from test_p0007_receipt import start, accept, ReceiptVariance, posted
    from test_p0007_putaway import claim, queue, ok, WarehouseTask

    c, h, _, receipt = start(db, scene, multi=True)
    accept(c, h, receipt, 12)
    variance = db.scalar(select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt))
    classified(db, c, h, "CAP-IN-010", "receipt", variance_id=variance.id, reason_code="超出计划")
    db.expire_all()
    assert variance.reason_code == "超出计划" and posted(db, scene) == 10
    task = claim(c, h, scene, queue(db, receipt))
    ok(c, h, "CAP-TASK-008", dict(task_id=task, assignee="clerk"))
    classified(db, c, h, "CAP-TASK-004", "exception", task_id=task, action="exception", reason="货架损坏")
    db.expire_all()
    assert db.get(WarehouseTask, task).state == "exception"
    assert posted(db, scene) == 10


def test_task_cancellation_cannot_roll_back_receiving(db, scene):  # noqa: F811
    from test_p0007_receipt import start, accept, posted
    from test_p0007_putaway import claim, queue, WarehouseTask

    c, h, _, receipt = start(db, scene)
    accept(c, h, receipt, 4)
    task = claim(c, h, scene, queue(db, receipt))
    classified(db, c, h, "CAP-TASK-009", "cancel", task_id=task, reason="现场重新分配")
    db.expire_all()
    assert db.get(WarehouseTask, task).state == "cancelled" and posted(db, scene) == 4


def test_return_application_does_not_create_stock(db, scene):  # noqa: F811
    from test_p0007_reverse import http, operator, _stocked, shipped, request
    from test_p0007_production_reservation import stock as inventory

    c, h = http(db), operator(db, scene)
    _stocked(db, c, h, scene)
    payload = request(scene, *shipped(db, c, h, scene))
    before = inventory(db, scene)
    result = classified(db, c, h, "CAP-RET-001", "return", **payload)
    assert result["return_order_id"] > 0 and inventory(db, scene) == before


def test_production_return_after_consumption(db, scene):  # noqa: F811
    from test_p0007_production_execution import Run, stock as inventory

    run = Run(db, scene)
    feed = run.prepare(10)
    run.step("deliver", 10, destination=run.target.code, **feed)
    run.step("handover", 10, **feed)
    run.step("consume", 3, **feed)
    classified(db, run.client, run.auth, "CAP-PROD-005", "production", **run.key, **feed,
               action="return", qty="2", destination=run.origin.code, note="实物完好", event_no=uniq("back"))
    assert inventory(db, scene)[:2] == (7, 7)


def test_incident_decision_alone_never_releases_hold(db, scene):  # noqa: F811
    from test_p0007_incidents import operator, ok, WRITE, DECIDE, step

    c, h, body = setup(db, scene)
    lead = operator(db, scene)
    incident = ok(c, h, WRITE, body)
    facts = ok(c, h, WRITE, step(incident, "investigate"))
    classified(db, c, lead, DECIDE, "disposition", **step(facts, "restore"))
    assert stock(db, body) == (10, 4, 0, [])


def test_count_reason_preserves_independent_evidence(db, world):  # noqa: F811
    import test_p0007_counting_closure as count

    client = count.http(db)
    manager, _ = count._staff(db, world, "mgr", count.MANAGER_PERMS)
    counter, _ = count._staff(db, world, "cnt", count.COUNTER_PERMS)
    reviewer, _ = count._staff(db, world, "rev", {*count.REVIEWER_PERMS, "masterdata.read"})
    bin_id = world["locs"]["bin_a"].id
    plan = count._open(client, manager, world, scope_kind="locations", locations=[bin_id])
    pid, identity = plan["plan_id"], world["ids"]["l1"]
    count._record(client, counter, pid, bin_id, identity, 9)
    row = count._variance_of(db, pid, identity)
    classified(db, client, reviewer, "CAP-CNT-003", "count", variance_id=row.id,
               reason_code="实盘少一件", evidence_ref="photo:bin", accept=True)
    db.expire_all()
    assert row.state == "reviewed" and row.delta == -1 and row.reason_code == "实盘少一件"
