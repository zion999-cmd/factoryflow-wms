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


# --- R02 (P0003.2.1): internal detail must never reach the client -----------
def build_leaky_app() -> FastAPI:
    """A developer careless enough to pass raw internals everywhere."""
    app = FastAPI()
    install_observability(app)

    @app.get("/leaky-infra")
    def leaky_infra() -> dict:
        raise InfrastructureError(
            "psycopg error: SELECT * FROM secret_table failed "
            f"on {SECRET_DSN}"
        )

    @app.get("/leaky-infra-details")
    def leaky_infra_details() -> dict:
        raise InfrastructureError(
            "db down",
            details={"sql": "SELECT * FROM secret_table", "dsn": SECRET_DSN},
        )

    @app.get("/leaky-integration")
    def leaky_integration() -> dict:
        raise IntegrationError(
            'rcs said 401: Authorization: Bearer abcdef123456 for appkey=my-key'
        )

    @app.get("/leaky-validation")
    def leaky_validation() -> dict:
        raise ValidationError("bad token=abcdef123456 in request")

    return app


@pytest.fixture()
def leaky_client():
    with TestClient(build_leaky_app(), raise_server_exceptions=False) as c:
        yield c


def test_infrastructure_message_is_curated_not_passed_through(leaky_client):
    body = leaky_client.get("/leaky-infra").json()
    blob = json.dumps(body)
    assert body["error"]["message"] == "dependency unavailable"
    for leak in ("secret_table", "SELECT", "supersecret", "psycopg"):
        assert leak not in blob, leak


def test_infrastructure_details_are_not_exposed(leaky_client):
    body = leaky_client.get("/leaky-infra-details").json()
    blob = json.dumps(body)
    assert "details" not in body["error"]
    assert "secret_table" not in blob
    assert "supersecret" not in blob


def test_integration_message_is_curated(leaky_client):
    body = leaky_client.get("/leaky-integration").json()
    blob = json.dumps(body)
    assert body["error"]["message"] == "external integration failed"
    for leak in ("abcdef123456", "my-key", "appkey"):
        assert leak not in blob, leak


def test_domain_message_is_redacted_but_kept(leaky_client):
    body = leaky_client.get("/leaky-validation").json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    # The curated part survives so the client can act on it...
    assert "bad" in body["error"]["message"]
    # ...but the credential does not.
    assert "abcdef123456" not in json.dumps(body)


def test_public_contract_is_unchanged(leaky_client):
    """Codes, HTTP statuses and retryable flags must keep their values."""
    inf = leaky_client.get("/leaky-infra")
    assert inf.status_code == 503
    assert inf.json()["error"]["code"] == "INFRASTRUCTURE_ERROR"
    assert inf.json()["error"]["retryable"] is True

    val = leaky_client.get("/leaky-validation")
    assert val.status_code == 422
    assert val.json()["error"]["code"] == "VALIDATION_ERROR"
    assert val.json()["error"]["retryable"] is False

    integ = leaky_client.get("/leaky-integration")
    assert integ.status_code == 502
    assert integ.json()["error"]["code"] == "INTEGRATION_ERROR"
    assert integ.json()["error"]["retryable"] is True


def test_internal_diagnostics_are_kept_for_logs():
    exc = InfrastructureError(
        "psycopg: SELECT * FROM secret_table", internal="psycopg: relation missing"
    )
    assert exc.message == "dependency unavailable"
    assert exc.internal_message == "psycopg: relation missing"
    context = exc.log_context()
    assert context["error_code"] == "INFRASTRUCTURE_ERROR"
    assert "relation missing" in context["internal_message"]
    # and the payload never includes them
    assert "relation missing" not in json.dumps(exc.to_payload())


def test_internal_details_are_redacted_in_log_context():
    exc = InfrastructureError("boom", details={"dsn": SECRET_DSN, "table": "t"})
    context = exc.log_context()
    rendered = json.dumps(context)
    assert "supersecret" not in rendered
    assert context["internal_details"]["table"] == "t"


def test_domain_error_details_stay_available():
    exc = InsufficientStock(1, 2, "B1", 5, 10)
    payload = exc.to_payload()["error"]
    assert payload["code"] == "STOCK_INSUFFICIENT"
    assert payload["details"]["on_hand"] == "5"


def test_internal_diagnostics_appear_in_the_error_log():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"), stream=stream, force=True
    )
    try:
        with TestClient(build_leaky_app(), raise_server_exceptions=False) as local:
            local.get("/leaky-infra")
    finally:
        reset_logging()

    records = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    app_errors = [r for r in records if r["event"] == "app_error"]
    assert app_errors
    entry = app_errors[0]
    rendered = json.dumps(entry)
    # public message in the log, internals kept but redacted
    assert "dependency unavailable" in entry["message"]
    assert "supersecret" not in rendered


# --- P0003.2.2 item 1: the AppError base class is default-safe --------------
def test_app_error_base_class_is_default_safe():
    exc = AppError(f"driver failed on {SECRET_DSN}; SELECT * FROM secret_table")
    payload = exc.to_payload()["error"]

    assert payload["code"] == "INTERNAL_ERROR"
    assert payload["message"] == "internal error"
    assert payload["retryable"] is False
    assert "details" not in payload

    blob = json.dumps(payload)
    for leak in ("supersecret", "SELECT", "secret_table", "postgresql"):
        assert leak not in blob, leak


def test_app_error_base_status_is_500_and_payload_safe():
    resp_holder = {}

    app = FastAPI()
    install_observability(app)

    @app.get("/bare")
    def bare() -> dict:
        raise AppError(f"boom {SECRET_DSN}")

    with TestClient(app, raise_server_exceptions=False) as local:
        resp = local.get("/bare")
    resp_holder["resp"] = resp

    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert body["error"]["message"] == "internal error"
    assert "supersecret" not in json.dumps(body)


def test_app_error_base_keeps_internal_diagnostics_for_logs():
    exc = AppError(
        "public-safe placeholder",
        internal=f"raw: SELECT * FROM t WHERE pw = 'hunter2'",
        details={"sql": "SELECT * FROM t WHERE pw = 'hunter2'"},
    )
    payload = json.dumps(exc.to_payload())
    # base class never exposes details, even when provided
    assert "SELECT" not in payload

    context = exc.log_context()
    # statement shape kept, literals redacted
    assert "SELECT * FROM t" in context["internal_message"]
    assert "hunter2" not in json.dumps(context)
    assert "[REDACTED]" in json.dumps(context)


def test_subclasses_opt_into_exposure_explicitly():
    assert AppError.expose_message is False
    assert AppError.expose_details is False
    assert DomainError.expose_message is True
    assert ValidationError.expose_message is True
    assert ConflictError.expose_message is True
    assert IntegrationError.expose_message is False
    assert InfrastructureError.expose_message is False


# --- P0003.2.2 item 2: SQL in logs vs responses ----------------------------
def test_sql_literals_are_redacted_in_internal_logs():
    exc = InfrastructureError(
        "db error",
        internal="psycopg: SELECT * FROM stock_ledger WHERE pwd = 'hunter2' AND id = 42",
    )
    context = exc.log_context()
    rendered = json.dumps(context)
    assert "hunter2" not in rendered
    assert "[REDACTED]" in rendered
    # the statement shape stays so the log is actionable
    assert "SELECT * FROM stock_ledger" in rendered


def test_sql_literals_are_redacted_in_internal_details():
    exc = InfrastructureError(
        "db error",
        details={"sql": "UPDATE t SET token = 'abc123' WHERE id = 9"},
    )
    context = exc.log_context()
    rendered = json.dumps(context["internal_details"])
    assert "abc123" not in rendered
    assert "[REDACTED]" in rendered


def test_sql_is_never_returned_to_a_client():
    app = FastAPI()
    install_observability(app)

    @app.get("/sql")
    def sql() -> dict:
        raise InfrastructureError(
            "SELECT * FROM stock_ledger WHERE pwd = 'hunter2'",
            details={"sql": "SELECT * FROM stock_ledger"},
        )

    with TestClient(app, raise_server_exceptions=False) as local:
        body = local.get("/sql").json()
    rendered = json.dumps(body)
    assert "SELECT" not in rendered
    assert "stock_ledger" not in rendered
    assert "hunter2" not in rendered


def test_non_sql_internal_message_is_untouched():
    exc = InfrastructureError("x", internal="connection refused (timeout=5s)")
    assert exc.log_context()["internal_message"] == "connection refused (timeout=5s)"


# --- P0003.2.3 item A: AppError internal diagnostics keep the same SQL rule --
def test_app_error_internal_message_sql_literals_are_redacted():
    exc = InfrastructureError(
        "db down",
        internal=(
            "psycopg: SELECT * FROM stock_ledger WHERE pwd = 'hunter2' "
            "AND owner = 'acme' AND id = 42"
        ),
    )
    rendered = json.dumps(exc.log_context())
    assert "hunter2" not in rendered
    assert "acme" not in rendered
    assert "SELECT * FROM stock_ledger" in rendered
    assert "[REDACTED]" in rendered


def test_app_error_internal_details_sql_literals_are_redacted():
    exc = InfrastructureError(
        "db down",
        details={
            "sql": "UPDATE stock_balance SET qty = 99 WHERE batch = 'B1'",
            "nested": {"inner": "SELECT * FROM t WHERE code = 'secret-code'"},
        },
    )
    rendered = json.dumps(exc.log_context())
    assert "secret-code" not in rendered
    assert "99" not in rendered
    assert "[REDACTED]" in rendered


def test_app_error_public_payload_has_no_sql_at_all():
    exc = InfrastructureError(
        "db down",
        internal="SELECT * FROM stock_ledger",
        details={"sql": "SELECT * FROM stock_ledger"},
    )
    rendered = json.dumps(exc.to_payload())
    assert "SELECT" not in rendered
    assert "stock_ledger" not in rendered


def test_app_error_log_record_sql_is_redacted_end_to_end():
    """The emitted log line (not just log_context) must be clean."""
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG"), stream=stream, force=True
    )
    try:
        with TestClient(build_leaky_app(), raise_server_exceptions=False) as local:
            local.get("/leaky-infra")
    finally:
        reset_logging()

    entries = [json.loads(l) for l in stream.getvalue().splitlines() if l.strip()]
    rendered = json.dumps(entries)
    assert "hunter2" not in rendered
    assert "supersecret" not in rendered
