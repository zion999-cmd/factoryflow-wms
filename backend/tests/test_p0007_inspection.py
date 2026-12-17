"""收货及仓储抽检采用实际在手、质量转换和上架需求。"""
from decimal import Decimal as D

from sqlalchemy import select

from factoryflow.domain.masterdata import QualityTransition
from factoryflow.domain.models import InventoryIdentity, StockLedger
from factoryflow.services import quality_service
from test_p00051_capability_http_matrix import call, operator, scene, uniq
from test_p0007_putaway import after_wait, queue, stock
from test_p0007_receipt import ok, start

CAP = "CAP-RET-005"


def pending(db, scene):
    client, auth, _, receipt = start(db, scene)
    ok(client, auth, "CAP-IN-008", {"receipt_id": receipt, "line_no": 1, "qty": "10",
                                    "quality_status": "QUARANTINE", "command_ref": uniq("rcv")})
    row, = queue(db, receipt)
    check = {"method": "percent", "value": "25", "sampled": "2", "defective": "0", "report": uniq("qc")}
    return client, auth, receipt, {"identity_id": row.identity_id, "location_id": row.location_id,
                                   "approve": True, "qty": "6", "command_ref": uniq("test"),
                                   "inspection": check, "reason": "外观检验合格"}


def test_narrowed_site_rule_applies_to_receiving_too(db, scene):
    client, auth, receipt, change = pending(db, scene)
    quality_service.set_rules(db, warehouse_id=scene["wh"].id, transitions={"QUARANTINE": ["BLOCKED"]})
    db.commit()
    change.pop("inspection")
    assert call(client, auth, CAP, change).status_code == 409
    row, = queue(db, receipt)
    assert row.qty == 10


def test_record_release_block_and_scoped_history(db, scene):
    client, auth, receipt, change = pending(db, scene)
    other = operator(db, scene, owner=scene["oy"].id)
    assert call(client, other, CAP, change).status_code == 404
    selected = {"identity_id": change["identity_id"], "location_id": change["location_id"]}
    assert ok(client, auth, "CAP-WEB-003", selected)["total"] == 1
    assert ok(client, other, "CAP-WEB-003", selected)["total"] == 0

    def execute(payload):
        return client.post("/v1/capabilities/" + CAP, headers=auth,
                           json={"payload": payload, "command_ref": change["command_ref"]})

    first = execute(change)
    assert first.status_code == 200, first.text
    assert execute(change).json()["result"] == first.json()["result"]
    assert execute(change | {"inspection": change["inspection"] | {"report": "另一报告"}}).status_code == 409
    reject = {"method": "fixed", "value": "2", "sampled": "3", "defective": "1", "report": uniq("bad")}
    ok(client, auth, CAP, change | {"qty": "4", "approve": False, "reason": "包装破损",
                                    "inspection": reject, "command_ref": uniq("hold")})
    rows = queue(db, receipt)
    assert sorted((db.get(InventoryIdentity, r.identity_id).quality_status, r.qty)
                  for r in rows) == [("AVAILABLE", 6), ("BLOCKED", 4)]
    assert stock(db, scene, "dock") == 10
    assert ok(client, auth, "CAP-WEB-003", selected)["total"] == 0
    facts = db.scalars(select(StockLedger.qty_change).where(
        StockLedger.location_id == change["location_id"], StockLedger.movement_type == "quality_release")).all()
    assert sorted(facts) == [-6, -4, 4, 6]
    where = {"kind": "quality", "warehouse_id": scene["wh"].id, "product_id": scene["product"].id, "limit": 1}
    assert ok(client, other, "CAP-WEB-009", where)["total"] == 0
    history = ok(client, auth, "CAP-WEB-009", where)
    assert history["total"] == 2 and history["rows"][0]["inspection"]["report"] == reject["report"]
    older, = ok(client, auth, "CAP-WEB-009", where | {"offset": 1})["rows"]
    assert older["actor"] != "system" and D(older["inspection"]["planned"]) == 2
    assert older["inspection"]["method"] == "percent" and D(older["inspection"]["sampled"]) == 2


def test_zero_defect_and_quantity_limits(db, scene):
    client, auth, receipt, change = pending(db, scene)
    assert call(client, auth, CAP, {k: v for k, v in change.items() if k != "approve"}).status_code == 422
    for bad in [{"defective": "1"}, {"defective": "3"}, {"defective": "-1"}, {"sampled": "1"},
                {"sampled": "1.9"}, {"sampled": "7"}, {"sampled": "NaN"}, {"value": "0"},
                {"value": "100.01"}, {"value": "2.00001"}, {"report": "  "}, {"method": "full"},
                {"method": "fixed", "value": "1.2"}]:
        payload = change | {"inspection": change["inspection"] | bad, "command_ref": uniq("bad")}
        assert call(client, auth, CAP, payload).status_code == 422, bad
    row, = queue(db, receipt)
    assert row.qty == 10
    assert db.scalar(select(QualityTransition.id).where(
        QualityTransition.from_identity_id == row.identity_id)) is None
    full = {"method": "full", "report": uniq("full"), "sampled": "6", "defective": "0"}
    ok(client, auth, CAP, change | {"inspection": full})
    assert len(queue(db, receipt)) == 2


def test_competing_inspections_recheck_in_lock(engine, db, scene):
    from factoryflow.services.return_service import release_quarantine

    client, auth, receipt, change = pending(db, scene)
    release_quarantine(db, identity_id=change["identity_id"], location_id=change["location_id"],
                       qty="6", command_ref=uniq("checked"), approve=False)
    db.flush()
    after_wait(engine, db, lambda: call(client, auth, CAP, change))
    assert sorted((db.get(InventoryIdentity, r.identity_id).quality_status, r.qty)
                  for r in queue(db, receipt)) == [("BLOCKED", 6), ("QUARANTINE", 4)]


def test_actor_scope_revoked_while_waiting_and_replay(db, scene, engine):
    from factoryflow.approvals import ApiCommand
    from factoryflow.identity import set_scopes
    from factoryflow.services.locks import ADMIN_LOCK_NS, acquire_admin_lock
    from test_p0007_review_concurrency import _pid_of, _start, _wait_for_lock_wait

    client, auth, receipt, change = pending(db, scene)
    first = {"command_ref": change["command_ref"], "payload": change}
    url = "/v1/capabilities/" + CAP
    assert client.post(url, headers=auth, json=first).status_code == 200
    actor = db.scalar(select(ApiCommand.principal_id).where(ApiCommand.command_ref == first["command_ref"]))
    acquire_admin_lock(db)
    pid = _pid_of(db)
    worker, outcome = _start(lambda: call(client, auth, CAP, change | {"qty": "4", "command_ref": uniq("other")}))
    try:
        _wait_for_lock_wait(engine, namespace=ADMIN_LOCK_NS, key=0, holder_pid=pid)
        set_scopes(db, code=actor, owner_ids={scene["oy"].id})
        db.commit()
    finally:
        db.rollback()
    worker.join(timeout=20)
    assert outcome.get("result") == "ok" and outcome["value"].status_code == 404, outcome
    assert client.post(url, headers=auth, json=first).status_code == 404
    assert sorted((db.get(InventoryIdentity, r.identity_id).quality_status, r.qty)
                  for r in queue(db, receipt)) == [("AVAILABLE", 6), ("QUARANTINE", 4)]


def test_rollback_then_retry_keeps_one_audited_decision(db, scene):
    from factoryflow.audit import AuditEvent
    from factoryflow.services.return_service import release_quarantine

    client, auth, receipt, change = pending(db, scene)
    actor = db.scalar(select(StockLedger.actor).where(StockLedger.identity_id == change["identity_id"]))
    release_quarantine(db, actor=actor, **change)
    db.flush()
    assert len(queue(db, receipt)) == 2
    db.rollback()
    row, = queue(db, receipt)
    assert row.qty == 10 and row.identity_id == change["identity_id"]
    assert db.scalar(select(QualityTransition.id).where(QualityTransition.command_ref == change["command_ref"])) is None
    ok(client, auth, CAP, change)
    log, = db.scalars(select(AuditEvent).where(AuditEvent.actor_id == actor,
        AuditEvent.action == "return.quality_released", AuditEvent.entity_id == str(change["identity_id"]))).all()
    assert log.actor_type == "user" and log.sanitized_metadata["inspection"]["report"] == change["inspection"]["report"]
    assert len(queue(db, receipt)) == 2


def test_fractional_sampling_rounds_up():
    from factoryflow.services.inspection import evidence

    data = {"method": "percent", "value": "5", "sampled": "0.0001", "defective": "0", "report": "QA"}
    result = evidence(data, amount=D("0.0011"), whole=False, approve=True, reason="检查")
    assert D(result["planned"]) == D("0.0001")
