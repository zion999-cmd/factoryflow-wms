"""P0007 以真实批次收货、上架与发运验证剩余效期。"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from factoryflow.domain.masterdata import Lot
from factoryflow.domain.models import InventoryIdentity
from factoryflow.services import inventory_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stage
from test_p0007_packing import draft, ok, pick, snapshot
from test_p0007_receipt import posted, start


def today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def batch(db, scene, days):
    scene["product"].batch_tracked = True
    db.commit()
    client, auth, key, receipt = start(db, scene)
    data = {"action": "create_lot", "product_id": scene["product"].id, "code": uniq("B"),
            "supplier_lot": uniq("vendor"), "manufactured_on": str(today() - timedelta(days=30)),
            "expiry_date": str(today() + timedelta(days=days))}
    lot = db.get(Lot, ok(client, auth, "CAP-MD-011", data)["lot"]["id"])
    return client, auth, lot, {"receipt_id": receipt, "line_no": 1, "qty": "10",
                               "lot_code": lot.code, "command_ref": uniq("arr")}


def stocked(db, scene):
    client, auth, lot, data = batch(db, scene, 0)
    ok(client, auth, "CAP-IN-008", data)
    task = ok(client, auth, "CAP-PA-004", {"warehouse_id": scene["wh"].id})["tasks"][0]["task_id"]
    ok(client, auth, "CAP-TASK-008", {"task_id": task, "assignee": "clerk"})
    ok(client, auth, "CAP-TASK-010", {"task_id": task, "line_no": 1, "to_location_id": scene["bin"].id})
    ok(client, auth, "CAP-PA-005", {"task_id": task})
    db.expire_all()
    identity = db.scalars(select(InventoryIdentity).where(InventoryIdentity.lot_id == lot.id)).one()
    return client, auth, lot, identity


def test_batch_is_scoped_by_product(db, scene):
    client, auth, lot, data = batch(db, scene, 2)
    other = operator(db, scene, owner=scene["oy"].id)
    assert ok(client, other, "CAP-MD-011", {"action": "list_lots"})["lots"] == []
    payload = {"action": "create_lot", "product_id": lot.product_id, "code": uniq("X")}
    assert call(client, other, "CAP-MD-011", payload).status_code == 404
    for date in ("2026-02-30", "2025-12-31"):
        invalid = dict(payload, manufactured_on="2026-01-02", expiry_date=date)
        assert call(client, auth, "CAP-MD-011", invalid).status_code == 422


def test_expired_cannot_be_received(db, scene):
    client, auth, lot, data = batch(db, scene, -1)
    assert call(client, auth, "CAP-IN-008", data).status_code == 409
    assert posted(db, scene) == 0


def test_available_and_candidates_exclude_invalid_batch(db, scene):
    client, auth, lot, identity = stocked(db, scene)
    def available():
        return inventory_service.available(db, identity_id=identity.id, location_id=scene["bin"].id)
    assert available().allocatable == 10
    fact = ok(client, auth, "CAP-WEB-003", {"lot_code": lot.code})["rows"][0]
    assert fact["remaining_days"] == 0 and fact["expiry_date"] == fact["business_date"]
    assert fact["supplier_lot"] == lot.supplier_lot and not fact["lot_reason"]
    for attr, value, reason in (("active", False, "lot_inactive"), ("batch_blocked", True, "lot_blocked"),
                                ("expiry_date", today() - timedelta(days=1), "lot_expired")):
        before = getattr(lot, attr)
        setattr(lot, attr, value)
        db.flush()
        assert available().reason == reason and available().allocatable == 0
        assert not inventory_service.candidates(db, warehouse_id=scene["wh"].id,
                                                product_id=lot.product_id, qty=1)
        setattr(lot, attr, before)
        db.flush()


def test_expired_staging_cannot_ship_and_remains_reserved(db, scene):
    client, auth, lot, identity = stocked(db, scene)
    stage = _stage(db, scene)
    key, binding = pick(db, scene, client, auth, stage, 4)
    sid = ok(client, auth, "CAP-WEB-010", draft(key, binding.id, 4))["shipment_id"]
    before = snapshot(db, stage, identity)
    assert before[:2] == (4, 4)
    lot.expiry_date = today() - timedelta(days=1)
    db.commit()
    assert call(client, auth, "CAP-OUT-005", {"shipment_id": sid}).status_code == 409
    assert snapshot(db, stage, identity) == before


def test_after_allocation_expired_pin_is_rejected(db, scene):
    client, auth, lot, identity = stocked(db, scene)
    key = ok(client, auth, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
        "lines": [{"product_id": lot.product_id, "qty": "4"}]})["order_id"]
    ok(client, auth, "CAP-OUT-002", {"order_id": key, "command_ref": uniq("alloc")})
    before = snapshot(db, scene["bin"], identity)
    lot.batch_blocked = True
    db.commit()
    assert call(client, auth, "CAP-OUT-003", {"order_id": key, "command_ref": uniq("pin")}).status_code == 409
    assert snapshot(db, scene["bin"], identity) == before


def test_expired_quarantine_cannot_be_released_but_can_be_blocked(db, scene):
    from test_p0007_putaway import queue
    client, auth, lot, data = batch(db, scene, 1)
    ok(client, auth, "CAP-IN-008", data | {"quality_status": "QUARANTINE"})
    original, = queue(db, data["receipt_id"])
    lot.expiry_date = today() - timedelta(days=1)
    db.commit()
    change = {"identity_id": original.identity_id, "location_id": scene["dock"].id, "qty": "10",
              "approve": True, "reason": "检验后复查效期", "command_ref": uniq("qc")}
    assert call(client, auth, "CAP-RET-005", change).status_code == 409
    result = ok(client, auth, "CAP-RET-005", change | {"approve": False, "command_ref": uniq("block")})
    assert db.get(InventoryIdentity, result["to_identity_id"]).quality_status == "BLOCKED"
    assert posted(db, scene) == 10


def test_hidden_warehouse_does_not_contribute_to_other_locations_or_range(db, scene):
    from decimal import Decimal
    from factoryflow.domain.models import Location, Warehouse
    client, auth, lot, identity = stocked(db, scene)
    wh = Warehouse(code=uniq("other"), name="异仓")
    db.add(wh)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=uniq("dock"), name="月台", kind="dock")
    db.add(dock)
    db.commit()
    for env, number in [(scene | {"wh": wh, "dock": dock}, 4), (scene, 2)]:
        api, who, key, receipt = start(db, env)
        ok(api, who, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": str(number),
                                     "lot_code": lot.code, "command_ref": uniq("add")})
    for offset in [0, 1]:
        result = ok(client, auth, "CAP-WEB-003", {"product_id": lot.product_id, "offset": offset, "limit": 1})
        assert result["total"] == 2 and len(result["rows"]) == 1
        row = result["rows"][0]
        assert row["other_locations"] == 1 and row["warehouse_id"] == scene["wh"].id
        assert Decimal(result["range_on_hand_by_uom"][0]["qty"]) == 12


def test_waiting_receipt_observes_new_batch_hold(engine, db, scene):
    from time import monotonic
    from sqlalchemy import text
    from test_p0007_review_concurrency import _pid_of, _start
    client, auth, lot, data = batch(db, scene, 2)
    lot.batch_blocked = True
    db.flush()
    holder = _pid_of(db)
    worker, result = _start(lambda: call(client, auth, "CAP-IN-008", data))
    try:
        with engine.connect() as observer:
            deadline = monotonic() + 20
            while not observer.scalar(text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() "
                    "and :holder = any(pg_blocking_pids(pid)) and wait_event_type='Lock' "
                    "and exists (select 1 from pg_locks l where l.pid=pg_stat_activity.pid "
                    "and l.relation='lot'::regclass and l.granted))"), {"holder": holder}):
                observer.rollback()
                assert monotonic() < deadline, result
    finally:
        db.commit()
    worker.join(timeout=20)
    assert result.get("result") == "ok" and result["value"].status_code == 409, result
    assert posted(db, scene) == 0


def test_inbound_order_cannot_borrow_another_owners_product(db, scene):
    from test_p0007_document_review import inbound
    client, auth = http(db), operator(db, scene, owner=scene["oy"].id)
    payload = inbound(scene, dispatch=True) | {"owner_id": scene["oy"].id}
    assert call(client, auth, "CAP-IN-006", payload).status_code == 404


def test_product_listing_and_mutations_respect_the_same_lot_scope(db, scene):
    client, auth = http(db), operator(db, scene, owner=scene["oy"].id)
    assert not ok(client, auth, "CAP-MD-013", {"action": "list"})["products"]
    assert call(client, auth, "CAP-MD-013", {"action": "create", "sku": uniq("SKU"), "name": "其他",
                                           "owner_id": scene["ox"].id, "uom": "EA"}).status_code == 404
    assert call(client, auth, "CAP-MD-013", {"action": "update", "product_id": scene["product"].id,
                                           "name": "不应覆盖"}).status_code == 404


def test_receipt_minimum_unknown_short_and_boundary(db, scene):
    from test_p0007_receipt import arrive
    from test_p0007_document_review import inbound
    client, auth, lot, data = batch(db, scene, 14)
    plan = inbound(scene, dispatch=True)
    plan["lines"][0]["min_remaining_days"] = 14
    key = ok(client, auth, "CAP-IN-006", plan)["inbound_order_id"]
    receipt = arrive(client, auth, scene, key)
    data.update(receipt_id=receipt)
    unknown = uniq("unknown")
    assert call(client, auth, "CAP-IN-008", data | {"lot_code": unknown}).status_code == 409
    assert db.scalar(select(Lot.id).where(Lot.code == unknown)) is None
    short = uniq("short")
    ok(client, auth, "CAP-MD-011", {"action": "create_lot", "product_id": lot.product_id,
                                     "code": short, "expiry_date": str(today() + timedelta(days=13))})
    assert call(client, auth, "CAP-IN-008", data | {"lot_code": short}).status_code == 409
    assert posted(db, scene) == 0
    ok(client, auth, "CAP-IN-008", data)
    assert posted(db, scene) == 10


def test_promised_dispatch_and_reservation_recheck_minimum(db, scene):
    from factoryflow.domain.outbound import OutboundOrder
    client, auth, lot, ident = stocked(db, scene)
    lot.expiry_date = today() + timedelta(days=14)
    db.commit()
    payload = {"warehouse_id": scene["wh"].id, "owner_id": scene["ox"].id,
               "lines": [{"product_id": lot.product_id, "min_remaining_days": 14, "qty": "5"}]}
    def allocate(**changes):
        key = ok(client, auth, "CAP-OUT-001", dict(payload, order_no=uniq("OUT"), **changes))["order_id"]
        ok(client, auth, "CAP-OUT-002", {"order_id": key, "command_ref": uniq("alloc")})
        return db.get(OutboundOrder, key).lines[0]
    tomorrow = str(today() + timedelta(days=1)) + "T00:00:00+08:00"
    assert allocate(promised_at=tomorrow).short_qty == 5
    line = allocate()
    assert line.allocated_qty == 5 and line.short_qty == 0
    lot.expiry_date = today() + timedelta(days=13)
    db.commit()
    assert call(client, auth, "CAP-OUT-003",
                {"order_id": line.order_id, "command_ref": uniq("pin")}).status_code == 409
    assert snapshot(db, scene["bin"], ident)[:2] == (10, 0)


def test_review_binds_line_minimum_and_legacy_omits_zero(db, scene):
    from factoryflow.domain.inbound import InboundOrder
    from test_p0007_document_review import approver, configure, decision, inbound, rule, submit_payload
    client, auth = http(db), operator(db, scene)
    reviewer, role = approver(db, scene)
    configure(client, auth, rule(scene, [role]))
    plan = inbound(scene)
    plan["lines"][0]["min_remaining_days"] = 14
    assert call(client, auth, "CAP-IN-006", plan).status_code == 422
    scene["product"].batch_tracked = True
    db.commit()
    plan["lines"].append({"product_id": scene["product"].id, "expected_qty": "1"})
    key = ok(client, auth, "CAP-IN-006", plan)["inbound_order_id"]
    review = ok(client, auth, "CAP-DOC-002", submit_payload(client, auth, key))
    rows = ok(client, reviewer, "CAP-DOC-001", {"view": "pending"})["rows"]
    assert rows[0]["lines"][0]["min_remaining_days"] == 14
    assert "min_remaining_days" not in rows[0]["lines"][1]
    ok(client, reviewer, "CAP-DOC-004", decision(review))
    db.get(InboundOrder, key).lines[0].min_remaining_days = 7
    db.commit()
    assert call(client, auth, "CAP-WEB-013", {"inbound_order_id": key}).status_code == 409


def test_fifo_uses_current_non_empty_period_and_fefo_takes_priority(db, scene):
    from decimal import Decimal
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
    from factoryflow.services import reservation_service
    client, auth, lot, ident = stocked(db, scene)
    lot.expiry_date = today() + timedelta(days=20)
    db.commit()
    first, second = scene["bin"].id, scene["bin2"].id
    def receive(location, code):
        line = PostingLine(location_id=location, product_id=lot.product_id, batch=code, uom="EA",
                           qty_change=Decimal(5), movement_type="receipt", owner_id=scene["ox"].id)
        post(db, lines=[line], command_ref=uniq("receipt"), payload_hash=compute_payload_hash([line]))
        db.commit()

    def candidates():
        return inventory_service.candidates(db, product_id=lot.product_id, qty=1,
                                            warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)

    receive(second, lot.code)
    assert candidates()[0].location_id == first
    before = ok(client, auth, "CAP-WEB-003", {"location_id": first})["rows"][0]["entered_at"]
    assert before
    reservation_service.create_reservation(
        db, warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, product_id=lot.product_id,
        source_type="outbound", source_id=uniq("o"), source_line="1", command_ref=uniq("pin"),
        qty=Decimal(1), uom="EA", pins=[(first, ident.id, Decimal(1))])
    db.commit()
    assert candidates()[0].location_id == first
    # 同一身份守恒移库，清空后重新入位开始新周期。
    old = ok(client, auth, "CAP-WEB-003", {"location_id": second})["rows"][0]["entered_at"]
    lines = [PostingLine(location_id=location, product_id=lot.product_id, identity_id=ident.id, uom="EA",
                         qty_change=Decimal(amount), movement_type="move", owner_id=scene["ox"].id)
             for location, amount in ((second, -5), (first, 5))]
    post(db, lines=lines, command_ref=uniq("move"), payload_hash=compute_payload_hash(lines), conserving=True)
    db.commit()
    receive(second, lot.code)
    facts = ok(client, auth, "CAP-WEB-003", {"product_id": lot.product_id})["rows"]
    entries = {r["location_id"]: r["entered_at"] for r in facts}
    assert entries[first] == before and entries[second] > old
    code = uniq("early")
    ok(client, auth, "CAP-MD-011", {"action": "create_lot", "product_id": lot.product_id, "code": code,
                                     "expiry_date": str(today() + timedelta(days=7))})
    receive(second, code)
    assert candidates()[0].location_id == second and candidates()[0].identity_id != ident.id
