"""生产需求、审批及只读物料保障。"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.models import StockLedger
from factoryflow.domain.production import ProductionOrder
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p0007_document_review import approver, configure, decision, ok, rule

READ, WRITE = "CAP-PROD-001", "CAP-PROD-002"
SUBMIT, PROGRESS = "CAP-DOC-009", "CAP-DOC-010"


def intent(scene, qty="10"):
    return {"location_id": scene["bin2"].id, "priority": "normal", "custody": "wms",
            "required_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "lines": [{"product_id": scene["product"].id, "qty": qty, "uom": "EA"}]}


def create(scene, **kw):
    return {"action": "create", "order_no": uniq("WORK"), "warehouse_id": scene["wh"].id,
            "owner_id": scene["ox"].id, **intent(scene), **kw}


def submit(client, auth, key, action="submit"):
    progress = ok(client, auth, PROGRESS, {"document_id": key})
    return ok(client, auth, SUBMIT, {"action": action, "document_id": key,
        "revision": progress["revision"], "digest": progress["digest"], "rule_version": progress["rule_version"]})


def test_direct_release_no_posting_replay_and_scope(db, scene):
    client, auth = http(db), operator(db, scene)
    data = create(scene)
    body = {"command_ref": uniq("create"), "payload": data}
    count = db.scalar(select(func.count()).select_from(StockLedger))
    first = client.post("/v1/capabilities/" + WRITE, headers=auth, json=body)
    assert first.status_code == 200, first.text
    key = first.json()["result"]["id"]
    assert client.post("/v1/capabilities/" + WRITE, headers=auth, json=body).json()["result"]["id"] == key
    assert call(client, auth, WRITE, data).status_code == 409
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, READ, {"order_id": key})["total"] == 0
    release = {"action": "release", "order_id": key, "version": 1}
    assert call(client, other, WRITE, release).status_code == 404
    row = ok(client, auth, WRITE, release)
    assert row["state"] == "released" and row["version"] == 2
    assert call(client, auth, WRITE, release).status_code == 409
    assert db.scalar(select(func.count()).select_from(StockLedger)) == count
    assert ok(client, auth, READ, {"search": "%", "limit": 1})["total"] == 0
    assert ok(client, auth, READ, {"order_id": key})["rows"][0]["lines"][0]["sku"] == scene["product"].sku


def test_review_revision_reject_and_resubmit(db, scene):
    client, auth = http(db), operator(db, scene)
    first, r1 = approver(db, scene)
    second, r2 = approver(db, scene)
    configure(client, auth, {**rule(scene, [r1, r2], "production"), "min_qty": "5", "uom": "EA"})
    key = ok(client, auth, WRITE, create(scene))["id"]
    release = {"action": "release", "order_id": key, "version": 1}
    assert call(client, auth, WRITE, release).status_code == 409
    submit(client, auth, key)
    assert submit(client, auth, key, "withdraw")["state"] == "withdrawn"
    review = submit(client, auth, key)
    assert ok(client, first, "CAP-DOC-004", decision(review, "reject"))["state"] == "rejected"
    review = submit(client, auth, key)
    current = ok(client, first, "CAP-DOC-004", decision(review))
    assert ok(client, second, "CAP-DOC-004", decision(current))["state"] == "approved"
    edit = {**release, **intent(scene, "8"), "action": "revise", "custody": "mes", "reason": "调整交接责任"}
    assert ok(client, auth, WRITE, edit)["version"] == 2
    assert call(client, auth, WRITE, release | {"version": 2}).status_code == 409
    history = ok(client, auth, PROGRESS, {"document_id": key})["history"]
    assert history[0]["state"] == "invalidated"
    review = submit(client, auth, key)
    assert review["custody"] == "mes" and review["digest"] != history[0]["digest"]
    current = ok(client, first, "CAP-DOC-004", decision(review))
    ok(client, second, "CAP-DOC-004", decision(current))
    assert ok(client, auth, WRITE, release | {"version": 2})["state"] == "released"


def test_invalid_lines_and_cancel(db, scene):
    client, auth = http(db), operator(db, scene)
    data = create(scene)
    line, = data["lines"]
    for extra in ({"qty": "0"}, {"qty": "2.00001"}, {"uom": "kg"}, {}):
        payload = data | {"lines": [line | extra] if extra else [line, line]}
        # 契约在进入服务前拒绝超过四位小数的输入。
        expected = 400 if extra == {"qty": "2.00001"} else 422
        assert call(client, auth, WRITE, payload).status_code == expected
    assert call(client, auth, WRITE, data | {"location_id": scene["dock"].id}).status_code == 409
    assert not db.scalar(select(ProductionOrder.id).where(ProductionOrder.order_no == data["order_no"]))
    key = ok(client, auth, WRITE, data)["id"]
    payload = {"order_id": key, "version": 1, "action": "cancel", "reason": "生产计划取消"}
    assert ok(client, auth, WRITE, payload)["state"] == "cancelled"
    assert call(client, auth, WRITE, payload | {"version": 2}).status_code == 409


def test_coverage_no_double_deduction_and_no_write(db, scene):
    from test_p00051_http_outbound import _stage, _stocked
    from test_p0007_remaining import demand, allocate, reserve

    client, auth = http(db), operator(db, scene)
    _stocked(db, client, auth, scene, 10)
    key = demand(client, auth, scene, _stage(db, scene), [4])
    data = create(scene)
    order = ok(client, auth, WRITE, data)
    body = {"order_id": order["id"], "version": 1}
    read = "CAP-PROD-003"
    before = ok(client, auth, read, body)["rows"][0]
    assert D(before["sales"]) == 4 and D(before["gap"]) == 4
    allocate(client, auth, key)
    reserve(client, auth, key)
    ok(client, auth, WRITE, body | {"action": "release"})
    count = db.scalar(select(func.count()).select_from(StockLedger))
    after = ok(client, auth, read, body | {"version": 2})["rows"][0]
    assert D(after["sales"]) == 0 and D(after["available"]) == 6 and D(after["gap"]) == 4
    assert D(after["production"]) == 0
    scenario = {k: data[k] for k in ("warehouse_id", "owner_id", "required_at", "lines")}
    impact = ok(client, auth, read, scenario)
    assert not impact["ready"] and D(impact["rows"][0]["production"]) == 10
    assert D(impact["rows"][0]["at_risk_if_prioritised"]) == 6
    assert D(impact["rows"][0]["gap"]) == 10
    assert db.scalar(select(func.count()).select_from(StockLedger)) == count
    assert ok(client, auth, READ, {})["total"] == 1
    limited = operator(db, scene, permissions={"production.read", "stock.read"})
    # 能力目录与调用网关对缺少契约权限的调用方统一隐藏该能力。
    assert call(client, limited, read, scenario).status_code == 404


def test_plan_not_on_hand_and_expiring_material(db, scene):
    from test_p0007_arrival import setup, change
    from test_p0007_shelf_life import stocked

    client, auth, lot, identity = stocked(db, scene)
    client, auth, notice, window = setup(db, scene)
    plan = ok(client, auth, "CAP-IN-014", notice)
    data = create(scene)
    what = {k: data[k] for k in ("warehouse_id", "owner_id", "required_at", "lines")}
    what["required_at"] = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    def row():
        result = ok(client, auth, "CAP-PROD-003", what)
        assert not result["ready"]
        return result["rows"][0]
    first = row()
    assert D(first["expires_before_need"]) == 10 and D(first["gap"]) == 10
    assert D(first["expected"]) == 6 and D(first["scheduled"]) == 0
    ok(client, auth, "CAP-IN-014", change(plan, "revise", expected_at=notice["expected_at"], reason="已预约",
                                         lines=notice["lines"], **window))
    second = row()
    assert D(second["expected"]) == 0 and D(second["scheduled"]) == 6
    assert D(second["later_or_unknown"]) == 4 and D(second["gap"]) == 10


def test_creation_race_rechecks_reference(db, scene, engine):
    from factoryflow.services import production_service
    from factoryflow.security.authorization import DataScope
    from test_p0007_putaway import after_wait
    from factoryflow.approvals import ApiCommand

    client, auth = http(db), operator(db, scene)
    first = {"command_ref": uniq("actor"), "payload": create(scene)}
    assert client.post("/v1/capabilities/" + WRITE, headers=auth, json=first).status_code == 200
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == first["command_ref"]))
    payload = create(scene)
    scope = DataScope(warehouse_ids=frozenset({scene["wh"].id}), owner_ids=frozenset({scene["ox"].id}))
    production_service.change(db, scope, actor, payload)
    after_wait(engine, db, lambda: call(client, auth, WRITE, payload))
    assert ok(client, auth, READ, {"search": payload["order_no"]})["total"] == 1


def test_multi_material_scope_and_version_rollback(db, scene):
    from factoryflow.domain.models import Product
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import production_service
    from factoryflow.approvals import ApiCommand

    client, auth = http(db), operator(db, scene)
    second = Product(sku=uniq("raw"), name="辅料", owner_id=scene["ox"].id, uom="KG", decimals_allowed=True)
    foreign = Product(sku=uniq("hidden"), name="不属于本工单", owner_id=scene["oy"].id, uom="KG", decimals_allowed=True)
    db.add_all([second, foreign])
    db.commit()
    data = create(scene)
    data["lines"].append({"product_id": foreign.id, "qty": "0.1234", "uom": "KG"})
    assert call(client, auth, WRITE, data).status_code == 404
    assert ok(client, auth, READ, {})["total"] == 0
    data["lines"][-1]["product_id"] = second.id
    ref = uniq("materials")
    response = client.post("/v1/capabilities/" + WRITE, headers=auth, json={"command_ref": ref, "payload": data})
    assert response.status_code == 200, response.text
    key = response.json()["result"]["id"]
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == ref))
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    change = {"order_id": key, "version": 1, "action": "revise", "reason": "移除辅料", **intent(scene)}
    production_service.change(db, scope, actor, change)
    db.rollback()
    row, = ok(client, auth, READ, {"order_id": key})["rows"]
    assert row["version"] == 1 and len(row["lines"]) == 2
    plan = ok(client, auth, "CAP-PROD-003", {"order_id": key, "version": 1})
    assert [(r["uom"], D(r["gap"])) for r in plan["rows"]] == [("EA", 10), ("KG", D("0.1234"))]
    assert ok(client, auth, WRITE, change)["version"] == 2
    assert call(client, auth, "CAP-PROD-003", {"order_id": key, "version": 1}).status_code == 409
