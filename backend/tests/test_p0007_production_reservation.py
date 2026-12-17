"""生产工单与销售共用同一库存保护。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.approvals import ApiCommand
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.reservation import ReservationAllocation
from factoryflow.security.authorization import DataScope
from factoryflow.services import production_reservation
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked
from test_p0007_production import WRITE, create, intent, ok
from test_p0007_putaway import after_wait
from test_p0007_shelf_life import stocked

CLAIM, ANALYSE = "CAP-PROD-004", "CAP-PROD-003"


def released(client, auth, scene, qty):
    key = ok(client, auth, WRITE, create(scene, **intent(scene, str(qty))))["id"]
    body = {"action": "release", "order_id": key, "version": 1}
    row = ok(client, auth, WRITE, body)
    return {"order_id": key, "version": row["version"]}


def stock(db, scene):
    db.expire_all()
    on_hand, reserved = db.execute(select(func.sum(StockBalance.on_hand), func.sum(StockBalance.reserved)).where(
        StockBalance.warehouse_id == scene["wh"].id, StockBalance.product_id == scene["product"].id)).one()
    return on_hand, reserved, db.scalar(select(func.count()).select_from(StockLedger))


def test_partial_claim_additional_supply_and_release(db, scene):
    client, auth = http(db), operator(db, scene)
    _stocked(db, client, auth, scene, 6)
    key = released(client, auth, scene, 10)
    initial = stock(db, scene)
    reserve = key | {"action": "reserve"}
    ref = uniq("claim")
    envelope = {"command_ref": ref, "payload": reserve}
    first = client.post("/v1/capabilities/" + CLAIM, headers=auth, json=envelope)
    assert first.status_code == 200, first.text
    replay = client.post("/v1/capabilities/" + CLAIM, headers=auth, json=envelope)
    assert replay.json()["replayed"] and replay.json()["result"] == first.json()["result"]
    assert call(client, auth, CLAIM, reserve).status_code == 409
    assert stock(db, scene) == (6, 6, initial[2])
    key["version"] = first.json()["result"]["version"]
    part = ok(client, auth, ANALYSE, key)["rows"][0]
    assert D(part["covered"]) == 6 and D(part["gap"]) == 4
    assert call(client, auth, CLAIM, key | {"action": "reserve"}).status_code == 409
    _stocked(db, client, auth, scene, 7)
    change = ok(client, auth, CLAIM, key | {"action": "reserve"})
    assert D(change["lines"][0]["qty"]) == 4
    key["version"] = change["version"]
    assert ok(client, auth, ANALYSE, key)["ready"]
    new_order = released(client, auth, scene, 4)
    need = ok(client, auth, ANALYSE, new_order)["rows"][0]
    assert D(need["production"]) == 0 and D(need["gap"]) == 1
    ok(client, auth, CLAIM, new_order | {"action": "reserve"})
    count = stock(db, scene)
    assert count[:2] == (13, 13)
    other = operator(db, scene, owner=scene["oy"].id)
    release = key | {"action": "release_claims", "reason": "原计划推迟"}
    assert call(client, other, CLAIM, release).status_code == 404
    assert stock(db, scene) == count
    result = ok(client, auth, CLAIM, release)
    assert D(result["lines"][0]["qty"]) == 10
    assert stock(db, scene) == (13, 3, count[2])
    assert call(client, auth, CLAIM, release).status_code == 409


def test_held_batch_stays_protected_but_does_not_count_as_ready(db, scene):
    from datetime import datetime, timezone

    client, auth, lot, identity = stocked(db, scene)
    key = released(client, auth, scene, 8)
    assert call(client, auth, CLAIM, key | {"action": "reserve"}).status_code == 409
    from datetime import timedelta
    lot.expiry_date = datetime.now(timezone.utc).date() + timedelta(days=10)
    db.commit()
    result = ok(client, auth, CLAIM, key | {"action": "reserve"})
    key["version"] = result["version"]
    from test_p0007_lot_trace import CAP, criteria
    query = criteria(scene, view="production", lot_id=lot.id)
    row, = ok(client, auth, CAP, query)["rows"]
    assert row["order_id"] == key["order_id"] and D(row["qty"]) == 8
    assert not ok(client, auth, CAP, query | {"view": "reserved"})["rows"]
    assert call(client, operator(db, scene, permissions={"stock.read"}), CAP, query).status_code == 403
    lot.batch_blocked = True
    db.commit()
    facts = ok(client, auth, ANALYSE, key)
    row, = facts["rows"]
    assert not facts["ready"] and D(row["gap"]) == 8 and D(row["blocked_claim"]) == 8
    assert stock(db, scene)[:2] == (10, 8)
    ok(client, auth, CLAIM, key | {"action": "release_claims", "reason": "批次问题"})
    assert stock(db, scene)[:2] == (10, 0)
    assert not ok(client, auth, CAP, query)["rows"]


def test_racing_claim_rechecks_scope_and_version(db, scene, engine):
    client, auth = http(db), operator(db, scene)
    _stocked(db, client, auth, scene, 8)
    first = {"command_ref": uniq("actor"), "payload": create(scene)}
    response = client.post("/v1/capabilities/" + WRITE, headers=auth, json=first)
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == first["command_ref"]))
    key = response.json()["result"]["id"]
    ok(client, auth, WRITE, {"action": "release", "order_id": key, "version": 1})
    body = {"action": "reserve", "order_id": key, "version": 2}
    scope = DataScope(frozenset({scene["wh"].id}), frozenset({scene["ox"].id}))
    production_reservation.apply(db, scope, actor, body)
    db.rollback()
    assert stock(db, scene)[:2] == (8, 0)
    production_reservation.apply(db, scope, actor, body)
    after_wait(engine, db, lambda: call(client, auth, CLAIM, body))
    assert stock(db, scene)[:2] == (8, 8)
    assert db.scalar(select(func.count()).select_from(ReservationAllocation).where(
        ReservationAllocation.location_id == scene["bin"].id)) == 1


def test_move_must_carry_whole_claim_and_cannot_release_on_road(db, scene):
    from test_p00051_http_movement import _transfer_order

    client, auth = http(db), operator(db, scene)
    identity = _stocked(db, client, auth, scene, 8)
    key = released(client, auth, scene, 6)
    key["version"] = ok(client, auth, CLAIM, key | {"action": "reserve"})["version"]
    for qty in (3, 6):
        transfer = _transfer_order(db, scene, identity, qty)
        task = ok(client, auth, "CAP-MV-003", {"order_id": transfer.id})["task_id"]
        ok(client, auth, "CAP-TASK-008", {"task_id": task, "assignee": "mover"})
        start = call(client, auth, "CAP-TASK-011", {"task_id": task})
        if qty == 3:
            assert start.status_code == 409
            continue
        assert start.status_code == 200
        assert not ok(client, auth, ANALYSE, key)["ready"]
        assert call(client, auth, CLAIM, key | {"action": "release_claims", "reason": "在途"}).status_code == 409
        ok(client, auth, "CAP-TASK-010", {"task_id": task, "line_no": 1})
        ok(client, auth, "CAP-MV-001", {"task_id": task})
    result = ok(client, auth, ANALYSE, key)
    assert result["ready"]
    assert result["rows"][0]["positions"][0]["location"] == scene["bin2"].code
    assert stock(db, scene)[:2] == (8, 6)


def test_cross_warehouse_cannot_remove_plant_claim(db, scene):
    import pytest
    from factoryflow.domain.masterdata import Zone
    from factoryflow.domain.models import Location, Warehouse
    from factoryflow.errors import ConflictError
    from factoryflow.services import transfer_service

    client, auth = http(db), operator(db, scene)
    identity = _stocked(db, client, auth, scene, 8)
    key = released(client, auth, scene, 5)
    ok(client, auth, CLAIM, key | {"action": "reserve"})
    before = stock(db, scene)
    warehouse = scene["wh"].id
    other = Warehouse(code=uniq("DEST"), name="调入仓")
    zone = Zone(warehouse_id=warehouse, code=uniq("ROAD"), name="在途", kind="in_transit")
    db.add_all([zone, other])
    db.flush()
    target = Location(warehouse_id=other.id, code=uniq("TO"), name="接收", kind="bulk")
    db.add_all([target, Location(warehouse_id=warehouse, code=uniq("TR"), name="运输",
                                 kind="bulk", zone_id=zone.id)])
    db.flush()
    order = transfer_service.create_transfer_order(db, order_no=uniq("CROSS"), warehouse_id=warehouse,
        kind="cross_warehouse", to_warehouse_id=other.id, lines=[{"identity_id": identity.id, "qty": D(8),
        "from_location_id": scene["bin"].id, "to_location_id": target.id}])
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    db.commit()
    with pytest.raises(ConflictError, match="本仓工单占用"):
        transfer_service.start_transfer_task(db, task.id)
    db.rollback()
    assert stock(db, scene) == before
