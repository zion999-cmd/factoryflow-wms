"""Only inference is substituted here. Identity, gateway, approval and commands use PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select, func

from factoryflow.api import capability_api
from factoryflow.copilot.provider import Provider, ProviderError
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.returns import ReverseDocument
from factoryflow.identity import set_scopes
from test_p00051_capability_http_matrix import operator, scene, http, uniq, call

ROOT = "/v1/copilot"


@pytest.fixture
def station(db, scene, monkeypatch):
    client = http(db)
    client.raise_server_exceptions = True
    user = operator(db, scene)
    path = ROOT + "/threads"
    thread = client.post(path, headers=user, json=dict(title="本班")).json()["id"]
    sequence = []

    def infer(self, messages, tools, emit):
        emit("分析中")
        entry = sequence.pop(0)
        if callable(entry):
            entry = entry()
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, str):
            return entry, [], 10
        return "核实业务对象", [entry], 30

    monkeypatch.setattr(Provider, "chat", infer)

    def ask(goal, ref="init"):
        res = client.post(path + "/" + thread + "/jobs", headers=user,
                          json=dict(goal=goal, client_ref=ref))
        assert res.status_code == 200, res.text
        return ROOT + "/jobs/" + res.json()["id"]

    def read(key):
        r = client.get(key, headers=user)
        assert r.status_code == 200, r.text
        return r.json()

    def act(key, action, revision=None):
        version = revision or read(key)["revision"]
        return client.post(key + "/" + action, headers=user, json=dict(revision=version))

    return client, user, sequence, ask, act, read, path + "/" + thread


def inbound(scene):
    return dict(order_no=uniq("IN"), owner_id=scene["ox"].id, warehouse_id=scene["wh"].id,
                lines=[dict(product_id=scene["product"].id, expected_qty="4")])


def test_private_session_real_confirmation_and_unknown(db, scene, station, monkeypatch):
    client, user, seq, ask, act, read, path = station
    order = inbound(scene)
    qty = select(func.count()).select_from(InboundOrder).where(InboundOrder.order_no == order["order_no"])
    seq.extend([("CAP_WEB_003", {"warehouse_id":scene["wh"].id}), ("CAP_IN_006",order), "已核实"])
    key = ask("查询库存后创建入库单")
    assert read(key)["state"] == "waiting_confirmation", read(key)
    assert not db.scalar(qty)
    assert ask("查询库存后创建入库单") == key
    assert client.post(path+"/jobs",headers=user,json=dict(goal="其他",client_ref="init")).status_code==409
    other = operator(db, scene)
    assert client.get(path,headers=other).status_code == 404
    assert client.get(key,headers=other).status_code == 404
    assert client.put(path,headers=other,json=dict(title="另班")).status_code == 404
    assert client.put(path,headers=user,json=dict(title="复查")).json()["title"] == "复查"
    before = read(key)["revision"]

    def lost():
        raise ConnectionError("response lost")

    monkeypatch.setattr(capability_api, "_fault_after_commit", lost)
    assert act(key, "confirm").status_code == 200
    assert read(key)["state"] == "unknown", read(key)
    assert db.scalar(qty) == 1
    assert act(key, "confirm",before).status_code == 409
    assert act(key, "resume").status_code == 200
    result = read(path)["jobs"][0]
    assert result["state"] == "succeeded", result
    assert db.scalar(qty) == 1
    facts = [e for e in result["events"] if e["kind"]=="tool"]
    assert [e["key"] for e in facts] == ["CAP-WEB-003","CAP-IN-006"]
    assert facts[1]["result"]["inbound_order_id"] == db.scalar(select(InboundOrder.id).where(
        InboundOrder.order_no == order["order_no"]))


def test_stop_during_inference_does_not_write(db, scene, station):
    client, user, seq, ask, act, read, path = station
    barrier, release = Event(), Event()
    order = inbound(scene)

    def wait():
        barrier.set()
        assert release.wait(20)
        return "CAP_IN_006", order

    seq.extend([wait, ("CAP_IN_006",order), "完成"])
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(ask, "创建入库单")
        try:
            assert barrier.wait(20)
            key = ROOT+"/jobs/"+read(path)["jobs"][0]["id"]
            assert act(key,"stop").status_code == 200
        finally:
            release.set()
        assert job.result() == key
    assert read(key)["state"] == "stopped"
    assert act(key,"resume").status_code==200
    assert read(key)["state"] == "waiting_confirmation"
    assert not db.scalar(select(InboundOrder.id).where(InboundOrder.order_no==order["order_no"]))
    with ThreadPoolExecutor(2) as pool:
        version = read(key)["revision"]
        codes = sorted(pool.map(lambda _: act(key,"confirm",version).status_code, range(2)))
    assert codes == [200,409]
    assert read(key)["state"]=="succeeded"


def test_revoke_while_planning(db, scene, station):
    client, user, seq, ask, act, read, path = station
    name = read("/v1/auth/me")["principal_id"]
    order = inbound(scene)

    def revoke():
        set_scopes(db, code=name, warehouse_ids={scene["wh"].id}, owner_ids={scene["oy"].id})
        db.commit()
        return "CAP_IN_006", order

    seq.append(revoke)
    key = ask("创建入库单")
    assert client.get(key,headers=user).status_code == 403
    assert read(path)["jobs"] == []
    assert not db.scalar(select(InboundOrder.id).where(InboundOrder.order_no==order["order_no"]))


def test_provider_recovery_and_input_denials(station):
    client, user, seq, ask, act, read, path = station
    seq.extend([ProviderError("模型中断"),("CAP_WEB_003",{}),"核对完成",
                ("CAP_IN_008",{}),("CAP_WEB_003",{"limit":-5}),("CAP_MD_012",{"action":"disable"})])
    key=ask("库存")
    assert read(key)["state"]=="failed"
    assert act(key,"resume").status_code==200
    assert read(key)["state"]=="succeeded"
    for i,goal in enumerate(["收货","库存","仓库"]):
        bad=read(ask(goal,str(i)))
        assert bad["state"]=="failed" and not bad["pending"]
    assert client.post(path+"/jobs",headers=user,json=dict(
        client_ref="bad",goal="password=example")).status_code==422


def test_application_requires_independent_approval(db, scene, station):
    client, user, seq, ask, act, read, path = station
    order = call(client,user,"CAP-IN-006",dict(inbound(scene),dispatch=True)).json()["result"]
    receipt = call(client,user,"CAP-IN-007", dict(receipt_no=uniq("R"),
        inbound_order_id=order["inbound_order_id"], dock_location_id=scene["dock"].id)).json()["result"]
    assert call(client,user,"CAP-IN-008",dict(receipt_id=receipt["receipt_id"], line_no=1,
                qty="4",command_ref=uniq("in"))).status_code == 200
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.product_id==scene["product"].id))
    payload = dict(doc_no=uniq("SCR"),warehouse_id=scene["wh"].id,reason="broken",post=False,
                   lines=[dict(identity_id=identity.id,location_id=scene["dock"].id,qty="1")])
    seq.extend([("CAP_RET_004",payload),"草稿已办理"])
    key=ask("报废申请")
    assert act(key,"confirm").status_code==200
    assert read(key)["state"]=="waiting_approval", read(key)
    approval="/v1/approvals/"+read(key)["pending"]["approval"]
    assert client.post(approval+"/decide",headers=user,json=dict(approve=True)).status_code==403
    assert act(key,"resume").status_code==200
    assert read(key)["state"]=="waiting_approval"
    decider=operator(db,scene,permissions={"approval.decide"})
    assert client.post(approval+"/decide",headers=decider,json=dict(approve=True)).status_code==200
    assert act(key,"resume").status_code==200
    assert read(key)["state"]=="succeeded",read(key)
    assert db.scalar(select(ReverseDocument).where(ReverseDocument.doc_no==payload["doc_no"])).state != "posted"
    assert db.scalar(select(StockBalance.on_hand).where(StockBalance.identity_id==identity.id))==4
    assert not db.scalar(select(StockLedger.id).where(StockLedger.identity_id==identity.id,
                                                     StockLedger.movement_type=="scrap"))

def test_rollback_before_commit_then_same_key_recovers(db, scene, station, monkeypatch):
    from factoryflow.approvals import ApiCommand
    client, user, seq, ask, act, read, path = station
    order = inbound(scene)
    seq.extend([("CAP_IN_006", order), "核实入库单"])
    key = ask("创建入库单")
    ref = read(key)["pending"]["ref"]
    original = capability_api.audit_business

    def reject_audit(*args, **kw):
        if kw["action"] == "capability.invoked":
            raise RuntimeError("write failed")
        return original(*args, **kw)

    monkeypatch.setattr(capability_api, "audit_business", reject_audit)
    assert act(key, "confirm").status_code == 200
    assert read(key)["state"] == "unknown"
    assert not db.scalar(select(ApiCommand).where(ApiCommand.command_ref == ref))
    assert not db.scalar(select(InboundOrder).where(InboundOrder.order_no == order["order_no"]))
    monkeypatch.setattr(capability_api, "audit_business", original)
    assert act(key, "resume").status_code == 200
    assert read(key)["state"] == "succeeded"
    assert db.scalar(select(ApiCommand.status).where(ApiCommand.command_ref == ref)) == "succeeded"
    assert db.scalar(select(func.count()).select_from(InboundOrder).where(
        InboundOrder.order_no == order["order_no"])) == 1


def test_actual_provider_transport_limits_and_redaction(monkeypatch):
    from io import BytesIO
    from factoryflow.copilot.provider import minimize
    import http.client
    import json

    class Response(BytesIO):
        status = 200

    stream = Response(b'data: {"choices":[{"delta":{"content":"hello"}}]}\n'
                      b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":'
                      b'{"name":"CAP_WEB_003","arguments":"{"}}]}}]}\n'
                      b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":'
                      b'{"arguments":"}"}}]}}]}\n'
                      b'data: {"usage":{"total_tokens":123}}\ndata: [DONE]\n')

    class Transport:
        def __init__(self, *a, **kw):
            pass

        def request(self, method, path, body, headers):
            assert json.loads(body)["stream"] is True

        def getresponse(self):
            return stream

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Transport)
    monkeypatch.setenv("FFWMS_AI_MODEL", "test")
    monkeypatch.setenv("FFWMS_AI_PROTOCOL", "openai")
    monkeypatch.setenv("FFWMS_AI_ENDPOINT", "https://example.invalid/v1/chat/completions")
    parts = []
    assert Provider().chat([], [], parts.append) == ("hello", [("CAP_WEB_003", {})], 123)
    assert parts == ["hello"]
    stream.status = 429
    with pytest.raises(ProviderError, match="限流"):
        Provider().chat([], [], parts.append)
    stream.status = 200
    with pytest.raises(ProviderError, match="中断"):
        Provider().chat([], [], parts.append)
    assert minimize({"user":{"password":"example","access_token":"secret","note":"memo","qty":2}}) == {
        "user":{"qty":2}}

def test_named_steps_must_be_proved_by_tool_receipts(station):
    client, user, seq, ask, act, read, path = station
    seq.extend([("CAP_WEB_002", {}), "接下来查询库存", ("CAP_WEB_003", {}), "两步完成"])
    key = ask("先调用CAP_WEB_002，再调用CAP-WEB-003查库存。")
    job = read(key)
    assert job["state"] == "succeeded"
    assert [e["key"] for e in job["events"] if e["kind"]=="tool"] == ["CAP-WEB-002","CAP-WEB-003"]
    assert len([e for e in job["events"] if e["kind"]=="incomplete"])==1
    seq.extend(["已执行", "查询完成"])
    failed = read(ask("查询 CAP-WEB-003", "unproven"))
    assert failed["state"] == "failed"
    assert not [e for e in failed["events"] if e["kind"]=="tool"]
    seq.extend(["不应产生收货"])
    assert read(ask("调用 CAP_IN_008", "physical"))["state"]=="failed"
