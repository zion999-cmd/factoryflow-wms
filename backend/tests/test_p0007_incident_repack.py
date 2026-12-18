"""库存异常分批换装。按原案版次核对真实容器、数量与过账。"""
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.incident import IncidentRepack
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.services import equipment_service, hu_service
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p0007_document_review import ok
from test_p0007_incidents import setup, step, detail, stock, WRITE, DECIDE
from test_p00052_container_flows import _weigh

PACK = "CAP-INC-004"


def decide(client, auth, lead, body):
    row = ok(client, auth, WRITE, body)
    issue = ok(client, auth, WRITE, step(row, "investigate"))
    return ok(client, lead, DECIDE, step(issue, "repack"))


def execute(row, target, scene):
    data = step(row, "package")
    del data["action"]
    return {**data, "target_id": target.id, "target": target.code, "location": scene["bin"].code}


def box(db, scene, owner="ox", kind="pallet"):
    hu = hu_service.create_hu(db, code=uniq("BOX"), owner_id=scene[owner].id, hu_type=kind,
                              warehouse_id=scene["wh"].id)
    db.commit()
    return hu


def test_loose_then_actual_repack_approval_and_replay(db, scene):
    client, auth, body = setup(db, scene)
    lead = operator(db, scene)
    row = decide(client, auth, lead, body)
    case = row["id"]
    first, second, foreign = box(db, scene), box(db, scene), box(db, scene, "oy")
    data = execute(row, first, scene)
    assert call(client, auth, PACK, execute(row, foreign, scene)).status_code == 404
    assert call(client, auth, PACK, dict(data, location="错误位置")).status_code == 409
    assert call(client, auth, PACK, dict(data, target=second.code)).status_code == 409
    assert call(client, lead, PACK, data).status_code == 403
    assert stock(db, body) == (10, 4, 0, [])
    envelope = {"command_ref": uniq("repack"), "payload": data}
    for replay in (False, True):
        response = client.post("/v1/capabilities/" + PACK, headers=auth, json=envelope)
        assert response.status_code == 200, response.text
        assert bool(response.json().get("replayed")) is replay
    assert call(client, auth, PACK, data).status_code == 409
    current = detail(client, auth, row)
    assert current["state"] == "repacked" and current["replacement"] == first.code
    assert stock(db, body) == (6, 0, 0, [])
    source = db.get(IncidentRepack, case)
    assert stock(db, dict(body, identity_id=source.identity_id)) == (4, 0, 0, [])
    assert ok(client, auth, WRITE, step(current, "close"))["state"] == "closed"
    again = decide(client, auth, lead, dict(body, identity_id=source.identity_id, reference=uniq("case"), qty="2"))
    command = execute(again, second, scene)
    assert call(client, auth, PACK, command).status_code == 409
    assert ok(client, auth, PACK, dict(command, source=first.code))["state"] == "repacked"
    db.expire_all()
    assert first.location_id == second.location_id == body["location_id"]
    assert hu_service.content_total(db, first) == hu_service.content_total(db, second) == D("2")
    link = db.get(IncidentRepack, again["id"])
    movements = db.scalars(select(StockLedger.qty_change).where(StockLedger.command_id == link.command_id))
    assert sorted(movements) == [-2, 2]
    assert sum(db.scalars(select(StockBalance.on_hand).where(StockBalance.product_id == scene["product"].id))) == 10


def test_container_limit_rolls_back_hold_command_and_current_version(db, scene):
    client, auth, body = setup(db, scene)
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    small = uniq("SM")
    equipment_service.create_hu_type(db, code=small, mixing_policy="MIXED_PRODUCT", capacity_l=D("1"))
    db.commit()
    target = box(db, scene, kind=small)
    row = decide(client, auth, operator(db, scene), body)
    ledger = select(StockLedger.id).where(StockLedger.product_id == scene["product"].id)
    before = list(db.scalars(ledger.order_by(StockLedger.id)))
    failed = call(client, auth, PACK, execute(row, target, scene))
    assert failed.status_code == 422, failed.text
    assert failed.json()["error"]["code"] == "EQUIPMENT_RULE_VIOLATION"
    assert stock(db, body) == (10, 4, 0, [])
    assert list(db.scalars(ledger.order_by(StockLedger.id))) == before
    assert detail(client, auth, row)["version"] == row["version"]
    assert db.get(IncidentRepack, row["id"]) is None
    assert target.location_id is None and not hu_service.contents(db, target)
    assert ok(client, auth, PACK, execute(row, box(db, scene), scene))["state"] == "repacked"


# --------------------------------------------------------------------- acceptance additions

def identity_facts(db, identity_id):
    from factoryflow.domain.models import InventoryIdentity

    db.expire_all()
    row = db.get(InventoryIdentity, identity_id)
    return (row.owner_id, row.product_id, row.uom, row.lot_id, row.serial_id,
            row.quality_status, row.hu_id)


def test_repack_keeps_the_lot_and_the_quality_of_the_pieces(db, scene):
    """A repacked piece is the same piece: lot, quality and total are not re-created."""
    from test_p0007_shelf_life import stocked as lot_stocked

    client, auth, lot, identity = lot_stocked(db, scene)
    lead = operator(db, scene)
    before = identity_facts(db, identity.id)
    body = {"action": "report", "reference": uniq("loss"), "stage": "storage",
            "category": "packaging", "location_id": scene["bin"].id, "identity_id": identity.id,
            "owner_id": scene["ox"].id, "warehouse_id": scene["wh"].id, "qty": "4",
            "note": "外包装破损", "evidence": "现场照片"}
    row = decide(client, auth, lead, body)
    target = box(db, scene)
    assert ok(client, auth, PACK, execute(row, target, scene))["state"] == "repacked"

    db.expire_all()
    link = db.get(IncidentRepack, row["id"])
    after = identity_facts(db, link.identity_id)
    assert after[:6] == before[:6], "owner, product, uom, lot, serial and quality are unchanged"
    assert after[6] == target.id, "only the container changed"
    assert after[3] == lot.id
    assert identity_facts(db, identity.id)[:6] == before[:6], "the source identity keeps its facts"
    assert db.scalar(select(func.sum(StockBalance.on_hand)).where(
        StockBalance.product_id == scene["product"].id)) == D("10"), "nothing created or destroyed"
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == scene["bin"].id)) == D("6")
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == link.identity_id)) == D("4")


def test_repack_keeps_a_serialised_piece_and_its_quality(db, scene):
    """One serialised piece: the same serial, the same quality gate, a new container."""
    from test_p00055_serial_trace import (_putaway, receive_serials, serial_identities,
                                          serial_product)

    product_id, client, headers = serial_product(db, scene)
    serial = f"SN-{uniq('rp')}"
    result, _, _, _ = receive_serials(db, scene, product_id, [serial], client=client,
                                      headers=headers)
    assert result.status_code == 200, result.text
    _putaway(db, client, headers, scene)
    identity = serial_identities(db, product_id, serial)[0]
    before = identity_facts(db, identity.id)
    client, auth = http(db), operator(db, scene)
    lead = operator(db, scene)
    body = {"action": "report", "reference": uniq("loss"), "stage": "storage",
            "category": "packaging", "location_id": scene["bin"].id, "identity_id": identity.id,
            "owner_id": scene["ox"].id, "warehouse_id": scene["wh"].id, "qty": "1",
            "note": "包装破损", "evidence": "现场照片"}
    row = decide(client, auth, lead, body)
    target = box(db, scene)
    command = dict(execute(row, target, scene), serial=serial)
    assert ok(client, auth, PACK, command)["state"] == "repacked"

    db.expire_all()
    link = db.get(IncidentRepack, row["id"])
    after = identity_facts(db, link.identity_id)
    assert before[4] is not None and after[4] == before[4], "the piece keeps its serial"
    assert after[5] == before[5], "quality status unchanged"
    assert after[3] == before[3], "lot unchanged"
    assert after[6] == target.id


def test_repack_refused_while_counting_or_another_protection_holds(db, scene):
    """An active count or another hold is a fact, not a formality: the operation stops."""
    from factoryflow.domain.counting import CountScope
    from factoryflow.domain.reservation import StockHold

    client, auth, body = setup(db, scene)
    row = decide(client, auth, operator(db, scene), body)
    target = box(db, scene)

    # 1) an active count over the location
    count = ok(client, auth, "CAP-CNT-001", {"plan_no": uniq("cnt"),
                                             "warehouse_id": body["warehouse_id"],
                                             "locations": [body["location_id"]]})
    refused = call(client, auth, PACK, execute(row, target, scene))
    assert refused.status_code == 409, refused.text
    assert stock(db, body) == (10, 4, 0, [])
    assert db.get(IncidentRepack, row["id"]) is None and target.location_id is None
    assert db.scalar(select(CountScope.state).where(
        CountScope.plan_id == count["plan_id"])) == "active"
    ok(client, auth, "CAP-CNT-011", {"plan_id": count["plan_id"], "close": False,
                                     "reason": "取消失败的盘点"})

    # 2) another protection on the same identity: free stock would still cover this case, but
    #    the container transition must not strand the other hold's slice
    ok(client, auth, WRITE, dict(body, action="report", reference=uniq("second"), qty="2"))
    assert db.scalar(select(func.count()).select_from(StockHold).where(
        StockHold.state == "open", StockHold.reason_code == "stock_incident")) >= 2
    refused = call(client, auth, PACK, execute(row, target, scene))
    assert refused.status_code == 409, refused.text
    assert stock(db, body) == (10, 6, 0, []), "both protections stay as they were"
    assert db.get(IncidentRepack, row["id"]) is None and target.location_id is None
    assert detail(client, auth, row)["state"] == "repack"


def test_repack_refuses_a_nested_target_and_a_responsible_without_container_permission(db, scene):
    """Nesting is undone by its own operation; a container write needs hu.write."""
    client, auth, body = setup(db, scene)
    row = decide(client, auth, operator(db, scene), body)
    parent, child = box(db, scene), box(db, scene)
    child.location_id = parent.location_id = body["location_id"]
    child.parent_hu_id = parent.id
    db.commit()
    refused = call(client, auth, PACK, execute(row, parent, scene))
    assert refused.status_code == 409, refused.text
    assert db.get(IncidentRepack, row["id"]) is None

    # a responsible person without the container permission cannot execute the packing
    handler = operator(db, scene, permissions=(
        "stock.read", "incident.read", "incident.write", "count.write"))
    lead = operator(db, scene)
    base = {"action": "report", "reference": uniq("loss"), "stage": "storage",
            "category": "packaging", "location_id": body["location_id"],
            "identity_id": body["identity_id"], "owner_id": body["owner_id"],
            "warehouse_id": body["warehouse_id"], "qty": "4", "note": "包装破损",
            "evidence": "现场照片"}
    own = ok(client, handler, WRITE, base)
    issued = ok(client, handler, WRITE, step(own, "investigate"))
    judged = ok(client, lead, DECIDE, step(issued, "repack"))
    # the gateway hides a capability the caller may not hold; nothing is written either way
    denied = call(client, handler, PACK, execute(judged, child, scene))
    assert denied.status_code in (403, 404), denied.text
    assert db.get(IncidentRepack, judged["id"]) is None


def test_a_responsible_person_with_container_permission_carries_the_repack_out(db, scene):
    """The same route succeeds once the responsible person holds hu.write."""
    client, _auth, body = setup(db, scene)
    handler = operator(db, scene, permissions=(
        "stock.read", "incident.read", "incident.write", "count.write", "hu.write"))
    lead = operator(db, scene)
    own = ok(client, handler, WRITE, body)
    issued = ok(client, handler, WRITE, step(own, "investigate"))
    judged = ok(client, lead, DECIDE, step(issued, "repack"))
    target = box(db, scene)
    assert ok(client, handler, PACK, execute(judged, target, scene))["state"] == "repacked"
    db.expire_all()
    link = db.get(IncidentRepack, judged["id"])
    assert link.container == target.code
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == link.identity_id)) == D("4")
    assert stock(db, body) == (6, 0, 0, [])


def test_two_operators_repacking_at_once_produce_one_repack(db, scene, engine):
    """Concurrency: the warehouse lock and the case version admit exactly one operation."""
    import threading

    from sqlalchemy.orm import Session as _Session

    from factoryflow.security.authorization import DataScope
    from factoryflow.services import incident_service

    client, auth, body = setup(db, scene)
    row = decide(client, auth, operator(db, scene), body)
    payload = {**execute(row, box(db, scene), scene), "action": "package"}
    scope = DataScope(frozenset({body["warehouse_id"]}), frozenset({body["owner_id"]}))
    actor = detail(client, auth, row)["responsible"]
    results: list[str] = []

    def worker():
        session = _Session(engine)
        try:
            incident_service.change(session, scope, actor,
                                    {**payload, "version": row["version"]})
            session.commit()
            results.append("ok")
        except Exception as error:      # noqa: BLE001 - the assertion inspects the refusal
            session.rollback()
            results.append(type(error).__name__)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert results.count("ok") == 1, results
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(IncidentRepack).where(
        IncidentRepack.incident_id == row["id"])) == 1
    assert stock(db, body) == (6, 0, 0, [])
    assert db.scalar(select(func.count()).select_from(StockLedger).where(
        StockLedger.product_id == scene["product"].id,
        StockLedger.movement_type.in_(("hu_load_out", "hu_load_in")))) == 2, \
        "one conserving transition, not two"


def test_repack_result_is_audited_traceable_and_closable(db, scene):
    """The audit row names the container and the posting; the case then closes on the facts."""
    from factoryflow.audit.models import AuditEvent
    from factoryflow.domain.hu import HandlingUnit

    client, auth, body = setup(db, scene)
    row = decide(client, auth, operator(db, scene), body)
    target = box(db, scene)
    command = execute(row, target, scene)
    packed = ok(client, auth, PACK, command)
    db.expire_all()
    link = db.get(IncidentRepack, row["id"])
    audit = db.scalar(select(AuditEvent).where(
        AuditEvent.action == "incident.package", AuditEvent.entity_id == str(row["id"])))
    assert audit is not None
    assert audit.sanitized_metadata["replacement"] == target.code, audit.metadata_
    assert audit.sanitized_metadata["replacement_identity_id"] == link.identity_id
    assert audit.sanitized_metadata["posting_command_id"] == link.command_id
    assert audit.sanitized_metadata["evidence"] == command["evidence"]
    # the posting command, the relation and the container all point at the same move
    command = db.get(__import__("factoryflow.domain.models", fromlist=["PostingCommand"])
                     .PostingCommand, link.command_id)
    assert command.command_ref.endswith(":load")
    assert db.get(HandlingUnit, link.identity_id and target.id).location_id == body["location_id"]
    # closing is allowed only after the packing (repacked), and keeps the trace
    closed = ok(client, auth, WRITE, step(packed, "close"))
    assert closed["state"] == "closed"
    final = detail(client, auth, row)
    assert final["replacement"] == target.code
    assert [item["action"] for item in final["history"]] == [
        "report", "investigate", "repack", "package", "close"]
    assert final["history"][3]["actor"] == final["responsible"]


def test_container_weight_limit_refuses_and_rolls_back(db, scene):
    """A container that cannot bear the load is refused before any stock moves."""
    client, auth, body = setup(db, scene)
    _weigh(db, scene, weight=D("2"), volume=D("1"))
    light = uniq("LT")
    equipment_service.create_hu_type(db, code=light, mixing_policy="MIXED_PRODUCT")
    db.commit()
    from factoryflow.domain.hu import HuType

    hu_type = db.scalar(select(HuType).where(HuType.code == light))
    hu_type.max_weight_kg = D("5")        # 4 x 2 kg = 8 kg does not fit
    db.commit()
    target = box(db, scene, kind=light)
    row = decide(client, auth, operator(db, scene), body)
    refused = call(client, auth, PACK, execute(row, target, scene))
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] == "EQUIPMENT_RULE_VIOLATION"
    assert stock(db, body) == (10, 4, 0, [])
    assert db.get(IncidentRepack, row["id"]) is None
    assert target.location_id is None
    assert detail(client, auth, row)["version"] == row["version"]
