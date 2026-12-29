"""Explicit opt-in run on local weights only. The transport and results are real."""

import pytest
from test_p00051_capability_http_matrix import scene
from test_p0009_management import drum, signoff, readiness, shortage, many, denials


@pytest.fixture(autouse=True)
def onsite(monkeypatch):
    monkeypatch.delenv("FFWMS_AI_KEY", raising=False)
    monkeypatch.delenv("FFWMS_AI_CONNECTIONS_FILE", raising=False)
    monkeypatch.setenv("FFWMS_AI_PROTOCOL", "ollama")
    monkeypatch.setenv("FFWMS_AI_ENDPOINT", "http://127.0.0.1:11434/api/chat")
    monkeypatch.setenv("FFWMS_AI_MODEL", "qwen3.5:0.8b")
    monkeypatch.delenv("FFWMS_AI_OUTPUT", raising=False)


@pytest.mark.parametrize(
    "experiment", [drum, signoff, readiness, shortage, many, denials]
)
def test_onsite(db, scene, experiment):
    experiment(db, scene)


from test_p0009_management import branches, two_warehouses


def test_branches_live(db, two_warehouses):
    branches(db, two_warehouses)
