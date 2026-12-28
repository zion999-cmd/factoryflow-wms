"""计划派工与实物过账必须按实际岗位分离。"""

from test_p00051_capability_http_matrix import scene, call, http, operator, uniq
from test_p00054_ops import _rule_with_stock, _on_hand
from factoryflow.identity.permissions import ROLE_TEMPLATES

CAP = "CAP-IE-001"


def role(db, scene, code):
    rights = next(t.permissions for t in ROLE_TEMPLATES if t.code == code)
    return operator(db, scene, permissions=rights)


def work(db, scene):
    rule, source, target = _rule_with_stock(db, scene)
    c = http(db)
    planner = role(db, scene, "outbound-planner")
    result = call(c, planner, CAP, dict(action="create_task", rule_id=rule.id, qty="6"))
    assert result.status_code == 200, result.text
    tid = result.json()["result"]["task"]["task_id"]
    return c, planner, source, target, rule, tid


def test_digital_planner_cannot_confirm_physical_movement(db, scene):
    c, planner, source, target, rule, tid = work(db, scene)
    response = call(c, planner, CAP, dict(action="confirm_task", task_id=tid))
    db.expire_all()
    assert (response.status_code, _on_hand(db, source.id), _on_hand(db, target.id)) == (
        403,
        20,
        2,
    )


def test_posting_does_not_require_planning(db, scene):
    c, planner, source, target, rule, tid = work(db, scene)
    worker = role(db, scene, "movement-posting")
    assert (
        call(c, worker, CAP, dict(action="confirm_task", task_id=tid)).status_code
        == 404
    )
    body = proof(c, worker, rule, tid)
    result = call(c, worker, POST, body)
    assert result.status_code == 200, result.text
    db.expire_all()
    assert (_on_hand(db, source.id), _on_hand(db, target.id)) == (14, 8)


READ = "CAP-IE-006"
POST = "CAP-IE-007"


def proof(c, auth, rule, tid):
    rows = call(c, auth, READ, dict(action="list_tasks", rule_id=rule.id, limit=10))
    assert rows.status_code == 200, rows.text
    task = next(r for r in rows.json()["result"]["rows"] if r["task_id"] == tid)
    return {k: task[k] for k in ("task_id", "task_no", "qty", "source", "target")}


def test_current_handover_checks(db, scene):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import (
        AppRole,
        AppPrincipalRole,
        AppPrincipal,
        replace_role_permissions,
    )
    from factoryflow.services.replenishment_guard import POST as post_rights
    from sqlalchemy import select

    c, planner, source, target, rule, tid = work(db, scene)
    worker = role(db, scene, "movement-posting")
    body = proof(c, worker, rule, tid)
    assert call(c, planner, POST, body).status_code == 404
    assert (
        call(
            c,
            planner,
            CAP,
            dict(action="set_rule_enabled", rule_id=rule.id, enabled=False),
        ).status_code
        == 403
    )
    for k, v in dict(
        source=target.code, target=source.code, qty="5", task_no="OTHER"
    ).items():
        assert call(c, worker, POST, {**body, k: v}).status_code == 409
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(c, other, POST, body).status_code == 404
    assert (
        call(c, other, READ, dict(action="list_tasks", rule_id=rule.id)).status_code
        == 404
    )
    db.expire_all()
    assert rule.enabled and _on_hand(db, target.id) == 2
    ref = uniq("ref")

    def execute():
        return c.post(
            "/v1/capabilities/" + POST,
            headers=worker,
            json=dict(payload=body, command_ref=ref),
        )

    assert execute().status_code == 200
    assert execute().json()["replayed"]
    assert call(c, worker, POST, body).status_code == 409
    row = db.scalar(select(ApiCommand).filter_by(command_ref=ref))
    assert row.owner_id == rule.owner_id and row.warehouse_id == rule.warehouse_id
    assert set(row.required_permissions) == set(post_rights)
    app = db.scalar(
        select(AppRole)
        .join(AppPrincipalRole)
        .join(AppPrincipal)
        .where(AppPrincipal.code == row.principal_id)
    )
    replace_role_permissions(
        db,
        code=app.code,
        permissions=set(post_rights) - {"task.post"},
        expected_version=app.version,
    )
    db.commit()
    assert execute().status_code == 404
    db.expire_all()
    assert (_on_hand(db, source.id), _on_hand(db, target.id)) == (14, 8)


def test_no_confirm_for_another_assignee(db, scene):
    from factoryflow.services.task_service import assign_task

    c, planner, source, target, rule, tid = work(db, scene)
    worker = role(db, scene, "movement-posting")
    body = proof(c, worker, rule, tid)
    assign_task(db, task_id=tid, assignee=uniq("other"))
    db.commit()
    assert call(c, worker, POST, body).status_code == 403
    db.expire_all()
    assert _on_hand(db, target.id) == 2
