"""0066 岗位盲盘、范围及终态回归，使用独立账号和真实网关。"""
import pytest
from sqlalchemy import select
from factoryflow.domain.counting import CountPlan, CountResult, CountVariance, CountAdjustment
from factoryflow.services import count_service as cs
from test_p0007_counting_closure import (
    world, http, _staff, _open, _record, _review, _variance_of, _close, call, uniq,
    MANAGER_PERMS, COUNTER_PERMS, REVIEWER_PERMS,
)


def test_product_rejects_other_item_or_discovery(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    plan = _open(client, manager, world, scope_kind="product",
                 product_id=world["p2"].id)["plan_id"]
    for loc in ("bin_a", "bin_b"):
        r = call(client, manager, "CAP-CNT-002", {
            "plan_id": plan, "location_id": world["locs"][loc].id,
            "identity_id": world["ids"]["l1"], "counted_qty": "7", "command_ref": uniq("cnt")})
        assert r.status_code == 422, r.text
        assert r.json()["error"]["code"] == "COUNT_RULE_VIOLATION"
    for model in (CountResult, CountVariance):
        assert not db.scalar(select(model.id).where(model.plan_id == plan))
    _record(client, manager, plan, world["locs"]["bin_b"].id, world["ids"]["b"], 5)


def test_empty_rounds(db, world):
    c = http(db)
    actor, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    loc = world["locs"]["empty"].id
    plan = _open(c, actor, world, locations=[loc])["plan_id"]
    for i in range(3):
        assert _record(c, actor, plan, loc, None, 0, recount=i > 0)["round"] == i+1
    assert list(db.scalars(select(CountResult.state).where(
        CountResult.plan_id == plan).order_by(CountResult.round))) == ["superseded"]*2 + ["counted"]
    view = call(c, actor, "CAP-CNT-013", {"plan_id": plan}).json()["result"]
    assert view["progress"]["revised_items"] == view["progress"]["counted_items"] == 1
    _close(c, actor, plan)


def test_assign_requires_execute(db, world):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    _, reader = _staff(db, world, "read", REVIEWER_PERMS)
    plan = _open(c, manager, world, locations=[world["locs"]["bin_b"].id])["plan_id"]
    r = call(c, manager, "CAP-CNT-014", {"plan_id": plan, "assignee": reader})
    assert r.status_code == 422, r.text
    assert db.get(CountPlan, plan).assigned_to is None


def test_handover_blind(db, world):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    first, one = _staff(db, world, "first", COUNTER_PERMS)
    second, two = _staff(db, world, "second", COUNTER_PERMS)
    loc = world["locs"]["bin_b"].id
    plan = _open(c, manager, world, locations=[loc])["plan_id"]
    def assign(name):
        assert call(c, manager, "CAP-CNT-014", {
            "plan_id": plan, "assignee": name}).status_code == 200
    def view(user):
        return call(c, user, "CAP-CNT-012", {"plan_id": plan}).json()["result"]
    assign(one)
    _record(c, first, plan, loc, world["ids"]["b"], 3)
    _record(c, first, plan, loc, world["ids"]["l1"], 1)
    assign(two)
    assert view(second)["items"][0]["result"] is None
    assert view(second)["found"] == []
    _record(c, second, plan, loc, world["ids"]["b"], 5, recount=True)
    assert view(second)["items"][0]["result"]["round"] == 2
    assert view(first)["items"][0]["result"] is None
    assert len(call(c, manager, "CAP-CNT-008", {"plan_id": plan}).json()["result"]["plan"]["results"]) == 3


@pytest.mark.parametrize("case", ["review", "approval", "close"])
def test_cancelled_is_final(db, world, case):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    reviewer, _ = _staff(db, world, "review", REVIEWER_PERMS)
    loc = world["locs"]["bin_b"].id
    plan = _open(c, manager, world, locations=[loc])["plan_id"]
    _record(c, manager, plan, loc, world["ids"]["b"], 3 if case != "close" else 5)
    vid = _variance_of(db, plan, world["ids"]["b"]).id
    if case != "review":
        _review(c, reviewer, vid)
    _close(c, manager, plan, close=False)
    db.expire_all()
    with pytest.raises(cs.CountError, match="cancelled"):
        if case == "review":
            cs.review_variance(db, variance_id=vid, reviewed_by="other", accept=True, reason_code="loss")
        elif case == "approval":
            from test_counting import grant_for
            cs.approve_adjustment(db, variance_id=vid, grant=grant_for(db.get(CountVariance, vid)),
                                  command_ref=uniq("cnt"))
        else:
            cs.close_plan(db, plan)
    db.rollback()
    assert db.get(CountPlan, plan).state == "cancelled"
    assert not db.scalar(select(CountAdjustment.id).where(CountAdjustment.plan_id == plan))



def test_cancel_wins_lock_before_review(db, engine, world):
    """观测仓库锁等待后提交取消，复核必须重读终态。"""
    from sqlalchemy.orm import Session
    from factoryflow.services.locks import RESERVATION_LOCK_NS
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait
    from factoryflow.audit.models import AuditEvent

    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    loc = world["locs"]["bin_b"].id
    wh = world["wh"].id
    plan = _open(c, manager, world, locations=[loc])["plan_id"]
    _record(c, manager, plan, loc, world["ids"]["b"], 4)
    vid = _variance_of(db, plan, world["ids"]["b"]).id

    def review():
        with Session(engine) as second:
            with pytest.raises(cs.CountError, match="cancelled"):
                cs.review_variance(second, vid, reviewed_by="reviewer", reason_code="loss")
            return "refused"

    cs.cancel_plan(db, plan, reason="作业暂停")
    worker, outcome = _start(review)
    try:
        _wait_for_lock_wait(engine, namespace=RESERVATION_LOCK_NS, key=wh, holder_pid=_pid_of(db))
        db.commit()
    finally:
        db.rollback()
        worker.join(timeout=20)
    assert outcome.get("value") == "refused", outcome
    assert db.get(CountVariance, vid).state == "open"
    assert cs.cancel_plan(db, plan, reason="作业暂停")["released"] == []
    db.commit()
    events = list(db.scalars(select(AuditEvent.action).where(
        AuditEvent.entity_type == "count_plan", AuditEvent.entity_id == str(plan),
        AuditEvent.action.in_(("count.plan_closed", "count.plan_cancelled")))))
    assert events == ["count.plan_cancelled"]
    response = call(c, manager, "CAP-CNT-013", {"plan_id": plan})
    assert not any(response.json()["result"]["waiting"].values())


def test_cancelled_approval_grant_not_spent(db, world):
    from test_p0007_counting_closure import _independent_approval
    from factoryflow.approvals import ApprovalRequest

    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    reviewer, _ = _staff(db, world, "review", REVIEWER_PERMS)
    loc = world["locs"]["bin_b"].id
    plan = _open(c, manager, world, locations=[loc])["plan_id"]
    _record(c, manager, plan, loc, world["ids"]["b"], 3)
    vid = _variance_of(db, plan, world["ids"]["b"]).id
    _review(c, reviewer, vid)
    payload = {"variance_id": vid, "command_ref": uniq("cancel"), "reason": "shortage"}
    grant, _ = _independent_approval(db, c, world, manager, "CAP-CNT-009", payload)
    _close(c, manager, plan, close=False)
    refused = call(c, manager, "CAP-CNT-009", payload, approval=grant)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "COUNT_RULE_VIOLATION"
    db.expire_all()
    assert db.scalar(select(ApprovalRequest.status).where(ApprovalRequest.approval_id == grant)) == "approved"
    assert not db.scalar(select(CountAdjustment.id).where(CountAdjustment.variance_id == vid))


def test_assign_requires_current_role_and_full_scope(db, world):
    from factoryflow.identity import set_role_active, set_scopes

    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    _, code = _staff(db, world, "counter", COUNTER_PERMS)
    plan = _open(client, manager, world, locations=[world["locs"]["bin_a"].id])["plan_id"]
    for wh, owners in (([], ["ox"]), ([world["wh"].id], ["oy"]), ([world["wh"].id], ["ox"])):
        if wh and owners == ["ox"]:
            set_role_active(db, code=f"{code}-role", active=False, expected_version=None)
        set_scopes(db, code=code, warehouse_ids=set(wh), owner_ids={world[o].id for o in owners})
        db.commit()
        response = call(client, manager, "CAP-CNT-014", {"plan_id": plan, "assignee": code})
        assert response.status_code == 422, response.text
        db.expire_all()
        assert db.get(CountPlan, plan).assigned_to is None


def test_cancelled_record_and_empty_replay(db, world):
    client = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    loc = world["locs"]["empty"].id
    plan = _open(client, manager, world, locations=[loc])["plan_id"]
    _record(client, manager, plan, loc, None, 0)
    payload = {"plan_id": plan, "location_id": loc, "counted_qty": "0",
               "command_ref": uniq("round"), "recount": True}
    second = call(client, manager, "CAP-CNT-002", payload)
    replay = call(client, manager, "CAP-CNT-002", payload)
    assert second.status_code == replay.status_code == 200
    assert second.json()["result"]["result_id"] == replay.json()["result"]["result_id"]
    _close(client, manager, plan, close=False)
    from factoryflow.services.task_service import TaskStateError
    with pytest.raises(TaskStateError, match="cancelled"):
        cs.record_count(db, plan_id=plan, location_id=loc, identity_id=None,
                        counted_qty=0, recount=True, command_ref=uniq("again"))
    db.rollback()
    assert list(db.scalars(select(CountResult.state).where(
        CountResult.plan_id == plan).order_by(CountResult.round))) == ["superseded", "counted"]
