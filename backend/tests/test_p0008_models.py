"""通过真实回环 HTTP 和 PostgreSQL 核对管理版本、探测、发送边界与用量。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import secrets
import pytest
from sqlalchemy import select
from factoryflow.approvals import ApiCommand
from factoryflow.copilot.models import Publication
from factoryflow.copilot.publication import ADMIN
from factoryflow.capabilities.assistant_settings import LIST, PROBE, DEPLOY, INFO
import test_p00051_capability_http_matrix as matrix
from test_p00051_capability_http_matrix import http, operator, call, uniq

scene = matrix.scene
ROOT = "/v1/copilot"


@pytest.fixture
def peer(monkeypatch, tmp_path):
    # 每个模拟部署独立命名，保留真实版本和审计，不影响同库其他套件的环境配置。
    monkeypatch.setattr(
        "factoryflow.copilot.publication.KIND", "m" + secrets.token_hex(5)
    )
    for var in ("MODEL", "ENDPOINT", "PROTOCOL", "KEY"):
        monkeypatch.delenv("FFWMS_AI_" + var, raising=False)
    secret = secrets.token_urlsafe()
    received = []

    class Reply(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(
                (
                    self.path,
                    body,
                    self.headers.get("Authorization") == "Bearer " + secret,
                )
            )
            self.send_response(200)
            self.end_headers()
            if body["model"] == "broken":
                return
            fn = {"name": "check_connection", "arguments": {"value": "OK"}}
            if "库存" in str(body["messages"]):
                fn = {"name": "CAP_WEB_003", "arguments": {}}
            delta = (
                {"content": "已连接"}
                if body["model"] == "plain"
                else {"tool_calls": [dict(function=fn)]}
            )
            if self.path == "/chat":
                result = dict(
                    message=delta, done=True, prompt_eval_count=7, eval_count=4
                )
                self.wfile.write((json.dumps(result) + "\n").encode())
            else:
                result = dict(choices=[dict(delta=delta)], usage=dict(total_tokens=14))
                self.wfile.write(
                    ("data: " + json.dumps(result) + "\n\ndata: [DONE]\n\n").encode()
                )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Reply)
    runner = threading.Thread(target=server.serve_forever, daemon=True)
    runner.start()
    file = tmp_path / "connections.toml"

    def configure(port):
        file.write_text(f"""[connections.plant]
endpoint="http://127.0.0.1:{port}/chat"
protocol="ollama"
models=["normal","plain","broken"]
ceiling="current"
key="{secret}"
[connections.local]
endpoint="http://127.0.0.1:{port}/v1/chat/completions"
protocol="openai"
models=["private"]
ceiling="history"
[connections.cloud]
endpoint="https://example.invalid/v1/chat/completions"
protocol="openai"
models=["external"]
ceiling="goal"
""")
        file.chmod(0o600)

    configure(server.server_port)
    monkeypatch.setenv("FFWMS_AI_CONNECTIONS_FILE", str(file))
    try:
        yield received, secret, file, configure
    finally:
        server.shutdown()
        server.server_close()
        runner.join(timeout=5)


def setup(db, scene):
    return http(db), operator(db, scene, permissions=(*ADMIN, "*.global"))


def version(c, auth):
    return result(call(c, auth, LIST, {}))["version"]


def write(c, user, key, data, ref=None):
    return c.post(
        "/v1/capabilities/" + key,
        headers=user,
        json=dict(command_ref=ref or uniq("probe"), payload=data),
    )


def result(r):
    assert r.status_code == 200, r.text[:140]
    return r.json()["result"]


def probe(c, auth, **extra):
    body = dict(
        connection="plant", version=version(c, auth), model="normal", sharing="current"
    )
    ref = uniq("test")
    return ref, write(c, auth, PROBE, {**body, **extra}, ref)


def publish(c, auth, test=None, ref=None, rev=None):
    body = dict(
        version=version(c, auth) if rev is None else rev,
        enabled=bool(test),
        reason="现场核实",
    )
    if test:
        body["probe_ref"] = test
    return write(c, auth, DEPLOY, body, ref)


def ask(c, user, extra=None):
    thread = c.post(ROOT + "/threads", headers=user, json=dict(title="本班")).json()[
        "id"
    ]
    return c.post(
        ROOT + f"/threads/{thread}/jobs",
        headers=user,
        json=dict(
            goal="查询库存",
            client_ref=uniq("goal"),
            page=dict(module="敏感页面", **(extra or {})),
        ),
    )


def test_operator_controls_and_secret(db, scene, peer):
    incoming, secret, path, _ = peer
    c, auth = setup(db, scene)
    operator_only = operator(db, scene, permissions=["stock.read"])
    assert call(c, operator_only, LIST, {}).status_code == 404
    assert call(c, operator(db, scene, permissions=ADMIN), LIST, {}).status_code == 403
    assert ask(c, operator_only).status_code == 403
    assert not incoming
    assert probe(c, auth, sharing="history")[1].status_code == 422
    assert not incoming
    for options, expected in [
        ({"model": "plain"}, "incompatible"),
        ({"model": "broken"}, "unavailable"),
    ]:
        ref, r = probe(c, auth, **options)
        assert result(r)["state"] == expected
        assert publish(c, auth, ref).status_code == 409
    ref, response = probe(c, auth)
    assert result(response)["reported"] == 11
    assert incoming[-1][2] and "敏感页面" not in str(incoming[-1])
    other = operator(db, scene, permissions=(*ADMIN, "*.global"))
    assert publish(c, other, ref).status_code == 409
    v = version(c, auth)
    cmd = uniq("deploy")
    r = publish(c, auth, ref, cmd, v)
    assert result(r) == dict(version=v + 1, enabled=True)
    assert publish(c, auth, ref, cmd, v).json()["replayed"]
    assert publish(c, auth, ref, rev=v).status_code == 409
    for body in [
        r.text,
        response.text,
        call(c, auth, LIST, {}).text,
        str(db.scalars(select(Publication.document)).all()),
        str(db.scalars(select(ApiCommand.result).filter_by(capability_id=PROBE)).all()),
    ]:
        assert secret not in body and "http://" not in body
    path.chmod(0o644)
    assert result(call(c, auth, LIST, {}))["note"]
    assert not result(publish(c, auth))["enabled"]


def test_local_http_goal_only_usage_and_stop(db, scene, peer):
    incoming, _, _, _ = peer
    c, auth = setup(db, scene)
    user = operator(db, scene, permissions=["stock.read", "copilot.use"])
    ref, r = probe(c, auth, connection="local", model="private", sharing="goal")
    assert result(r)["reported"] == 14 and not incoming[-1][2]
    result(publish(c, auth, ref))
    before = result(call(c, auth, LIST, {}))["stats"]
    assert call(c, user, INFO, dict(expected_version=0)).status_code == 409
    assert result(call(c, user, INFO, dict(expected_version=1)))["version"] == 1
    assert result(call(c, user, INFO, {}))["sharing"] == "goal"
    job = ask(c, user)
    assert job.status_code == 200, job.text[:120]
    path = ROOT + "/jobs/" + job.json()["id"]
    record = c.get(path, headers=user).json()
    assert record["state"] == "stopped", [
        (e["kind"], e["message"]) for e in record["events"]
    ]
    assert len(incoming) == 2 and "敏感页面" not in str(incoming)
    assert any(e["kind"] == "tool" for e in record["events"])
    stats = result(call(c, auth, LIST, {}))["stats"]
    assert stats["reported"] - before["reported"] == 14
    result(publish(c, auth))
    assert not result(call(c, user, INFO, {}))["available"]
    assert ask(c, user).status_code == 409
    assert len(incoming) == 2


def test_remote_requires_permission_scope_and_job_consent(db, scene, peer, monkeypatch):
    # 只替换外网传输，决不连接外部模型。
    from factoryflow.copilot.provider import Provider

    calls = []

    def infer(self, messages, tools, emit):
        calls.append(messages)
        return "需要更明确的目标", [], 1

    monkeypatch.setattr(
        Provider,
        "chat",
        lambda *args: ("", [("check_connection", {"value": "OK"})], 10),
    )
    c, auth = setup(db, scene)
    assert (
        probe(c, auth, connection="cloud", model="external", sharing="current")[
            1
        ].status_code
        == 422
    )
    ref, r = probe(c, auth, connection="cloud", model="external", sharing="goal")
    assert result(r)["state"] == "compatible"
    result(publish(c, auth, ref))
    monkeypatch.setattr(Provider, "chat", infer)
    user = operator(
        db, scene, permissions=["stock.read", "copilot.use", "copilot.remote"]
    )
    local = operator(db, scene, permissions=["stock.read", "copilot.use"])
    v = result(call(c, user, INFO, {}))
    extra = dict(remote_consent=v["consent"])
    assert ask(c, local, extra).status_code == 403
    assert ask(c, user).status_code == 403
    assert not calls
    assert ask(c, user, extra).status_code == 200
    assert len(calls) == 1 and "敏感页面" not in str(calls)
    assert v["consent"] not in str(calls)


def test_endpoint_change_invalidates_proof(db, scene, peer):
    incoming, _, _, configure = peer
    c, auth = setup(db, scene)
    ref, r = probe(c, auth)
    assert result(r)["state"] == "compatible"
    configure(1)
    assert publish(c, auth, ref).status_code == 409
    assert len(incoming) == 1


def test_serial_publication(engine, db, scene, peer, monkeypatch):
    from factoryflow.copilot import publication
    from test_p0007_review_concurrency import _start, _pid_of
    from time import monotonic
    from sqlalchemy import text

    c, auth = setup(db, scene)
    ref, r = probe(c, auth)
    assert result(r)["state"] == "compatible"
    rev = version(c, auth)
    entered, release = threading.Event(), threading.Event()
    holder = []
    original = publication.audit_business

    def pause(session, **kwargs):
        original(session, **kwargs)
        holder.append(_pid_of(session))
        entered.set()
        assert release.wait(30)

    monkeypatch.setattr(publication, "audit_business", pause)
    worker, first = _start(lambda: publish(c, auth, ref, rev=rev))
    try:
        assert entered.wait(15), first
        other, second = _start(lambda: publish(http(db), auth, ref, rev=rev))
        with engine.connect() as observer:
            deadline = monotonic() + 15
            while not observer.scalar(
                text(
                    "select exists(select 1 from pg_stat_activity where datname=current_database() and wait_event_type='Lock' and :holder=any(pg_blocking_pids(pid)))"
                ),
                dict(holder=holder[0]),
            ):
                observer.rollback()
                assert monotonic() < deadline, second
    finally:
        release.set()
    for thread, res, code in [(worker, first, 200), (other, second, 409)]:
        thread.join(timeout=20)
        assert res.get("result") == "ok", res
        assert res["value"].status_code == code, res["value"].text
    assert len(holder) == 1 and version(c, auth) == rev + 1


def test_stop_during_chat(db, scene, peer, monkeypatch):
    c, auth = setup(db, scene)
    ref, r = probe(c, auth)
    assert result(r)["state"] == "compatible"
    result(publish(c, auth, ref))
    user = operator(db, scene, permissions=["stock.read", "copilot.use"])
    disabled = []

    def stream(self, messages, tools, emit):
        disabled.append(result(publish(http(db), auth))["enabled"])
        emit("过期内容")
        return "", [("CAP_WEB_003", {})], 5

    monkeypatch.setattr("factoryflow.copilot.provider.Provider.chat", stream)
    job = ask(c, user)
    record = c.get(ROOT + "/jobs/" + job.json()["id"], headers=user).json()
    assert disabled == [False]
    assert record["state"] == "failed" and not record["draft"]
    assert not any(e["kind"] == "tool" for e in record["events"])
