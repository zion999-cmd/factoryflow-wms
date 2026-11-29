"""Error taxonomy tests (P0003.2 §四 / §8).

Covers: stable codes and HTTP mappings, retryability, no leakage of SQL /
connection strings / stack traces, and semantic compatibility with the existing
domain errors.
"""

from __future__ import annotations

import io
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from factoryflow.config import Environment, Settings
from factoryflow.domain.errors import (
    IdempotencyConflict,
    InsufficientStock,
    PostingConflict,
    UomMismatch,
)
from factoryflow.errors import (
    AppError,
    ConflictError,
    DomainError,
    InfrastructureError,
    IntegrationError,
    ValidationError,
)
from factoryflow.observability.logging import (
    configure_logging,
    get_logger,
    reset_logging,
)
from factoryflow.observability.middleware import install_observability

SECRET_DSN = "postgresql+psycopg://wms:supersecret@db:5432/wms"


def build_app() -> FastAPI:
    app = FastAPI()
    install_observability(app)

    @app.get("/insufficient")
    def insufficient() -> dict:
        raise InsufficientStock(1, 2, None, 5, 10)

    @app.get("/validation")
    def validation() -> dict:
        raise ValidationError("bad input", details={"field": "qty"})

    @app.get("/conflict")
    def conflict() -> dict:
        raise IdempotencyConflict("cmd-1")

    @app.get("/posting-conflict")
    def posting_conflict() -> dict:
        raise PostingConflict("deadlock")

    @app.get("/integration")
    def integration() -> dict:
        raise IntegrationError("rcs unreachable")

    @app.get("/infra")
    def infra() -> dict:
        raise InfrastructureError("database unavailable")

    @app.get("/boom")
    def boom() -> dict:
        # Leaks a DSN and SQL in the internal message — must not reach the client.
        raise RuntimeError(f"failed: {SECRET_DSN} SELECT * FROM secret_table")

    @app.get("/sqlalchemy")
    def sqlalchemy_error() -> dict:
        raise SQLAlchemyError(f"could not connect {SECRET_DSN}")

    return app


@pytest.fixture()
def client():
    with TestClient(build_app(), raise_server_exceptions=False) as c:
        yield c


# --- taxonomy -------------------------------------------------------------
def test_hierarchy():
    for cls in (DomainError, ValidationError, ConflictError, IntegrationError, InfrastructureError):
        assert issubclass(cls, AppError)
    assert issubclass(ValidationError, ValueError)


@pytest.mark.parametrize(
    "exc,code,status,retryable",
    [
        (InsufficientStock(1, 2, None, 5, 10), "STOCK_INSUFFICIENT", 409, False),
        (UomMismatch(1, "EA", "KG"), "STOCK_UOM_MISMATCH", 422, False),
        (IdempotencyConflict("c"), "IDEMPOTENCY_CONFLICT", 409, False),
        (PostingConflict("x"), "POSTING_CONFLICT", 409, True),
        (ValidationError(), "VALIDATION_ERROR", 422, False),
        (ConflictError(), "CONFLICT", 409, False),
        (IntegrationError(), "INTEGRATION_ERROR", 502, True),
        (InfrastructureError(), "INFRASTRUCTURE_ERROR", 503, True),
    ],
)
def test_codes_status_and_retryability(exc, code, status, retryable):
    assert exc.code == code
    assert exc.http_status == status
    assert exc.retryable is retryable


def test_domain_error_semantics_are_preserved():
    err = InsufficientStock(3, 4, "B1", 7, 9)
    assert (err.location_id, err.product_id, err.batch) == (3, 4, "B1")
    assert (err.on_hand, err.wanted) == (7, 9)
    assert issubclass(InsufficientStock, DomainError)

    uom = UomMismatch(5, "EA", "KG")
    assert (uom.product_id, uom.expected, uom.got) == (5, "EA", "KG")

    assert IdempotencyConflict("c").command_ref == "c"


def test_domain_errors_are_still_valueerrors_where_expected():
    # P0003.1 tests rely on ``except ValueError`` around uom validation.
    with pytest.raises(ValueError):
        raise UomMismatch(1, "EA", "KG")


# --- HTTP mapping ---------------------------------------------------------
@pytest.mark.parametrize(
    "path,status,code",
    [
        ("/insufficient", 409, "STOCK_INSUFFICIENT"),
        ("/validation", 422, "VALIDATION_ERROR"),
        ("/conflict", 409, "IDEMPOTENCY_CONFLICT"),
        ("/posting-conflict", 409, "POSTING_CONFLICT"),
        ("/integration", 502, "INTEGRATION_ERROR"),
        ("/infra", 503, "INFRASTRUCTURE_ERROR"),
        ("/boom", 500, "INTERNAL_ERROR"),
    ],
)
def test_http_status_and_payload(client, path, status, code):
    resp = client.get(path)
    assert resp.status_code == status
    body = resp.json()
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["retryable"], bool)
    assert body["error"]["message"]


def test_validation_details_are_returned(client):
    body = client.get("/validation").json()
    assert body["error"]["details"] == {"field": "qty"}


def test_unhandled_exception_does_not_leak_internals(client):
    resp = client.get("/boom")
    body = resp.json()
    assert resp.status_code == 500
    serialised = json.dumps(body)
    assert "supersecret" not in serialised
    assert "SELECT" not in serialised
    assert "secret_table" not in serialised
    assert "Traceback" not in serialised
    # A trace id is returned so the client can reference the log line.
    assert body["error"]["trace_id"]


def test_sqlalchemy_error_does_not_leak_dsn(client):
    resp = client.get("/sqlalchemy")
    serialised = json.dumps(resp.json())
    assert "supersecret" not in serialised
    assert "Traceback" not in serialised


def test_error_response_carries_trace_and_request_ids(client):
    resp = client.get("/insufficient", headers={"X-Trace-ID": "trace-err-000001"})
    assert resp.headers["x-trace-id"] == "trace-err-000001"
    assert resp.headers["x-request-id"]


# --- logging correlation --------------------------------------------------
def test_error_log_is_correlated_and_redacted():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app(), raise_server_exceptions=False) as local:
            local.get("/boom", headers={"X-Trace-ID": "trace-boom-000001"})
    finally:
        reset_logging()

    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    unhandled = [r for r in records if r["event"] == "unhandled_exception"]
    assert unhandled, records
    entry = unhandled[0]
    assert entry["trace_id"] == "trace-boom-000001"
    assert entry["exception_type"] == "RuntimeError"
    assert entry["component"] == "http"
    blob = json.dumps(entry)
    # The credentials must never appear, whether redacted or truncated away.
    assert "supersecret" not in blob
    assert "postgresql+psycopg://wms:" not in blob
    # Redaction marking itself is covered in tests/test_logging.py; here we
    # only require that the traceback is present but bounded.
    assert len(entry["traceback"]) <= 4200


def test_app_error_is_logged_with_error_code():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app(), raise_server_exceptions=False) as local:
            local.get("/insufficient", headers={"X-Trace-ID": "trace-insuf-00001"})
    finally:
        reset_logging()

    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    app_errors = [r for r in records if r["event"] == "app_error"]
    assert app_errors
    entry = app_errors[0]
    assert entry["error_code"] == "STOCK_INSUFFICIENT"
    assert entry["trace_id"] == "trace-insuf-00001"


def test_errors_are_not_silently_swallowed():
    """An AppError must produce a log record, not just an HTTP response."""
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"),
        stream=stream,
        force=True,
    )
    try:
        with TestClient(build_app(), raise_server_exceptions=False) as local:
            local.get("/infra")
    finally:
        reset_logging()
    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    assert any(r["event"] == "app_error" for r in records)
