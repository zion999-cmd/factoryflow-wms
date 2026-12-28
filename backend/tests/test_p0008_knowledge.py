import json
import secrets
import pytest
from factoryflow.copilot import knowledge as kb
from factoryflow.capabilities.knowledge import SHOW, PUBLISH
from test_p0008_models import scene, operator, write, result, http, call, ROOT, uniq


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(kb, "KIND", "k" + secrets.token_hex(6))
    path = tmp_path / "knowledge.json"
    monkeypatch.setenv("FFWMS_KNOWLEDGE_FILE", str(path))
    pack = kb.read_file(False)
    pack["release"] = "2"
    pack["articles"][0]["body"] = "复盘培训须重核，不自动调整。"
    path.write_text(json.dumps(pack))
    return path, pack


def test_scope_and_reference_only(db, scene, book, monkeypatch):
    c = http(db)
    user = operator(db, scene, permissions=["copilot.use", "stock.read"])
    assert call(c, user, SHOW, {}).status_code == 404
    assert (
        call(
            c,
            operator(db, scene, permissions=["stock.read"]),
            kb.READ,
            {"query": "盘点"},
        ).status_code
        == 404
    )

    def find(q, **filters):
        return result(call(c, user, kb.READ, dict(query=q, **filters)))

    assert find("CAP-MD-012")["total"] == 0
    assert find("CAP-WEB-003")["total"] == 1
    assert find("MRP")["rows"][0]["category"] == "通用知识"
    assert find("库存")["total"] > 5 and find("库存", offset=5)["rows"]
    assert all(
        r["category"] == "岗位模板" for r in find("库存", category="岗位模板")["rows"]
    )
    hits = find("如何进行盲盘复盘")
    assert hits["version"] == 0 and hits["rows"][0]["source"] == "D0024"
    assert "培训" not in hits["rows"][0]["body"]
    monkeypatch.setenv("FFWMS_AI_CONNECTIONS_FILE", "/nonexistent")
    sent = []
    monkeypatch.setattr(
        "factoryflow.copilot.provider.Provider.chat", lambda *a: sent.append(True)
    )
    thread = c.post(ROOT + "/threads", headers=user, json={"title": "手册"}).json()
    request = dict(client_ref=uniq("faq"), goal="如何进行盲盘复盘")
    path = ROOT + "/threads/" + thread["id"] + "/jobs"
    job = c.post(path, headers=user, json=request)
    assert job.status_code == 200, job.text[:200]
    record = c.get(ROOT + "/jobs/" + job.json()["id"], headers=user).json()
    assert record["state"] == "succeeded", [e["message"] for e in record["events"]]
    assert [e["key"] for e in record["events"] if e["kind"] == "tool"] == [kb.READ]
    assert record["tokens"] == 0 and not sent
    assert c.post(path, headers=user, json=request).json()["id"] == job.json()["id"]
    assert (
        c.post(
            path, headers=user, json=dict(client_ref=uniq("actual"), goal="查询库存")
        ).status_code
        == 409
    )


def test_trusted_publication(db, scene, book):
    path, pack = book
    c = http(db)
    auth = operator(db, scene, permissions=(*kb.ADMIN, "*.global"))
    assert (
        call(c, operator(db, scene, permissions=kb.ADMIN), SHOW, {}).status_code == 403
    )

    def preview():
        return call(c, auth, SHOW, {})

    def release():
        r = result(preview())
        return dict(version=r["version"], digest=r["digest"], reason="核实公开资料")

    data = release()
    pack["articles"][0]["source"] = "D0001"
    path.write_text(json.dumps(pack))
    assert preview().status_code == 422
    pack["articles"][0]["source"] = "D0024"
    pack["release"] = "3"
    path.write_text(json.dumps(pack))
    assert write(c, auth, PUBLISH, data).status_code == 409
    data = release()
    cmd = uniq("pub")
    assert result(write(c, auth, PUBLISH, data, cmd)) == dict(version=1, release="3")
    assert write(c, auth, PUBLISH, data, cmd).json()["replayed"]
    assert write(c, auth, PUBLISH, data).status_code == 409
    assert write(c, auth, PUBLISH, release()).status_code == 409
    assert len(result(preview())["history"]) == 1
    path.unlink()
    assert preview().status_code == 422
    u = operator(db, scene, permissions=["copilot.use"])
    r = result(call(c, u, kb.READ, dict(query="复盘培训")))
    assert r["release"] == "3" and "培训" in r["rows"][0]["body"]
