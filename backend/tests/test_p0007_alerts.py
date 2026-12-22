"""真实账号、真实收货过账、同规则并发检查。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select

from factoryflow.audit.models import AuditEvent
from factoryflow.domain.alerts import Alert, Event, Rule
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.errors import ConflictError
from factoryflow.identity import create_role, grant_role, revoke_role, set_scopes
from factoryflow.services import alert_service as service, risk_facts
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p00051_http_outbound import _stocked
from test_p0007_counting_closure import world, _staff, _open, _record, MANAGER_PERMS, COUNTER_PERMS

READ, CONFIG, SCAN, HANDLE = [f"CAP-ALR-{n:03d}" for n in range(1, 5)]
RIGHTS = {"alert.read", "alert.handle", "alert.scan", "alert.configure", "stock.read"}


def ok(c, auth, cap, data):
    result = call(c, auth, cap, data)
    assert result.status_code == 200, result.text
    return result.json()["result"]


@pytest.fixture
def case(db, scene):
    c = http(db)
    manager, name = _staff(db, scene, "lead", RIGHTS)
    handler, code = _staff(db, scene, "handler", {"alert.read", "alert.handle", "stock.read"})
    key = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, kind="short",
               product_id=scene["product"].id)
    people = ok(c, manager, READ, {k: v for k, v in key.items() if k != "product_id"} |
                dict(action="people", search=code))
    target, = people["rows"]
    assert target["code"] == code
    setup = dict(key, action="preview", threshold="7", version=0, severity="high",
                 enabled=True, recipient=target["id"])
    preview = ok(c, manager, READ, setup)
    assert preview["matches"] == 1 and preview["active"] == 0
    publish = dict(setup, action="publish", digest=preview["digest"], note="线边最低可用")
    assert call(c, manager, CONFIG, dict(publish, threshold="6")).status_code == 409
    assert ok(c, manager, CONFIG, publish)["version"] == 1
    assert call(c, manager, CONFIG, publish).status_code == 409
    return c, manager, name, handler, code, key, setup


def test_recheck_releases_only_after_actual_receipt(db, scene, case):
    c, manager, name, handler, code, key, setup = case
    scan = dict(key, action="scan", version=1)
    assert ok(c, manager, SCAN, scan)["created"] == 1
    assert ok(c, manager, SCAN, scan)["created"] == 0
    assert call(c, manager, READ, dict(setup, version=1, enabled=False)).status_code == 409
    inbox = dict(key, action="inbox", mine=True)
    assert ok(c, manager, READ, inbox)["total"] == 0
    row, = ok(c, handler, READ, inbox)["rows"]
    queue = ok(c, handler, READ, dict(action="queue", kind="short", warehouse_id=key["warehouse_id"],
                                     owner_id=key["owner_id"], mine=True))
    assert queue["rows"][0]["product_id"] == key["product_id"] and queue["rows"][0]["severity"] == "high"
    assert row["assignee"] == code and row["state"] == "open" and row["version"] == 1
    assert not db.scalar(select(func.count(StockLedger.id)).where(StockLedger.warehouse_id == key["warehouse_id"]))
    handle = dict(key, alert_id=row["id"], action="handle", version=1, note="通知收货岗")
    assert call(c, manager, HANDLE, handle).status_code == 403
    assert ok(c, handler, HANDLE, handle)["state"] == "handled"
    assert call(c, handler, HANDLE, handle).status_code == 409
    verify = dict(handle, version=2, action="verify", note="复查库存")
    assert call(c, manager, HANDLE, verify).status_code == 409
    _stocked(db, c, operator(db, scene), scene, 10)
    assert ok(c, manager, SCAN, scan)["matches"] == 0
    assert ok(c, handler, READ, inbox)["total"] == 1
    assert ok(c, manager, HANDLE, verify) == dict(state="resolved", version=3)
    assert call(c, manager, HANDLE, verify).status_code == 409
    assert ok(c, handler, READ, inbox)["total"] == 0
    history = ok(c, manager, READ, dict(key, action="history", alert_id=row["id"]))["rows"]
    assert [e["action"] for e in history] == ["detect", "handle", "verify"]
    assert history[1]["note"] == "通知收货岗" and history[-1]["evidence"]["matched"] is False
    assert db.scalar(select(func.sum(StockBalance.on_hand)).where(StockBalance.warehouse_id == key["warehouse_id"])) == 10
    assert db.scalar(select(func.count(AuditEvent.id)).where(AuditEvent.actor_id == name,
                     AuditEvent.action == service.AUDIT)) == 6


def test_concurrent_scan_and_transaction_rollback(db, scene, case, monkeypatch):
    c, manager, name, handler, code, key, setup = case
    scan = dict(key, action="scan", version=1)
    rule = db.scalar(select(Rule).where(Rule.warehouse_id == key["warehouse_id"]))
    db.commit()
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise ConflictError("测试审计失败")
        m.setattr(service, "record_audit", fail)
        assert call(c, manager, SCAN, scan).status_code == 409
    assert not db.scalar(select(Alert.id).where(Alert.rule_id == rule.id))
    assert not db.scalar(select(Event.id).where(Event.rule_id == rule.id, Event.action == "detect"))
    fence = Barrier(2, timeout=20)
    lock = service.acquire_admin_lock
    def both(session):
        fence.wait()
        lock(session)
    peers = [http(db), http(db)]
    with monkeypatch.context() as m, ThreadPoolExecutor(max_workers=2) as pool:
        m.setattr(service, "acquire_admin_lock", both)
        assert sorted(pool.map(lambda p: ok(p, manager, SCAN, scan)["created"], peers)) == [0, 1]
    assert db.scalar(select(func.count(Alert.id)).where(Alert.rule_id == rule.id)) == 1
    assert db.scalar(select(func.count(Event.id)).where(Event.rule_id == rule.id, Event.action == "detect")) == 1


def test_reassign_and_revoke_source_permission(db, scene, case):
    c, manager, name, handler, code, key, setup = case
    body = dict(payload=dict(key, action="scan", version=1), command_ref=uniq("scan"))
    def send():
        return c.post("/v1/capabilities/" + SCAN, headers=manager, json=body)
    assert send().json()["result"]["created"] == 1 and send().json()["replayed"]
    row, = ok(c, manager, READ, dict(key, action="inbox"))["rows"]
    assert call(c, manager, READ, dict(key, action="inbox", owner_id=scene["oy"].id)).status_code == 404
    set_scopes(db, code=code, warehouse_ids=set(), owner_ids=set())
    db.commit()
    assert call(c, manager, SCAN, body["payload"]).status_code == 409
    assert call(c, handler, READ, dict(key, action="inbox")).status_code == 404
    people = {k: v for k, v in key.items() if k != "product_id"}
    target, = ok(c, manager, READ, dict(people, action="people"))["rows"]
    assert target["code"] == name
    assert ok(c, manager, CONFIG, dict(key, action="assign", alert_id=row["id"], version=1,
                                      recipient=target["id"], note="转岗接管"))["version"] == 2
    role = uniq("restricted")
    create_role(db, code=role, permissions=RIGHTS - {"stock.read"})
    grant_role(db, code=name, role_code=role)
    revoke_role(db, code=name, role_code=name + "-role")
    db.commit()
    assert send().status_code == 403
    assert call(c, manager, READ, dict(key, action="inbox")).status_code == 403


def test_live_catalog_is_read_only(db, scene):
    c = http(db)
    auth = operator(db, scene, permissions={"alert.read", *(p for rights, _, _ in risk_facts.CATALOG.values() for p in rights)})
    key = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, action="live")
    for kind, (_, threshold, _) in risk_facts.CATALOG.items():
        extra = dict(product_id=scene["product"].id) if kind in risk_facts.PRODUCT else {}
        result = ok(c, auth, READ, dict(key, kind=kind, threshold=str(threshold), **extra))
        assert result["total"] == int(kind == "short"), kind
    assert not db.scalar(select(Rule.id).where(Rule.warehouse_id == key["warehouse_id"]))


def test_coverage_tracks_release_reserve_and_held_stock(db, scene):
    from test_p00051_http_outbound import _stage
    from test_p0007_remaining import demand, allocate, reserve, task
    from test_p0007_production import WRITE, create
    c, ops = http(db), operator(db, scene)
    user = operator(db, scene, permissions=RIGHTS | {"production.read", "inbound.read", "outbound.read", "task.read"})
    _stocked(db, c, ops, scene, 10)
    key = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, action="live", threshold="0")
    def risks(kind):
        return ok(c, user, READ, dict(key, kind=kind))["rows"]
    stage = _stage(db, scene)
    order = demand(c, ops, scene, stage, [4])
    assert len(risks("unallocated")) == 1 and not risks("held")
    supply = ok(c, ops, WRITE, create(scene))
    ok(c, ops, WRITE, dict(action="release", order_id=supply["id"], version=1))
    assert "缺口 4" in risks("production")[0]["basis"]
    allocate(c, ops, order)
    reserve(c, ops, order)
    task(c, ops, order, stage)
    assert "持续占用 4" in risks("held")[0]["basis"]
    assert not risks("unallocated")
    assert "缺口 4" in risks("production")[0]["basis"]
    assert len(risks("tasks")) == 1 and len(risks("idle")) == 1
    assert db.scalar(select(func.sum(StockBalance.reserved)).where(StockBalance.warehouse_id == key["warehouse_id"])) == 4


def test_effective_count_only_and_cross_topic_authority(db, world):
    c = http(db)
    manager, _ = _staff(db, world, "mgr", MANAGER_PERMS)
    counter, _ = _staff(db, world, "cnt", COUNTER_PERMS)
    reviewer, _ = _staff(db, world, "diff", {"alert.read", "count.read"})
    loc = world["locs"]["bin_a"].id
    plan = _open(c, manager, world, scope_kind="locations", locations=[loc])["plan_id"]
    _record(c, counter, plan, loc, world["ids"]["l1"], 12)
    area = dict(warehouse_id=world["wh"].id, owner_id=world["ox"].id, kind="accuracy")
    query = dict(area, action="live", threshold="0")
    result, = ok(c, reviewer, READ, query)["rows"]
    assert result["basis"] == "盘盈待核清"
    assert call(c, reviewer, READ, dict(area, action="queue", topics=["held"])).status_code == 403
    _record(c, counter, plan, loc, world["ids"]["l1"], 10, recount=True)
    assert ok(c, reviewer, READ, query)["total"] == 0


def test_loss_and_safety_consider_real_hold_not_a_writeoff(db, scene):
    from test_p0007_incidents import setup, stock
    c, auth, report = setup(db, scene)
    ok(c, auth, "CAP-INC-002", report)
    reader = operator(db, scene, permissions=RIGHTS | {"incident.read"})
    area = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id)
    row, = ok(c, reader, READ, dict(area, action="live", kind="loss", threshold="0"))["rows"]
    assert row["reference"] == report["reference"] and "尚未完成处置 4" in row["basis"]
    item = dict(area, product_id=scene["product"].id, action="live")
    assert "可分配 6" in ok(c, reader, READ, dict(item, kind="short", threshold="7"))["rows"][0]["basis"]
    assert "在手 10" in ok(c, reader, READ, dict(item, kind="surplus", threshold="9"))["rows"][0]["basis"]
    assert stock(db, report) == (10, 4, 0, [])


def test_expiry_rule_and_threshold_recheck(db, scene):
    from test_p0007_shelf_life import stocked
    c, _, lot, _ = stocked(db, scene)
    reader = operator(db, scene, permissions=RIGHTS)
    area = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, kind="expiry", action="live")
    entry, = ok(c, reader, READ, dict(area, threshold="0"))["rows"]
    assert lot.code in entry["reference"] and "剩余 0 天" in entry["basis"]
    for value in ("0.2", "87601"):
        assert call(c, reader, READ, dict(area, threshold=value)).status_code == 422
