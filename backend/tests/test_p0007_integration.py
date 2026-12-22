"""实际登录、持久收发、业务和回执分离。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select

from factoryflow.domain.integration import Inbox, Outbox, Release, Route
from factoryflow.domain.production import ProductionOrder
from factoryflow.domain.models import StockLedger
from factoryflow.identity import create_role, create_service_principal, grant_role, login, set_scopes, revoke_role
from test_p00051_capability_http_matrix import call, http, operator, scene, uniq
from test_p0007_standard_mapping import document

EXCHANGE, READ, CONFIG, PROCESS = [f"CAP-IGW-{n:03d}" for n in range(1, 5)]


def ok(c, auth, cap, data):
    res = call(c, auth, cap, data)
    assert res.status_code == 200, res.text
    return res.json()["result"]


@pytest.fixture
def link(db, scene):
    c, user = http(db), operator(db, scene)
    code, role = uniq("edge"), uniq("peer")
    _, secret = create_service_principal(db, code=code)
    create_role(db, code=role, permissions={"integration.exchange"})
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={scene["wh"].id}, owner_ids={scene["ox"].id})
    db.commit()
    token = login(db, code=code, password=secret)["access_token"]
    db.commit()
    service = {"Authorization": f"Bearer {token}"}
    key = dict(warehouse_id=scene["wh"].id, owner_id=scene["ox"].id, kind="production")
    msg = document(source=code, warehouse=scene["wh"].code, owner=scene["ox"].code)
    msg["data"]["destination"] = scene["bin"].code
    msg["data"]["lines"][0].update(unit="EA", required_qty="2", material=scene["product"].sku)
    return c, user, service, key, msg, role


def publish(c, user, key, msg, version=0, **options):
    data = dict(key, peer=msg["source"], enabled=True, version=version, sample=msg,
                negative=dict(msg, schema_version="2.1")) | (options or {"mapping": {}})
    test = ok(c, user, READ, dict(data, action="preview"))
    assert test["sample"]["message_id"] == msg["message_id"]
    commit = dict(data, action="publish", note="接入排产", digest=test["digest"])
    assert call(c, user, CONFIG, dict(commit, enabled=not data["enabled"])).status_code == 409
    assert ok(c, user, CONFIG, commit)["version"] == version+1
    assert call(c, user, CONFIG, commit).status_code == 409


def test_identity_dedup_and_versioned_rollback(db, scene, link):
    c, user, service, key, msg, role = link
    peer = dict(key, peer=msg["source"])
    publish(c, user, key, msg)
    data = dict(key, action="accept", message=msg)
    assert call(c, user, EXCHANGE, data).status_code == 403
    for fields in [dict(source="X"), dict(owner=scene["oy"].code), dict(warehouse="X")]:
        assert call(c, service, EXCHANGE, dict(data, message=dict(msg, **fields))).status_code == 404
    assert ok(c, user, READ, dict(peer, action="messages"))["total"] == 0
    assert ok(c, service, EXCHANGE, data)["state"] == "received"
    assert ok(c, service, EXCHANGE, data)["duplicate"]
    for fields in [dict(correlation_id="2"), dict(idempotency_key="2", message_id="2")]:
        assert call(c, service, EXCHANGE, dict(data, message=dict(msg, **fields))).status_code == 409
    assert ok(c, service, EXCHANGE, dict(key, action="poll"))["events"] == []
    ref = uniq("replay")
    request = dict(payload=data, command_ref=ref)
    assert c.post("/v1/capabilities/"+EXCHANGE, headers=service, json=request).status_code == 200
    assert c.get("/v1/commands/"+ref, headers=service).status_code == 200
    publish(c, user, key, msg, 1, mapping={}, enabled=False)
    assert c.post("/v1/capabilities/"+EXCHANGE, headers=service, json=request).status_code == 403
    assert c.get("/v1/commands/"+ref, headers=service).status_code == 403
    assert call(c, service, EXCHANGE, data).status_code == 409
    publish(c, user, key, msg, 2, restore=1)
    assert ok(c, service, EXCHANGE, data)["duplicate"]
    assert ok(c, user, READ, dict(peer, action="messages"))["rows"][0]["mapping_version"] == 1
    assert ok(c, user, READ, dict(peer, action="releases"))["total"] == 3
    no_access = operator(db, scene, permissions={"integration.read"})
    assert call(c, no_access, READ, dict(peer, action="messages")).status_code == 403
    revoke_role(db, code=msg["source"], role_code=role)
    db.commit()
    assert call(c, service, EXCHANGE, data).status_code == 404

def send(link, message):
    c, _, service, key, _, _ = link
    return ok(c, service, EXCHANGE, dict(key, action="accept", message=message))


def handle(link, msg, version=1, action="process", **kw):
    c, user, _, key, _, _ = link
    return ok(c, user, PROCESS, dict(key, action=action, peer=msg["source"], message_id=msg["message_id"],
                                    version=version, note="现场核对") | kw)


def later(msg, revision, **kw):
    return dict(msg, revision=revision, message_id="M"+str(revision), idempotency_key="K"+str(revision)) | kw


def test_out_of_order_change_cancel_and_lost_response(db, link):
    c, user, svc, key, msg, _ = link
    publish(c, user, key, msg)
    line = dict(msg["data"]["lines"][0], required_qty="4")
    revise = later(msg, 2, action="revise", data=dict(msg["data"], lines=[line], reason="补料"))
    send(link, revise)
    assert handle(link, revise)["state"] == "waiting"
    send(link, msg)
    assert handle(link, msg)["state"] == "executed"
    assert handle(link, revise, 2)["state"] == "executed"
    cancel = later(msg, 3, action="cancel", data={"reason": "撤单"})
    send(link, cancel)
    assert handle(link, cancel)["state"] == "executed"
    assert send(link, cancel) == dict(kind="production", message_id="M3", state="executed", duplicate=True)
    order, = db.scalars(select(ProductionOrder).filter_by(warehouse_id=key["warehouse_id"]))
    assert order.state == "cancelled" and order.version == 3 and order.lines[0].qty == 4
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"]))
    poll = dict(key, action="poll")
    events = ok(c, svc, EXCHANGE, poll)["events"]
    assert len(events) == 4 and events == ok(c, svc, EXCHANGE, poll)["events"]
    assert events[0]["data"]["reason"] == "MISSING_REVISION"
    assert events[-1]["data"]["feedback"]["state"] == "cancelled"
    assert events[-1]["data"]["feedback"]["lines"][0]["line_ref"] == "0001"
    for event in events:
        ack = dict(key, action="ack", event=event["message_id"])
        assert ok(c, svc, EXCHANGE, ack)["confirmed"]
        assert ok(c, svc, EXCHANGE, ack)["confirmed"]
    assert ok(c, svc, EXCHANGE, poll)["events"] == []


def test_competing_creation_and_failure_atomicity(db, link, monkeypatch):
    from factoryflow.services import integration_execution
    c, user, svc, key, msg, _ = link
    publish(c, user, key, msg)
    send(link, msg)
    with monkeypatch.context() as m:
        def fail(*args):
            raise RuntimeError("transaction fault")
        m.setattr(integration_execution, "_emit", fail)
        request = dict(key, action="process", peer=msg["source"], message_id=msg["message_id"],
                       version=1, note="核实")
        assert call(c, user, PROCESS, request).status_code == 500
    assert not db.scalar(select(ProductionOrder.id).filter_by(warehouse_id=key["warehouse_id"]))
    gate = Barrier(2)
    def process(_):
        gate.wait(timeout=20)
        return call(c, user, PROCESS, request).status_code
    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(process, (1, 2))) == [200, 409]
    assert db.scalar(select(func.count()).select_from(ProductionOrder).filter_by(warehouse_id=key["warehouse_id"])) == 1
    assert len(ok(c, svc, EXCHANGE, dict(key, action="poll"))["events"]) == 1

def test_supply_failure_recovery_and_partial_receipt(db, scene, link):
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from test_p0007_document_review import inbound
    from test_p0007_receipt import accept, posted

    c, user, service, key, msg, _ = link
    key.update(kind="supply")
    order = inbound(scene, dispatch=True)
    start = datetime.now(timezone.utc) + timedelta(days=1)
    msg.update(type="supply", data=dict(expected_at=start.isoformat(), inbound_ref=order["order_no"],
        lines=[dict(material=scene["product"].sku, unit="EA", inbound_line="01", expected_qty="6", line_ref="07")]))
    publish(c, user, key, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "failed"
    source = ok(c, user, "CAP-IN-006", order)["inbound_order_id"]
    assert handle(link, msg, 2)["state"] == "executed"
    assert posted(db, scene) == 0
    notice, = ok(c, user, "CAP-IN-015", {"inbound_order_id": source})["rows"]
    args = dict(notice_id=notice["notice_id"], inbound_order_id=source)
    ok(c, user, "CAP-IN-014", dict(args, action="revise", version=1, reason="预约",
        expected_at=start.isoformat(), window_end=(start+timedelta(hours=2)).isoformat(),
        dock_id=scene["dock"].id, lines=[dict(line_no=1, qty="6")]))
    receipt = ok(c, user, "CAP-IN-014", dict(args, action="arrive", version=2, receipt_no=uniq("ARR")))
    accept(c, user, receipt["receipt_id"], 4)
    assert posted(db, scene) == 4
    assert handle(link, msg, 3, "refresh")["version"] == 4
    assert handle(link, msg, 4, "refresh")["version"] == 4
    events = ok(c, service, EXCHANGE, dict(key, action="poll"))["events"]
    assert len(events) == 3
    row, = events[-1]["data"]["feedback"]["lines"]
    assert row["line_ref"] == "07" and Decimal(row["accepted_qty"]) == 4
    assert Decimal(row["expected_qty"]) == 6 and posted(db, scene) == 4


def test_snapshot_comparison_requires_verified_correction(db, scene, link):
    from test_p00051_http_outbound import _stocked
    from decimal import Decimal

    c, user, service, key, msg, _ = link
    _stocked(db, c, user, scene)
    key.update(kind="snapshot")
    at = db.scalar(select(func.clock_timestamp())).isoformat()
    before = list(db.scalars(select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"])))
    line = dict(material=scene["product"].sku, unit="EA", lot=None, quality="AVAILABLE", bucket="warehouse",
                line_ref="01", on_hand="19")
    msg.update(type="snapshot", action="compare",
               data=dict(as_of=at, lines=[line, dict(line, line_ref="02", bucket="transit", on_hand="0")]))
    publish(c, user, key, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "disputed"
    first = ok(c, service, EXCHANGE, dict(key, action="poll"))["events"][0]
    stock, transit = first["data"]["feedback"]["lines"]
    assert Decimal(stock["actual_qty"]) == 20 and transit["state"] == "matched"
    args = dict(key, action="resolve", message_id=msg["message_id"], version=2, peer=msg["source"], note="复核")
    assert call(c, user, PROCESS, args).status_code == 409
    corrected = later(msg, 2, data=dict(as_of=at, lines=[dict(line, on_hand="20"), msg["data"]["lines"][1]]))
    send(link, corrected)
    assert handle(link, corrected)["state"] == "executed"
    assert ok(c, user, PROCESS, args)["state"] == "resolved"
    assert set(before) == set(db.scalars(select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"])))

def test_confirmation_is_not_a_business_reconciliation(db, scene, link):
    from copy import deepcopy
    c, user, svc, key, msg, _ = link
    publish(c, user, key, msg)
    send(link, msg)
    handle(link, msg)
    event, = ok(c, svc, EXCHANGE, dict(key, action="poll"))["events"]
    eid = event["message_id"]
    ok(c, svc, EXCHANGE, dict(key, action="ack", event=eid))
    actual = event["data"]["feedback"]
    wrong = deepcopy(actual)
    wrong["lines"][0]["issued_qty"] = "1"
    comparison = dict(key, action="compare", event=eid, observed=wrong, check_version=1)
    for _ in range(2):
        assert ok(c, svc, EXCHANGE, comparison)["comparison"] == "different"
    request = dict(key, action="verify", event=eid, version=3, message_id=msg["message_id"],
                   peer=msg["source"], note="核对过账")
    assert call(c, user, PROCESS, request).status_code == 409
    from test_p0007_metrics import metric
    base = ok(c, user, "CAP-RPT-016", metric(scene, "exchange_production", group="stage"))
    assert base["rows"][0]["stage"] == "有差异或待复查" and base["rows"][0]["actual"] == "0"
    live = dict(key, kind="exchange_production", action="live", threshold="1")
    hit, = ok(c, user, "CAP-ALR-001", live)["rows"]
    assert hit["message_id"] == msg["message_id"] and hit["peer"] == msg["source"]
    assert call(c, svc, EXCHANGE, dict(comparison, observed=actual)).status_code == 409
    assert ok(c, svc, EXCHANGE, dict(comparison, observed=actual, check_version=2))["comparison"] == "review"
    assert handle(link, msg, 4, "verify", event=eid)["version"] == 5
    detail = ok(c, user, READ, dict(key, action="detail", peer=msg["source"], message_id=msg["message_id"]))
    result, = detail["events"]
    assert ok(c, user, "CAP-ALR-001", live)["total"] == 0
    summary = metric(scene, "exchange_production", group="stage")
    after = ok(c, user, "CAP-RPT-016", summary)
    assert after["rows"][0]["actual"] == "1" and after["rows"][0]["stage"] == "比对一致"
    assert call(c, user, "CAP-RPT-016", dict(summary, snapshot=base["snapshot"],
        until=base["until"], drill={k: base["rows"][0][k] for k in base["dimensions"]})).status_code == 409
    view = ok(c, user, "CAP-RPT-016", dict(summary, group="detail", search=msg["external_ref"]))
    row, = view["rows"]
    assert row["category"] == msg["source"] and row["reference"] == msg["message_id"]
    assert row["attempts"] == "1" and row["business_number"] == actual["number"]
    assert result["confirmed"] and result["comparison"] == "verified"
    assert [x["state"] for x in result["checks"]] == ["verified", "review", "different"]
    assert result["checks"][-1]["changes"] == [dict(line_ref="0001", field="issued_qty")]
    assert not db.scalar(select(StockLedger.id).filter_by(warehouse_id=key["warehouse_id"]))


def test_device_reports_only_observe_the_bound_unit(db, scene, link):
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.domain.models import Location
    from test_p00052_task_and_ship_gate import _stock_in, _open

    c, user, svc, key, msg, _ = link
    hu = _stock_in(db, scene, hu_type="pallet", qty=5)
    code = _open(db, hu)
    created = ok(c, user, "CAP-OUT-012", dict(action="create_repack_task", code=code,
        new_code=uniq("HU"), hu_type="carton", reason="现场核对"))
    task = db.get(WarehouseTask, created["task"]["task_id"])
    key.update(kind="device")
    msg.update(type="device", action="observe", data=dict(task_ref=task.task_no, unit_ref=hu.code,
        position=db.get(Location, hu.location_id).code, observation="arrived"))
    publish(c, user, key, msg)
    send(link, msg)
    assert handle(link, msg)["state"] == "executed"
    wrong = later(msg, 2, data=dict(msg["data"], unit_ref="wrong"))
    send(link, wrong)
    assert handle(link, wrong)["state"] == "failed"
    db.expire_all()
    assert task.state == "created" and hu.status != "retired"

def test_disconnected_peer_recovers_after_gateway_starts(db, link, tmp_path):
    import json
    import os
    import socket
    import subprocess
    import sys
    from pathlib import Path
    from factoryflow.config import settings
    from factoryflow.identity import rotate_service_credential
    from test_p00051_process_restart import _wait_ready

    c, user, _, key, msg, _ = link
    publish(c, user, key, msg)
    credential = rotate_service_credential(db, code=msg["source"])
    db.commit()
    backend = Path(__file__).resolve().parents[1]
    tool = backend.parent / "tools" / "integration-peer" / "peer.py"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

        def peer(operation):
            args = dict(operation=operation, message=msg, secret=credential, source=msg["source"],
                        route=key, port=port)
            return subprocess.run([sys.executable, str(tool), str(tmp_path/"local.db")],
                input=json.dumps(args), capture_output=True, text=True, timeout=25)
        queued = peer("queue")
        assert queued.returncode == 0
        offline = peer("flush")
        assert offline.returncode != 0 and "连接中断" in offline.stderr
        sock.listen()
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "factoryflow.main:app",
            "--fd", str(sock.fileno()), "--log-level", "warning"], pass_fds=(sock.fileno(),),
            cwd=backend, env={**os.environ, "FFWMS_DATABASE_URL": settings.database_url,
                              "FFWMS_AUTH": "database", "FFWMS_ENVIRONMENT": "development"})
        try:
            _wait_ready(f"http://127.0.0.1:{port}")
            result = peer("flush")
            assert result.returncode == 0, result.stderr
            sent, = json.loads(result.stdout)
            assert sent["command_ref"] == json.loads(queued.stdout)["ref"]
            assert sent["result"]["state"] == "received"
            assert json.loads(peer("flush").stdout) == []
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
                raise
    assert handle(link, msg)["state"] == "executed"
    assert db.scalar(select(func.count()).select_from(ProductionOrder).filter_by(
        warehouse_id=key["warehouse_id"])) == 1


def test_publish_rechecks_delivery_impact_after_peer_ack(db, link):
    client, admin, service, key, msg, _ = link
    publish(client, admin, key, msg)
    send(link, msg)
    handle(link, msg)
    event, = ok(client, service, EXCHANGE, dict(key, action="poll"))["events"]
    change = dict(key, peer=msg["source"], enabled=False, version=1, sample=msg, mapping={},
                  negative=dict(msg, schema_version="2.1"))
    old = ok(client, admin, READ, dict(change, action="preview"))
    assert old["impact"]["unconfirmed"][0] == 1
    ok(client, service, EXCHANGE, dict(key, action="ack", event=event["message_id"]))
    commit = dict(change, action="publish", note="暂停交换", digest=old["digest"])
    assert call(client, admin, CONFIG, commit).status_code == 409
    current = ok(client, admin, READ, dict(change, action="preview"))
    assert "unconfirmed" not in current["impact"]
    assert current["impact"]["executed"] == old["impact"]["executed"]
    wrong = dict(event["data"]["feedback"], state="closed")
    ok(client, service, EXCHANGE, dict(key, action="compare", event=event["message_id"],
                                      observed=wrong, check_version=1))
    assert call(client, admin, CONFIG, dict(commit, digest=current["digest"])).status_code == 409
    changed = ok(client, admin, READ, dict(change, action="preview"))
    assert changed["impact"]["unresolved"][0] == 1
    assert ok(client, admin, CONFIG, dict(commit, digest=changed["digest"]))["enabled"] is False
