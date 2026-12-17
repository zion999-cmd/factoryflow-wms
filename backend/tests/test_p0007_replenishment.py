"""按实际补货策略、库位、批次与任务校验。"""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from factoryflow.domain.task import WarehouseTask
from factoryflow.services import replenishment_service as service
from factoryflow.services.locks import acquire_scope_lock
from test_p00051_capability_http_matrix import call, http, operator, scene
from test_p00054_ops import _rule_with_stock, _on_hand
from test_p0007_packing import ok
from test_p0007_putaway import after_wait
from test_p0007_shelf_life import stocked, today

CAP = "CAP-IE-001"


def test_rule_reads_and_changes_refuse_wrong_owner(db, scene):
    rule, source, target = _rule_with_stock(db, scene)
    task = service.create_task(db, rule=rule, qty="4")
    db.commit()
    client, other = http(db), operator(db, scene, owner=scene["oy"].id)
    assert not ok(client, other, CAP, {"action": "list_rules", "warehouse_id": rule.warehouse_id})["rows"]
    for payload in [{"action": "list_tasks"}, {"action": "evaluate"}, {"action": "create_task", "qty": "1"},
                    {"action": "set_rule_enabled", "enabled": False}]:
        assert call(client, other, CAP, dict(payload, rule_id=rule.id)).status_code == 404
    assert call(client, other, CAP, {"action": "confirm_task", "task_id": task.id}).status_code == 404
    db.expire_all()
    assert rule.enabled and task.state == "created" and _on_hand(db, target.id) == 2


def test_expiry_prevents_confirmation_and_rebooking(db, scene):
    client, auth, lot, identity = stocked(db, scene)
    rule = service.create_rule(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                               product_id=lot.product_id, from_location_id=scene["bin"].id,
                               to_location_id=scene["bin2"].id, min_level="3", target_level="6", uom="EA")
    db.commit()
    task = ok(client, auth, CAP, {"action": "create_task", "rule_id": rule.id, "qty": "6"})["task"]["task_id"]
    lot.expiry_date = today() - timedelta(days=1)
    db.commit()
    assert call(client, auth, CAP, {"action": "confirm_task", "task_id": task}).status_code == 409
    assert _on_hand(db, scene["bin"].id) == 10 and _on_hand(db, scene["bin2"].id) == 0
    ok(client, auth, CAP, {"action": "cancel_task", "task_id": task, "reason": "批次过期"})
    plan = ok(client, auth, CAP, {"action": "evaluate", "rule_id": rule.id})["evaluation"]
    assert Decimal(plan["suggested_qty"]) == 0 and "no_free_source_stock" in plan["reasons"]


def test_booking_waits_and_rechecks_coverage(engine, db, scene):
    rule, source, target = _rule_with_stock(db, scene)
    client, auth = http(db), operator(db, scene)
    acquire_scope_lock(db, rule.warehouse_id)
    service.create_task(db, rule=rule, qty="13")
    after_wait(engine, db, lambda: call(client, auth, CAP, {"action": "create_task",
                                                          "rule_id": rule.id, "qty": "13"}))
    assert len(db.scalars(select(WarehouseTask).where(WarehouseTask.source_type == "replenishment_rule",
                                                       WarehouseTask.source_id == str(rule.id))).all()) == 1
    assert _on_hand(db, target.id) == 2


def test_rules_page_and_stale_source_refusal(db, scene):
    rule, source, target = _rule_with_stock(db, scene)
    client, auth = http(db), operator(db, scene)
    lookup = {"action": "list_rules", "warehouse_id": rule.warehouse_id,
              "search": target.code, "limit": 1}
    result = ok(client, auth, CAP, lookup)
    assert result["total"] == 1 and result["rows"][0]["source"] == source.code
    assert ok(client, auth, CAP, lookup | {"offset": 1})["rows"] == []
    assert ok(client, auth, CAP, lookup | {"search": "%"})["total"] == 0
    assert call(client, auth, CAP, {"action": "create_task", "rule_id": rule.id, "qty": "7",
                                    "from_location_id": target.id}).status_code == 409
    assert ok(client, auth, CAP, {"action": "list_tasks", "rule_id": rule.id})["total"] == 0
    assert _on_hand(db, target.id) == 2 and _on_hand(db, source.id) == 20


def test_confirm_competition_posts_once(engine, db, scene):
    rule, source, target = _rule_with_stock(db, scene)
    client, auth = http(db), operator(db, scene)
    body = {"action": "create_task", "rule_id": rule.id, "qty": "6"}
    task = ok(client, auth, CAP, body)["task"]["task_id"]
    acquire_scope_lock(db, rule.warehouse_id)
    service.confirm_task(db, task_id=task, actor="picker")
    after_wait(engine, db, lambda: call(client, auth, CAP, {"action": "confirm_task", "task_id": task}))
    db.expire_all()
    assert _on_hand(db, source.id) == 14 and _on_hand(db, target.id) == 8
    result = ok(client, auth, CAP, {"action": "list_tasks", "rule_id": rule.id})
    assert result["total"] == 1 and result["rows"][0]["state"] == "posted"


def test_whole_task_and_transaction_recheck(db, scene, monkeypatch):
    from factoryflow.domain.models import Location, Warehouse
    rule, source, target = _rule_with_stock(db, scene)
    client, auth = http(db), operator(db, scene)
    task = service.create_task(db, rule=rule, qty="4")
    db.commit()
    params = dict(task.params)
    other = Warehouse(code="ALT" + str(rule.id), name="另一仓库")
    db.add(other)
    db.flush()
    hidden = Location(warehouse_id=other.id, code="ALT", name="异仓库位", kind="bulk")
    db.add(hidden)
    db.flush()
    task.params = params | {"to_location_id": hidden.id}
    db.commit()
    data = {"action": "confirm_task", "task_id": task.id}
    assert call(client, auth, CAP, data).status_code == 404
    assert call(client, auth, CAP, {"action": "list_tasks", "rule_id": rule.id}).status_code == 404
    task.params = params
    db.commit()
    original = service._move_stock
    def fail_after_move(*args, **kwargs):
        from factoryflow.errors import ConflictError
        original(*args, **kwargs)
        raise ConflictError("测试过账后事务回滚")
    monkeypatch.setattr(service, "_move_stock", fail_after_move)
    assert call(client, auth, CAP, data).status_code == 409
    db.expire_all()
    assert task.state == "created" and _on_hand(db, source.id) == 20 and _on_hand(db, target.id) == 2
    monkeypatch.setattr(service, "_move_stock", original)
    body = {"command_ref": "repl-" + str(task.id), "payload": data}
    for repeat in [False, True]:
        result = client.post("/v1/capabilities/" + CAP, headers=auth, json=body)
        assert result.status_code == 200 and bool(result.json().get("replayed")) == repeat
    assert _on_hand(db, target.id) == 6 and _on_hand(db, source.id) == 16


def test_two_batches_at_one_source_never_double_book(db, scene):
    client, auth, lot, first = stocked(db, scene)
    _, _, _, second = stocked(db, scene)
    source, target = scene["bin"], scene["bin2"]
    rule = service.create_rule(db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id,
                               product_id=lot.product_id, from_location_id=source.id,
                               to_location_id=target.id, min_level="12", target_level="19", uom="EA")
    db.commit()
    tasks = []
    for qty, identity in [(10, first), (9, second)]:
        plan = ok(client, auth, CAP, {"action": "evaluate", "rule_id": rule.id})["evaluation"]
        assert Decimal(plan["suggested_qty"]) == qty
        key = ok(client, auth, CAP, {"action": "create_task", "rule_id": rule.id,
                                     "qty": str(qty)})["task"]["task_id"]
        assert db.get(WarehouseTask, key).lines[0].identity_id == identity.id
        tasks.append(key)
    assert _on_hand(db, source.id) == 20 and _on_hand(db, target.id) == 0
    for key in reversed(tasks):
        ok(client, auth, CAP, {"action": "confirm_task", "task_id": key})
    db.expire_all()
    assert _on_hand(db, source.id) == 1 and _on_hand(db, target.id) == 19
