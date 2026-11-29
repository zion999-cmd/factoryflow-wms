"""Health endpoint tests (P0003.2 §六 / §8).

live must never depend on the database; ready must report not-ready when the
database is unavailable — without ever claiming a task failed or completed.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from factoryflow.api import health as health_module
from factoryflow.api.health import router as health_router
from factoryflow.config import settings as app_settings
from factoryflow.errors import InfrastructureError
from factoryflow.observability.middleware import install_observability


@pytest.fixture()
def ready_client(engine):
    """App whose readiness check uses the real test database."""

    def _override():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    install_observability(app)
    app.include_router(health_router)
    app.dependency_overrides[health_module.get_session] = _override
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def broken_client(engine):
    """App whose database check always fails."""

    def _override():
        with Session(engine) as session:
            yield session

    app = FastAPI()
    install_observability(app)
    app.include_router(health_router)
    app.dependency_overrides[health_module.get_session] = _override

    def _boom(_session):
        raise InfrastructureError("database unavailable", details={"check": "database"})

    original = health_module.check_database
    health_module.check_database = _boom
    try:
        with TestClient(app) as c:
            yield c
    finally:
        health_module.check_database = original


def test_legacy_health_is_unchanged(ready_client):
    resp = ready_client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_live_does_not_touch_the_database(ready_client, monkeypatch):
    def _explode(_session):  # pragma: no cover - must not be called
        raise AssertionError("live must not check dependencies")

    monkeypatch.setattr(health_module, "check_database", _explode)
    resp = ready_client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "live"}


def test_ready_reports_ready_when_database_is_up(ready_client):
    resp = ready_client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == "ok"


def test_ready_reports_not_ready_when_database_is_down(broken_client):
    resp = broken_client.get("/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"] == "unavailable"
    assert body["failed"] == ["database"]


def test_not_ready_does_not_claim_a_task_outcome(broken_client):
    body = broken_client.get("/health/ready").json()
    assert body["taskOutcome"] == "unknown"
    assert "failed" in body and "completed" not in body


def test_ready_can_skip_the_database_check(ready_client, monkeypatch):
    monkeypatch.setattr(app_settings, "readiness_check_database", False)
    resp = ready_client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json()["checks"] == {}


def test_real_database_check_passes_against_test_database(engine):
    with Session(engine) as session:
        health_module.check_database(session)  # must not raise


def test_real_database_check_raises_when_unreachable():
    bad = create_engine(
        "postgresql+psycopg://nobody:nobody@127.0.0.1:1/does_not_exist",
        connect_args={"connect_timeout": 1},
    )
    try:
        with Session(bad) as session:
            with pytest.raises(InfrastructureError):
                health_module.check_database(session)
    finally:
        bad.dispose()


def test_health_endpoints_carry_trace_headers(ready_client):
    resp = ready_client.get("/health/ready", headers={"X-Trace-ID": "trace-health-0001"})
    assert resp.headers["x-trace-id"] == "trace-health-0001"
