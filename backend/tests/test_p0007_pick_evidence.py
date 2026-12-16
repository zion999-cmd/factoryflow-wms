"""真实拣货执行人、多行部分过账与非出库路径隔离。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.approvals import ApiCommand
from factoryflow.audit import AuditEvent
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.services.inventory_service import invariant_violations
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage, _stocked
from test_p0007_packing import ok
from test_p0007_remaining import allocate, demand, reserve, task


def setup_pick(db, scene):
    client, auth = http(db), operator(db, scene)
    stage = _stage(db, scene)
    _stocked(db, client, auth, scene, 10)
    key = demand(client, auth, scene, stage, [4, 3])
    allocate(client, auth, key)
    reserve(client, auth, key)
    tid = task(client, auth, key, stage)
    ok(client, auth, "CAP-TASK-008", {"task_id": tid, "assignee": "picker"})
    return client, auth, key, tid


def test_actual_actor_and_short_reason_then_next_line(db, scene):
    client, auth, key, tid = setup_pick(db, scene)
    path = "/v1/capabilities/CAP-OUT-004"
    request = {"task_id": tid, "line_no": 1, "qty": "3"}
    body = {"command_ref": uniq("pick"), "payload": request}
    response = client.post(path, headers=auth, json=body)
    assert response.status_code == 200, response.text
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == body["command_ref"]))
    execution = db.scalars(select(TaskExecution).join(TaskLine).where(
        TaskLine.task_id == tid, TaskExecution.kind == "confirm")).one()
    assert execution.actor == actor
    assert execution.short_reason == "unknown"
    assert client.post(path, headers=auth, json=body).json()["replayed"]
    assert ok(client, auth, "CAP-OUT-004", {"task_id": tid})["task_state"] == "partially_posted"
    from factoryflow.services.onboarding_rules import _active_tasks

    db.expire_all()
    partial = db.get(WarehouseTask, tid)
    assert partial.task_no in _active_tasks(db, location_id=partial.lines[1].from_location_id)
    inbox = ok(client, auth, "CAP-WEB-004", {"search": partial.task_no, "open_only": True})
    assert [r["state"] for r in inbox["rows"]] == ["partially_posted"]
    line2 = {**request, "line_no": 2, "short_reason": "damage", "note": "两件完好，余一件待核实"}
    assert call(client, auth, "CAP-OUT-004", line2).status_code == 422
    ok(client, auth, "CAP-OUT-004", {**line2, "qty": "2"})
    assert ok(client, auth, "CAP-OUT-004", {"task_id": tid})["task_state"] == "posted"
    db.expire_all()
    order = db.get(OutboundOrder, key)
    assert [line.picked_qty for line in order.lines] == [3, 2]
    row = ok(client, auth, "CAP-WEB-004", {"search": db.get(WarehouseTask, tid).task_no})["rows"][0]
    assert [line["short_reason"] for line in row["lines"]] == ["unknown", "damage"]
    assert all(line["confirmed_by"] == actor for line in row["lines"])
    assert [D(line["pick_difference"]) for line in row["lines"]] == [1, 1]
    assert row["lines"][1]["confirmation_note"] == line2["note"]
    assert db.scalar(select(AuditEvent.id).where(AuditEvent.actor_id == actor, AuditEvent.action == "task.posted"))
    assert not invariant_violations(db, warehouse_id=scene["wh"].id)


def test_generic_commands_cannot_confirm_or_post_an_outbound_pick(db, scene):
    client, auth, key, tid = setup_pick(db, scene)
    request = {"task_id": tid, "line_no": 1, "qty": "4"}
    refused = call(client, auth, "CAP-TASK-010", request)
    assert refused.status_code == 409 and "拣货" in refused.text
    ok(client, auth, "CAP-OUT-004", request)
    refused = call(client, auth, "CAP-PA-005", {"task_id": tid})
    assert refused.status_code == 409 and "拣货" in refused.text
    db.expire_all()
    assert db.get(OutboundOrder, key).lines[0].picked_qty == 0
    assert not invariant_violations(db, warehouse_id=scene["wh"].id)
