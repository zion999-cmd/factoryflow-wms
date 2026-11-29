"""Shared fixtures for the RCS contract tests.

The mock runs in-process via FastAPI's TestClient, so a single command
(``make contract``) reproduces every scenario with no external services.
"""

import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools", "rcs-mock"))

from fastapi.testclient import TestClient  # noqa: E402

from rcs_mock.app import create_app  # noqa: E402

PREFIX = "/rcs/rtas"


@pytest.fixture()
def client():
    app = create_app()
    with TestClient(app) as c:
        yield c


def req_id() -> str:
    """A fresh X-lr-request-id (the vendor document caps it at 16 bytes)."""
    return uuid.uuid4().hex[:16]


def headers(rid: str | None = None, **extra) -> dict[str, str]:
    h = {
        "X-lr-request-id": rid or req_id(),
        "X-lr-appkey": "mock-appkey",
        "X-lr-version": "v1.0",
        "X-lr-trace-id": uuid.uuid4().hex[:32],
        "Content-Type": "application/json;charset=UTF-8",
    }
    h.update(extra)
    return h


def submit_body(**over) -> dict:
    body = {
        "taskType": "PF-LMR-COMMON",
        "targetRoute": [
            {"type": "STORAGE", "code": "BIN-01", "autoStart": 1, "operation": "COLLECT"},
            {"type": "SITE", "code": "SITE-01", "autoStart": 0, "operation": "DELIVERY"},
        ],
        "robotCode": ["AMR-01"],
    }
    body.update(over)
    return body


@pytest.fixture()
def submitted(client):
    """A submitted task with its request id and body, ready to query."""
    rid = req_id()
    body = submit_body()
    resp = client.post(f"{PREFIX}/api/robot/controller/task/submit", json=body, headers=headers(rid))
    data = resp.json()
    assert data["code"] == "SUCCESS", data
    return {
        "request_id": rid,
        "body": body,
        "robot_task_code": data["data"]["robotTaskCode"],
        "response": data,
    }
