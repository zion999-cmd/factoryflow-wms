"""P0002.1 regression tests.

R01  configurable reporter paths actually take effect
R03  bind guard: loopback by default, remote requires explicit opt-in
R05  terminal-conflict: a late TASK_COMPLETE must not set execution_finished
     while the task stays CANCELLED
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import PREFIX, headers, submit_body
from rcs_mock.app import create_app
from rcs_mock.bind import (
    REMOTE_WARNING,
    RemoteBindRefused,
    is_loopback,
    resolve_bind_host,
)

TASK = f"{PREFIX}/api/robot/controller/task"


def _submit(client: TestClient) -> str:
    out = client.post(f"{TASK}/submit", json=submit_body(), headers=headers()).json()
    assert out["code"] == "SUCCESS", out
    return out["data"]["robotTaskCode"]


def _callback(client: TestClient, code: str, stage: str, path: str) -> dict:
    body = client.post(
        path,
        json={
            "robotTaskCode": code,
            "singleRobotCode": "AMR-01",
            "extra": {"values": {"taskStage": stage, "method": "notifyPodArr"}},
        },
        headers=headers(),
    ).json()
    payload = dict(body.get("data") or {})
    payload["code"] = body.get("code")
    return payload


# --------------------------------------------------------------------------
# R01 — configured reporter paths are honoured
# --------------------------------------------------------------------------
CUSTOM_TASK = "/custom/wms/hooks/rcs-task"
CUSTOM_RESOURCE = "/custom/wms/hooks/rcs-resource"


@pytest.fixture()
def custom_client():
    app = create_app(
        reporter_task_path=CUSTOM_TASK, reporter_resource_path=CUSTOM_RESOURCE
    )
    with TestClient(app) as c:
        yield c


def test_r01_custom_reporter_paths_are_registered(custom_client):
    paths = set(custom_client.app.openapi()["paths"])
    assert CUSTOM_TASK in paths
    assert CUSTOM_RESOURCE in paths
    # The default paths must no longer exist in this app.
    assert "/api/robot/reporter/task" not in paths
    assert "/api/robot/reporter/resource" not in paths


def test_r01_custom_task_callback_path_works(custom_client):
    code = _submit(custom_client)
    out = _callback(custom_client, code, "TASK_START", CUSTOM_TASK)
    assert out["code"] == "SUCCESS"
    assert out["accepted"] is True
    assert out["taskStatus"] == "EXECUTING"


def test_r01_custom_resource_path_works(custom_client):
    code = _submit(custom_client)
    out = custom_client.post(
        CUSTOM_RESOURCE,
        json={
            "robotTaskCode": code,
            "applyType": "APPLY_BIN",
            "resourceType": "ZONE",
            "resourceCode": "ZONE-A",
        },
        headers=headers(),
    ).json()
    assert out["code"] == "SUCCESS"
    assert out["data"]["type"] == "STORAGE"


def test_r01_health_reports_effective_paths(custom_client):
    health = custom_client.get("/_mock/health").json()
    assert health["reporterTaskPath"] == CUSTOM_TASK
    assert health["reporterResourcePath"] == CUSTOM_RESOURCE


def test_r01_paths_come_from_settings_by_default(monkeypatch):
    from rcs_mock.config import settings

    monkeypatch.setattr(settings, "reporter_task_path", "/env/task-hook")
    monkeypatch.setattr(settings, "reporter_resource_path", "/env/resource-hook")
    app = create_app()
    paths = set(app.openapi()["paths"])
    assert "/env/task-hook" in paths
    assert "/env/resource-hook" in paths


@pytest.mark.parametrize(
    "task,resource",
    [
        ("relative/task", "/abs/resource"),
        ("/abs/task", "relative/resource"),
        ("/same", "/same"),
    ],
)
def test_r01_invalid_path_configuration_is_rejected(task, resource):
    with pytest.raises(ValueError):
        create_app(reporter_task_path=task, reporter_resource_path=resource)


# --------------------------------------------------------------------------
# R03 — bind-address guard
# --------------------------------------------------------------------------
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2"])
def test_r03_loopback_hosts_are_allowed_without_optin(host):
    assert is_loopback(host) is True
    assert resolve_bind_host(host, allow_remote=False) == host


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "::", "10.0.0.5"])
def test_r03_remote_bind_is_refused_by_default(host):
    assert is_loopback(host) is False
    with pytest.raises(RemoteBindRefused, match="non-loopback"):
        resolve_bind_host(host, allow_remote=False)


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10"])
def test_r03_remote_bind_requires_explicit_optin(host):
    assert resolve_bind_host(host, allow_remote=True) == host


def test_r03_remote_warning_is_explicit_about_no_production_security():
    assert "NO authentication" in REMOTE_WARNING
    assert "no production security guarantee" in REMOTE_WARNING


def test_r03_cli_refuses_remote_bind_without_optin(monkeypatch, capsys):
    from rcs_mock import __main__ as entry
    from rcs_mock.config import settings

    monkeypatch.setattr(settings, "host", "0.0.0.0")
    monkeypatch.setattr(settings, "allow_remote", False)
    monkeypatch.setattr(
        entry.uvicorn, "run", lambda *a, **k: pytest.fail("uvicorn must not start")
    )
    rc = entry.main()
    assert rc == 2
    assert "non-loopback" in capsys.readouterr().err


def test_r03_cli_binds_loopback_without_warning(monkeypatch, capsys):
    from rcs_mock import __main__ as entry
    from rcs_mock.config import settings

    started: dict = {}
    monkeypatch.setattr(settings, "host", "127.0.0.1")
    monkeypatch.setattr(
        entry.uvicorn, "run", lambda _target, **kw: started.update(kw)
    )
    assert entry.main() == 0
    assert started["host"] == "127.0.0.1"
    assert "SECURITY" not in capsys.readouterr().err


def test_r03_health_declares_control_plane_is_test_only(client):
    health = client.get("/_mock/health").json()
    assert health["controlPlane"] == "unauthenticated-test-only"
    assert health["loopbackOnly"] is True


# --------------------------------------------------------------------------
# R05 — terminal conflict must not create internal inconsistency
# --------------------------------------------------------------------------
def test_r05_complete_after_cancel_does_not_set_execution_finished(client):
    code = _submit(client)

    cancelled = client.post(
        f"{TASK}/cancel", json={"robotTaskCode": code}, headers=headers()
    ).json()
    assert cancelled["data"]["taskStatus"] == "CANCELLED"

    late = _callback(client, code, "TASK_COMPLETE", "/api/robot/reporter/task")
    assert late["accepted"] is False
    assert late["rejection"] == "terminal_conflict"
    assert late["taskStatus"] == "CANCELLED"
    assert late["executionFinished"] is False, (
        "a late TASK_COMPLETE must not mark execution finished on a cancelled task"
    )

    state = client.get("/_mock/state").json()
    assert state["tasks"][code]["status"] == "CANCELLED"
    assert state["tasks"][code]["executionFinished"] is False


def test_r05_complete_after_cancel_via_callback_is_consistent(client):
    code = _submit(client)
    _callback(client, code, "TASK_CANCEL", "/api/robot/reporter/task")

    late = _callback(client, code, "TASK_COMPLETE", "/api/robot/reporter/task")
    assert late["taskStatus"] == "CANCELLED"
    assert late["executionFinished"] is False

    state = client.get("/_mock/state").json()
    assert state["tasks"][code]["executionFinished"] is False


def test_r05_complete_on_finished_task_sets_execution_finished(client):
    code = _submit(client)
    done = _callback(client, code, "TASK_COMPLETE", "/api/robot/reporter/task")
    assert done["accepted"] is True
    assert done["executionFinished"] is True

    state = client.get("/_mock/state").json()
    assert state["tasks"][code]["status"] == "FINISHED"
    assert state["tasks"][code]["executionFinished"] is True


def test_r05_start_after_terminal_is_rejected_not_silently_accepted(client):
    code = _submit(client)
    client.post(f"/_mock/tasks/{code}/status", json={"status": "MANUALED"})

    late = _callback(client, code, "TASK_START", "/api/robot/reporter/task")
    assert late["accepted"] is False
    assert late["rejection"] == "terminal_conflict"
    assert late["taskStatus"] == "MANUALED"
    assert late["executionFinished"] is False


def test_r05_rejected_callback_is_still_retained_as_evidence(client):
    code = _submit(client)
    client.post(f"{TASK}/cancel", json={"robotTaskCode": code}, headers=headers())
    _callback(client, code, "TASK_COMPLETE", "/api/robot/reporter/task")

    recs = client.get(f"/_mock/callbacks/{code}").json()
    rejections = [r["rejection"] for r in recs["records"]]
    assert "terminal_conflict" in rejections
