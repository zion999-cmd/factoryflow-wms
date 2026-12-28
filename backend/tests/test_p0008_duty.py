"""持久排程实际岗位、补跑及事务竞争。"""

from datetime import timedelta
import threading
from time import monotonic
import pytest
from sqlalchemy import select, func, text
from factoryflow.identity import (
    create_service_principal,
    create_role,
    grant_role,
    set_scopes,
    login,
    revoke_role,
)
from factoryflow.identity.permissions import ROLE_TEMPLATES
from factoryflow.domain.schedules import Schedule, Record
from factoryflow.domain.task import WarehouseTask
from factoryflow.services import duty
from factoryflow.errors import ConflictError
from test_p00051_capability_http_matrix import scene, call, http, uniq
from test_p0008_replenishment import role
from test_p00054_ops import _rule_with_stock, _on_hand
from test_p0007_review_concurrency import _start, _pid_of


def send(c, a, n, p, ref=None):
    body = dict(payload=p)
    if n in (2, 4, 5):
        body["command_ref"] = ref or uniq("duty")
    return c.post(f"/v1/capabilities/CAP-SCH-{n:03}", headers=a, json=body)


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()["result"]["data"]


def setup(db, scene):
    return duty_for(db, scene, *_rule_with_stock(db, scene))


def duty_for(db, scene, rule, start, end):
    code, group = uniq("duty"), uniq("grp")
    a, pw = create_service_principal(db, code=code)
    create_role(
        db,
        code=group,
        permissions=set(
            next(t.permissions for t in ROLE_TEMPLATES if t.code == "duty-service")
        ),
    )
    grant_role(db, code=code, role_code=group)
    set_scopes(
        db, code=code, warehouse_ids={rule.warehouse_id}, owner_ids={rule.owner_id}
    )
    db.commit()
    token = login(db, code=code, password=pw)["access_token"]
    db.commit()
    h = {"Authorization": "Bearer " + token}
    c, u = http(db), role(db, scene, "duty-manager")
    scope = dict(
        warehouse_id=rule.warehouse_id, owner_id=rule.owner_id, kind="replenish"
    )
    plan = dict(
        **scope, source_id=rule.id, worker_id=a.id, version=0, minutes=10, dispatch=True
    )
    return c, u, h, scope, plan, start, end, code, group


def publish(c, u, plan):
    proof = ok(send(c, u, 1, dict(**plan, action="preview")))
    return ok(
        send(
            c,
            u,
            2,
            dict(**plan, action="publish", digest=proof["digest"], reason="夜班"),
        )
    )


def due(db, row, minutes=1):
    db.expire_all()
    db.get(Schedule, row["schedule_id"]).due_at = db.scalar(
        select(func.clock_timestamp())
    ) - timedelta(minutes=minutes)
    db.commit()


def test_dispatch_replay_revoke(db, scene):
    c, u, h, p, plan, start, end, code, group = setup(db, scene)
    assert ok(send(c, u, 1, dict(**p, action="workers")))["rows"] == [
        dict(worker_id=plan["worker_id"], label=code)
    ]
    assert (
        ok(send(c, u, 1, dict(**p, action="sources")))["rows"][0]["source_id"]
        == plan["source_id"]
    )
    assert send(c, u, 3, p).status_code == 404
    assert (
        call(
            c, h, "CAP-IE-001", dict(action="evaluate", rule_id=plan["source_id"])
        ).status_code
        == 404
    )
    row = publish(c, u, plan)
    ticket = ok(send(c, h, 3, p))
    assert ticket == dict(schedule_id=row["schedule_id"], version=1)
    ref = uniq("tick")
    payload = dict(**p, **ticket)
    result = ok(send(c, h, 4, payload, ref))
    assert result["outcome"] == "dispatched", result
    from factoryflow.audit.models import AuditEvent

    events = list(
        db.scalars(
            select(AuditEvent)
            .filter_by(action="duty.recorded", entity_id=str(row["schedule_id"]))
            .order_by(AuditEvent.id)
        )
    )
    assert [e.actor_type for e in events] == ["user", "service"]
    assert events[-1].actor_id == code
    task = result["evidence"]["task"]
    assert send(c, h, 4, payload, ref).json()["replayed"]
    assert send(c, h, 4, payload).status_code == 409
    assert not ok(send(c, h, 3, p))
    due(db, row, 22)
    more = ok(send(c, h, 4, dict(**p, **ok(send(c, h, 3, p)))))
    assert more["outcome"] == "evaluated" and more["evidence"]["missed"] == 2
    assert more["evidence"]["evaluation"]["suggested_qty"] == "0"
    log = ok(send(c, u, 1, dict(**p, schedule_id=row["schedule_id"], action="history")))
    assert [v["version"] for v in log["rows"]] == [3, 2, 1]
    assert (_on_hand(db, start.id), _on_hand(db, end.id)) == (20, 2)
    revoke_role(db, code=code, role_code=group)
    db.commit()
    assert send(c, h, 4, payload, ref).status_code == 404
    staff = role(db, scene, "movement-posting")
    from test_p0008_replenishment import proof
    from factoryflow.domain.masterdata import ReplenishmentRule

    move = call(
        c,
        staff,
        "CAP-IE-007",
        proof(c, staff, db.get(ReplenishmentRule, plan["source_id"]), task["task_id"]),
    )
    assert move.status_code == 200, move.text
    db.expire_all()
    assert (_on_hand(db, start.id), _on_hand(db, end.id)) == (7, 15)


def test_parallel_due(engine, db, scene, monkeypatch):
    c, u, h, p, plan, *_ = setup(db, scene)
    row = publish(c, u, plan)
    payload = dict(**p, **ok(send(c, h, 3, p)))
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = duty.record_audit

    def pause(session, **kwargs):
        original(session, **kwargs)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)

    monkeypatch.setattr(duty, "record_audit", pause)
    worker, first = _start(lambda: send(c, h, 4, payload))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: send(http(db), h, 4, payload))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline, second
    finally:
        release.set()
    for thread, res, code in [(worker, first, 200), (other, second, 409)]:
        thread.join(timeout=20)
        assert res.get("result") == "ok", res
        assert res["value"].status_code == code, res["value"].text
    assert ok(first["value"])["outcome"] == "dispatched"
    assert len(holder) == 1
    assert (
        db.scalar(
            select(func.count())
            .select_from(Record)
            .filter_by(schedule_id=row["schedule_id"])
        )
        == 2
    )


def test_retry_savepoint_recovery(db, scene, monkeypatch):
    c, u, h, p, plan, start, end, *_ = setup(db, scene)
    row = publish(c, u, plan)
    real = duty.execute

    def fail(*args):
        outcome, data = real(*args)
        assert outcome == "dispatched"
        raise ConflictError("受控回滚")

    monkeypatch.setattr(duty, "execute", fail)
    for i, state in enumerate(("retry", "retry", "attention"), 1):
        if i > 1:
            due(db, row)
        failed = ok(send(c, h, 4, dict(**p, **ok(send(c, h, 3, p)))))
        assert failed["outcome"] == state and failed["failures"] == i
        assert not ok(send(c, h, 3, p))
        assert not db.scalar(
            select(WarehouseTask).where(
                WarehouseTask.params["rule_id"].as_integer() == plan["source_id"]
            )
        )
        assert (_on_hand(db, start.id), _on_hand(db, end.id)) == (20, 2)
    due(db, row)
    assert not ok(send(c, h, 3, p))
    monkeypatch.setattr(duty, "execute", real)
    command = dict(
        **p, schedule_id=row["schedule_id"], version=4, reason="恢复", action="resume"
    )
    assert ok(send(c, u, 2, command))["version"] == 5
    assert send(c, u, 2, command).status_code == 409
    assert (
        ok(send(c, h, 4, dict(**p, **ok(send(c, h, 3, p)))))["outcome"] == "dispatched"
    )


def test_observe_only_pause_and_policy_change(db, scene):
    from factoryflow.domain.masterdata import ReplenishmentRule

    c, u, h, p, plan, *_ = setup(db, scene)
    plan["dispatch"] = False
    proof = ok(send(c, u, 1, dict(**plan, action="preview")))
    altered = dict(
        plan, action="publish", digest=proof["digest"], dispatch=True, reason="改计划"
    )
    assert send(c, u, 2, altered).status_code == 409
    row = publish(c, u, plan)
    ticket = ok(send(c, h, 3, p))
    assert ok(send(c, h, 4, dict(**p, **ticket)))["outcome"] == "evaluated"
    assert not db.scalar(
        select(WarehouseTask).where(
            WarehouseTask.params["rule_id"].as_integer() == plan["source_id"]
        )
    )
    due(db, row)
    payload = dict(**p, **ok(send(c, h, 3, p)))
    assert (
        ok(send(c, u, 2, dict(**payload, action="pause", reason="接管")))["state"]
        == "paused"
    )
    assert send(c, h, 4, payload).status_code == 409
    assert not ok(send(c, h, 3, p))
    plan["version"] = 3
    publish(c, u, plan)
    db.get(ReplenishmentRule, plan["source_id"]).target_level = 22
    db.commit()
    assert ok(send(c, h, 4, dict(**p, **ok(send(c, h, 3, p)))))["state"] == "attention"


def test_issuer_revocation(db, scene):
    from factoryflow.identity import AppPrincipalRole, AppRole, AppPrincipal

    c, u, h, p, plan, *_ = setup(db, scene)
    row = publish(c, u, plan)
    issuer = db.get(AppPrincipal, db.get(Schedule, row["schedule_id"]).issuer_id)
    group = db.scalar(
        select(AppRole)
        .join(AppPrincipalRole)
        .where(AppPrincipalRole.principal_id == issuer.id)
    )
    revoke_role(db, code=issuer.code, role_code=group.code)
    db.commit()
    result = ok(send(c, h, 4, dict(**p, **ok(send(c, h, 3, p)))))
    assert result["state"] == "attention" and result["evidence"]["review"]
    assert not db.scalar(
        select(WarehouseTask).where(
            WarehouseTask.params["rule_id"].as_integer() == plan["source_id"]
        )
    )


def test_crash_before_receipt_rolls_back_original_task(db, scene, monkeypatch):
    c, u, h, p, plan, *_ = setup(db, scene)
    row = publish(c, u, plan)
    ticket = ok(send(c, h, 3, p))
    payload = dict(**p, **ticket)
    ref = uniq("recover")

    def fail(*args, **kwargs):
        raise RuntimeError("受控提交前失败")

    with monkeypatch.context() as patch:
        patch.setattr(duty, "record_audit", fail)
        assert send(c, h, 4, payload, ref).status_code == 500
    assert ok(send(c, h, 3, p)) == ticket
    assert db.get(Schedule, row["schedule_id"]).version == 1
    assert not db.scalar(
        select(WarehouseTask).where(
            WarehouseTask.params["rule_id"].as_integer() == plan["source_id"]
        )
    )
    assert ok(send(c, h, 4, payload, ref))["outcome"] == "dispatched"
