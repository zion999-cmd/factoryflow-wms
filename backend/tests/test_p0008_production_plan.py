"""D0051 — a plan signature is scoped to one digital production step."""

import pytest
from sqlalchemy import select

from factoryflow.audit.models import AuditEvent
from factoryflow.approvals import ApiCommand
from factoryflow.domain.production import ProductionOrder
from factoryflow.identity import revoke_delegation, set_scopes
from test_p00051_capability_http_matrix import call, http, scene
from test_p00051_third_review import _delegated_agent
from test_p00065_rework import ROOT, offer
from test_p0007_counting_closure import _staff
from test_p0007_production import create, WRITE
from test_p0007_production_execution import EXEC


@pytest.mark.parametrize("outcome", ["execute", "revoke", "rescope"])
def test_confirmed_production_step(db, scene, outcome):
    c = http(db)
    rights = {
        "production.read",
        "production.write",
        "stock.read",
        "task.write",
        "task.post",
        "task.execute",
        "copilot.use",
    }
    u, parent = _staff(db, scene, "scheduler", rights)
    agent, h = _delegated_agent(db, scene, user_code=parent, permissions=rights)
    payload = create(scene)
    assert call(c, h, WRITE, payload).status_code == 404
    for key, args in [
        (WRITE, dict(action="cancel", order_id=1, version=1, reason="不能代签")),
        (
            EXEC,
            dict(
                action="consume",
                order_id=1,
                version=1,
                event_no="physical",
                task_id=1,
                qty="1",
            ),
        ),
    ]:
        assert (
            offer(c, h, [dict(key=key, payload=args)], args["action"]).status_code
            == 422
        )
    order = select(ProductionOrder).filter_by(order_no=payload["order_no"])
    offered = offer(c, h, [dict(key=WRITE, payload=payload)])
    assert offered.status_code == 200, offered.text
    job = offered.json()
    path = ROOT + "/jobs/" + job["id"]
    (entry,) = c.get(ROOT + "/reviews", headers=u).json()
    decision = dict(accept=True, revision=entry["revision"], digest=entry["digest"])
    release = c.post(ROOT + "/reviews/" + job["id"], headers=u, json=decision)
    assert release.status_code == 200
    assert db.scalar(order) is None
    if outcome == "revoke":
        revoke_delegation(db, agent_code=agent, delegator_code=parent)
    if outcome == "rescope":
        set_scopes(
            db, code=parent, warehouse_ids={scene["wh"].id}, owner_ids={scene["oy"].id}
        )
    db.commit()
    res = c.post(
        path + "/resume", headers=h, json=dict(revision=release.json()["revision"])
    )
    db.expire_all()
    actual = db.scalar(order)
    audit = select(AuditEvent).filter_by(action="production.delegated", actor_id=parent)
    if outcome != "execute":
        assert actual is None and db.scalar(audit) is None
        assert res.status_code == (401 if outcome == "revoke" else 403)
        if outcome == "rescope":
            assert c.get(path, headers=h).status_code == 403
        return
    assert (
        res.status_code == 200 and c.get(path, headers=h).json()["state"] == "succeeded"
    )
    assert actual.created_by == actual.responsible == parent and actual.state == "draft"
    (e,) = db.scalars(audit)
    (cmd,) = db.scalars(
        select(ApiCommand).filter_by(principal_id=agent, capability_id=WRITE)
    )
    assert e.entity_id == str(actual.id) and e.sanitized_metadata["agent"] == agent
    assert e.sanitized_metadata["delegation_id"] == cmd.delegation_id
    assert (cmd.delegated_by, cmd.warehouse_id, cmd.owner_id) == (
        parent,
        scene["wh"].id,
        scene["ox"].id,
    )
    assert call(c, h, WRITE, payload).status_code == 404
