"""仅显式运行。与本机 Ollama 及独立 PostgreSQL 核对正式检测和发布。"""

from test_p0008_models import setup, probe, publish, result, scene


def test_managed_ollama(db, scene, monkeypatch):
    monkeypatch.delenv("FFWMS_AI_CONNECTIONS_FILE", raising=False)
    monkeypatch.delenv("FFWMS_AI_KEY", raising=False)
    monkeypatch.setenv("FFWMS_AI_PROTOCOL", "ollama")
    monkeypatch.setenv("FFWMS_AI_ENDPOINT", "http://127.0.0.1:11434/api/chat")
    monkeypatch.setenv("FFWMS_AI_MODEL", "qwen3.5:0.8b")
    c, auth = setup(db, scene)
    ref, r = probe(
        c, auth, connection="deployment", model="qwen3.5:0.8b", sharing="history"
    )
    proof = result(r)
    assert proof["state"] == "compatible"
    assert proof["reported"] > 0
    assert result(publish(c, auth, ref))["enabled"]
