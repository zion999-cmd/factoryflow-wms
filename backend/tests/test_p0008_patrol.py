"""已发布预警规则由值守巡检，实名岗位仍须处理与复核。"""

from sqlalchemy import select
from factoryflow.audit.models import AuditEvent
from factoryflow.domain.alerts import Alert
from factoryflow.domain.models import StockLedger
from factoryflow.identity import (
    create_role,
    create_service_principal,
    grant_role,
    set_scopes,
    login,
)
from test_p00051_capability_http_matrix import scene, call, operator, uniq
from test_p0007_alerts import case, ok as alert_ok, READ, SCAN, CONFIG, HANDLE
from test_p0007_integration import link
import test_p0007_integration as ig
from test_p0008_duty import send, ok, due, publish


def arrange(db, scene, c, key, rights):
    wh, owner = key["warehouse_id"], key["owner_id"]
    code, group = uniq("scan"), uniq("group")
    a, pw = create_service_principal(db, code=code)
    base = rights | {"alert.read", "alert.scan", "stock.read"}
    create_role(db, code=group, permissions=base | {"schedule.run"})
    grant_role(db, code=code, role_code=group)
    set_scopes(db, code=code, warehouse_ids={wh}, owner_ids={owner})
    db.commit()
    token = login(db, code=code, password=pw)["access_token"]
    db.commit()
    h = {"Authorization": "Bearer " + token}
    u = operator(
        db,
        scene,
        permissions=base | {"alert.configure", "schedule.read", "schedule.manage"},
    )
    scope = dict(warehouse_id=wh, owner_id=owner, kind="risk." + key["kind"])
    rows = ok(send(c, u, 1, dict(**scope, action="sources")))["rows"]
    assert len(rows) == 1
    plan = dict(
        **scope,
        worker_id=a.id,
        source_id=rows[0]["source_id"],
        dispatch=False,
        minutes=20,
        version=0,
    )
    assert send(c, u, 1, dict(plan, dispatch=True, action="preview")).status_code == 409
    assert call(c, h, SCAN, dict(key, action="scan", version=1)).status_code == 404
    row = publish(c, u, plan)

    def scan():
        ticket = ok(send(c, h, 3, scope))
        result = ok(send(c, h, 4, dict(**scope, **ticket)))
        assert result["outcome"] == "scanned", result
        return result["evidence"]["scan"]

    return row, scan, code


def test_daily_alert(db, scene, case):
    c, user, _, handler, person, key, config = case
    row, scan, actor = arrange(db, scene, c, key, set())
    assert scan() == dict(created=1, matches=1, version=1)
    due(db, row)
    assert scan() == dict(created=0, matches=1, version=1)
    (item,) = alert_ok(c, handler, READ, dict(key, action="inbox", mine=True))["rows"]
    assert item["state"] == "open" and item["assignee"] == person
    events = list(
        db.scalars(
            select(AuditEvent).filter_by(action="alert.recorded", actor_id=actor)
        )
    )
    assert len(events) == 3 and all(e.actor_type == "service" for e in events)
    assert not db.scalar(
        select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"])
    )


def test_waiting_message_backlog_is_cleared_only_after_manual_recovery(db, scene, link):
    c, user, svc, route, msg, _ = link
    ig.publish(c, user, route, msg)
    line = dict(msg["data"]["lines"][0], required_qty="4")
    change = ig.later(
        msg, 2, action="revise", data=dict(msg["data"], lines=[line], reason="补料")
    )
    ig.send(link, change)
    assert ig.handle(link, change)["state"] == "waiting"
    key = dict(route, kind="exchange_production")
    rights = {"integration.read", "production.read"}
    from test_p0007_counting_closure import _staff

    staff, code = _staff(
        db, scene, "duty-handler", rights | {"alert.read", "alert.handle"}
    )
    (target,) = alert_ok(c, user, READ, dict(key, action="people", search=code))["rows"]
    config = dict(
        key,
        action="preview",
        threshold="1",
        version=0,
        severity="high",
        enabled=True,
        recipient=target["id"],
    )
    preview = alert_ok(c, user, READ, config)
    alert_ok(
        c,
        user,
        CONFIG,
        dict(config, action="publish", digest=preview["digest"], note="跟进生产消息"),
    )
    row, scan, _ = arrange(db, scene, c, key, rights)
    assert scan()["created"] == 1
    (case,) = alert_ok(c, user, READ, dict(key, action="inbox"))["rows"]
    assert case["message_id"] == change["message_id"]
    assert not db.scalar(
        select(ig.ProductionOrder.id).filter_by(warehouse_id=key["warehouse_id"])
    )
    ig.send(link, msg)
    assert ig.handle(link, msg)["state"] == "executed"
    assert ig.handle(link, change, 2)["state"] == "executed"
    due(db, row)
    assert scan()["matches"] == 0
    assert db.get(Alert, case["id"]).state == "open"
    (order,) = db.scalars(
        select(ig.ProductionOrder).filter_by(warehouse_id=key["warehouse_id"])
    )
    assert order.version == 2 and order.lines[0].qty == 4
    assert not db.scalar(
        select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"])
    )
    operation = dict(key, alert_id=case["id"], note="已核对业务结果")
    assert (
        alert_ok(c, staff, HANDLE, dict(operation, action="handle", version=1))["state"]
        == "handled"
    )
    assert (
        alert_ok(c, staff, HANDLE, dict(operation, action="verify", version=2))["state"]
        == "resolved"
    )
