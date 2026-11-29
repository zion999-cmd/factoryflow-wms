"""Structured logging tests (P0003.2 §二 / §8).

Verifies a stable JSON Lines shape, UTC ISO-8601 timestamps, correlation field
injection, exception fields, and that credentials never reach the log.
"""

from __future__ import annotations

import io
import json

import pytest

from factoryflow.config import Environment, Settings
from factoryflow.observability import logging as obs_logging
from factoryflow.observability.context import reset_context, start_request
from factoryflow.observability.logging import (
    configure_logging,
    get_logger,
    reset_logging,
    utc_now_iso,
)

REQUIRED_FIELDS = {
    "timestamp",
    "level",
    "service",
    "environment",
    "component",
    "event",
    "message",
}


@pytest.fixture()
def log_stream():
    stream = io.StringIO()
    config = Settings(
        environment=Environment.TEST, log_level="DEBUG", log_format="json"
    )
    reset_logging()
    configure_logging(config, stream=stream, force=True)
    try:
        yield stream
    finally:
        reset_logging()


def records(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


def test_json_log_has_stable_required_fields(log_stream):
    log = get_logger("unit")
    log.info("something_happened", "hello")
    (record,) = records(log_stream)
    assert REQUIRED_FIELDS <= set(record)
    assert record["level"] == "INFO"
    assert record["component"] == "unit"
    assert record["event"] == "something_happened"
    assert record["message"] == "hello"
    assert record["service"] == "factoryflow-wms"
    assert record["environment"] == "test"


def test_all_levels_are_accepted(log_stream):
    log = get_logger("unit")
    log.debug("d")
    log.info("i")
    log.warning("w")
    log.error("e")
    log.critical("c")
    levels = [r["level"] for r in records(log_stream)]
    assert levels == ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def test_timestamp_is_utc_iso8601_with_offset(log_stream):
    get_logger("unit").info("t")
    stamp = records(log_stream)[0]["timestamp"]
    assert stamp.endswith("+00:00"), stamp
    assert "T" in stamp
    # parseable and timezone aware
    from datetime import datetime

    parsed = datetime.fromisoformat(stamp)
    assert parsed.utcoffset() is not None
    assert parsed.utcoffset().total_seconds() == 0


def test_utc_now_iso_is_utc():
    assert utc_now_iso().endswith("+00:00")


def test_context_fields_are_injected(log_stream):
    token = start_request(
        trace_id="trace-abcdef12",
        request_id="req-abcdef12",
        correlation_id="corr-abcdef12",
    )
    try:
        get_logger("unit").info("with_ctx", "msg")
    finally:
        reset_context(token)

    record = records(log_stream)[0]
    assert record["trace_id"] == "trace-abcdef12"
    assert record["request_id"] == "req-abcdef12"
    assert record["correlation_id"] == "corr-abcdef12"


def test_optional_business_fields_are_included(log_stream):
    get_logger("unit").info(
        "posting",
        "posted",
        command_ref="cmd-1",
        warehouse_id="1",
        location_id="2",
        duration_ms=12.5,
        error_code=None,
    )
    record = records(log_stream)[0]
    assert record["command_ref"] == "cmd-1"
    assert record["warehouse_id"] == "1"
    assert record["location_id"] == "2"
    assert record["duration_ms"] == 12.5
    # None values are omitted rather than serialised
    assert "error_code" not in record


def test_exception_fields_are_safe_and_redacted(log_stream):
    log = get_logger("unit")
    try:
        raise RuntimeError(
            "connect failed postgresql://user:supersecret@db:5432/wms password=hunter2"
        )
    except RuntimeError:
        log.exception("boom", "operation failed")

    record = records(log_stream)[0]
    assert record["exception_type"] == "RuntimeError"
    assert "traceback" in record
    blob = json.dumps(record)
    assert "supersecret" not in blob
    assert "hunter2" not in blob
    assert "[REDACTED]" in blob


def test_traceback_is_truncated(log_stream):
    log = get_logger("unit")
    try:
        raise RuntimeError("x" * 10000)
    except RuntimeError:
        log.exception("boom")
    record = records(log_stream)[0]
    assert len(record["traceback"]) <= 4200


def test_sensitive_fields_are_redacted(log_stream):
    get_logger("unit").info(
        "auth",
        "checking credentials",
        authorization="Bearer abcdef123456",
        password="hunter2",
        token="tok_123456789",
    )
    blob = log_stream.getvalue()
    for secret in ("abcdef123456", "hunter2", "tok_123456789"):
        assert secret not in blob
    assert "[REDACTED]" in blob


def test_database_url_credentials_are_redacted(log_stream):
    get_logger("unit").info(
        "db",
        "connecting",
        # not a known optional field, so it lands in the message/details path
        database_url="postgresql+psycopg://wms:topsecret@localhost:5433/wms",
    )
    blob = log_stream.getvalue()
    assert "topsecret" not in blob


def test_arbitrary_objects_are_not_serialised(log_stream):
    class Weird:
        def __repr__(self):
            return "<Weird with secret>"

    get_logger("unit").info("obj", "payload", task_id=Weird())
    record = records(log_stream)[0]
    # Non-scalar extra is stringified by the log record, never object-serialised.
    assert "Weird" in json.dumps(record) or record["task_id"] == "[REDACTED]"
    assert "secret" not in json.dumps(record)


def test_configure_logging_is_idempotent():
    reset_logging()
    config = Settings(environment=Environment.TEST, log_format="json")
    first = configure_logging(config, stream=io.StringIO())
    second = configure_logging(config, stream=io.StringIO())
    marked = [
        h for h in second.handlers if getattr(h, "_factoryflow_json_handler", False)
    ]
    assert first is second
    assert len(marked) == 1
    reset_logging()


def test_module_never_configures_root_logger(log_stream):
    import logging

    root = logging.getLogger()
    before = list(root.handlers)
    get_logger("unit").info("noop")
    assert list(root.handlers) == before


def test_text_format_is_available():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.DEVELOPMENT, log_format="text"),
        stream=stream,
        force=True,
    )
    try:
        get_logger("unit").info("plain_event", "hello text")
    finally:
        reset_logging()
    line = stream.getvalue().strip()
    assert "plain_event" in line
    assert "hello text" in line
    assert not line.startswith("{")


def test_unknown_extra_does_not_break_record_shape(log_stream):
    get_logger("unit").info("evt", "msg", unexpected_field="value")
    record = records(log_stream)[0]
    assert REQUIRED_FIELDS <= set(record)


# --- R01 (P0003.2.1): text format must apply the same redaction rules --------
@pytest.fixture()
def text_stream():
    stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.DEVELOPMENT, log_level="DEBUG", log_format="text"),
        stream=stream,
        force=True,
    )
    try:
        yield stream
    finally:
        reset_logging()


def test_text_log_redacts_database_password_in_message(text_stream):
    get_logger("unit").info(
        "db",
        "connecting to postgresql+psycopg://wms:topsecret@db:5432/wms failed",
    )
    blob = text_stream.getvalue()
    assert "topsecret" not in blob
    assert "[REDACTED]" in blob


def test_text_log_redacts_token_and_authorization_fields(text_stream):
    get_logger("unit").info(
        "auth",
        "checking credentials",
        authorization="Bearer abcdef123456",
        token="tok_987654321",
        password="hunter2",
    )
    blob = text_stream.getvalue()
    for secret in ("abcdef123456", "tok_987654321", "hunter2"):
        assert secret not in blob, secret
    assert "[REDACTED]" in blob


def test_text_log_redacts_inline_secret_fragments(text_stream):
    get_logger("unit").info("login", "login failed password=hunter2 token=abc123xyz")
    blob = text_stream.getvalue()
    assert "hunter2" not in blob
    assert "abc123xyz" not in blob


def test_text_log_redacts_structured_details(text_stream):
    get_logger("unit").info(
        "cfg",
        "loaded",
        database_url="postgresql+psycopg://u:secretpw@h/db",
        appkey="my-app-key-value",
    )
    blob = text_stream.getvalue()
    assert "secretpw" not in blob
    assert "my-app-key-value" not in blob


def test_text_log_redacts_traceback(text_stream):
    log = get_logger("unit")
    try:
        raise RuntimeError("boom postgresql://u:secretpw@h/db password=hunter2")
    except RuntimeError:
        log.exception("failure", "operation failed")
    blob = text_stream.getvalue()
    assert "secretpw" not in blob
    assert "hunter2" not in blob
    assert "RuntimeError" in blob


def test_text_and_json_redact_the_same_secrets():
    """Both formatters must hide the identical set of credentials."""
    secrets = ("topsecret", "hunter2", "abcdef123456")

    json_stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG", log_format="json"),
        stream=json_stream,
        force=True,
    )
    try:
        get_logger("unit").info(
            "same",
            "dsn postgresql://u:topsecret@h/db password=hunter2",
            authorization="Bearer abcdef123456",
        )
    finally:
        reset_logging()

    text_stream = io.StringIO()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG", log_format="text"),
        stream=text_stream,
        force=True,
    )
    try:
        get_logger("unit").info(
            "same",
            "dsn postgresql://u:topsecret@h/db password=hunter2",
            authorization="Bearer abcdef123456",
        )
    finally:
        reset_logging()

    for secret in secrets:
        assert secret not in json_stream.getvalue(), f"json leaked {secret}"
        assert secret not in text_stream.getvalue(), f"text leaked {secret}"


def test_text_details_are_length_capped(text_stream):
    get_logger("unit").info("big", "msg", note="x" * 5000)
    line = text_stream.getvalue()
    assert len(line) < 2000
    assert "…" in line


# --- P0003.2.3 item A: one redaction path for every serialisation point ----
SQL_WITH_SECRET = (
    "SELECT * FROM stock_ledger WHERE pwd = 'hunter2' AND owner = 'acme' AND id = 42"
)


def test_json_traceback_redacts_sql_literals(log_stream):
    """A normal (non-AppError) exception traceback must lose SQL literals."""
    log = get_logger("unit")
    try:
        raise RuntimeError(f"query failed: {SQL_WITH_SECRET}")
    except RuntimeError:
        log.exception("boom", "operation failed")

    record = records(log_stream)[0]
    blob = json.dumps(record)
    assert "hunter2" not in blob
    assert "acme" not in blob
    # statement shape is kept so the log stays actionable
    assert "SELECT * FROM stock_ledger" in blob
    assert "[REDACTED]" in blob


def test_text_traceback_redacts_sql_literals(text_stream):
    log = get_logger("unit")
    try:
        raise RuntimeError(f"query failed: {SQL_WITH_SECRET}")
    except RuntimeError:
        log.exception("boom", "operation failed")

    blob = text_stream.getvalue()
    assert "hunter2" not in blob
    assert "acme" not in blob
    assert "SELECT * FROM stock_ledger" in blob


def test_json_structured_fields_redact_sql_literals(log_stream):
    get_logger("unit").info(
        "db",
        "statement failed",
        statement=SQL_WITH_SECRET,
        note=f"context: {SQL_WITH_SECRET}",
    )
    record = records(log_stream)[0]
    blob = json.dumps(record)
    assert "hunter2" not in blob
    assert "acme" not in blob
    assert "[REDACTED]" in blob


def test_text_structured_fields_redact_sql_literals(text_stream):
    get_logger("unit").info(
        "db", "statement failed", statement=SQL_WITH_SECRET
    )
    blob = text_stream.getvalue()
    assert "hunter2" not in blob
    assert "acme" not in blob
    assert "[REDACTED]" in blob


def test_optional_field_with_sql_is_redacted(log_stream):
    get_logger("unit").info(
        "db", "failed", command_ref=f"cmd {SQL_WITH_SECRET}"
    )
    blob = json_stream_value(log_stream)
    assert "hunter2" not in blob
    assert "[REDACTED]" in blob


def json_stream_value(stream: io.StringIO) -> str:
    return stream.getvalue()


def test_json_and_text_redact_sql_the_same_way():
    """Both formatters must hide the same SQL literals."""
    json_stream = io.StringIO()
    reset_logging()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG", log_format="json"),
        stream=json_stream,
        force=True,
    )
    try:
        try:
            raise RuntimeError(SQL_WITH_SECRET)
        except RuntimeError:
            get_logger("unit").exception("boom", "failed")
    finally:
        reset_logging()

    text_stream = io.StringIO()
    configure_logging(
        Settings(environment=Environment.TEST, log_level="DEBUG", log_format="text"),
        stream=text_stream,
        force=True,
    )
    try:
        try:
            raise RuntimeError(SQL_WITH_SECRET)
        except RuntimeError:
            get_logger("unit").exception("boom", "failed")
    finally:
        reset_logging()

    for leak in ("hunter2", "acme"):
        assert leak not in json_stream.getvalue(), f"json leaked {leak}"
        assert leak not in text_stream.getvalue(), f"text leaked {leak}"


@pytest.mark.parametrize(
    "prose",
    [
        "posted 10 EA with batch B1",
        "update the record 3 times",
        "moved 25 units from A to B",
        "relation stock_ledger does not exist",
    ],
)
def test_ordinary_prose_is_not_mangled_by_sql_redaction(log_stream, prose):
    """The SQL detector must not fire on normal log sentences."""
    get_logger("unit").info("task", prose)
    assert records(log_stream)[0]["message"] == prose


def test_traceback_line_numbers_are_preserved(log_stream):
    """SQL redaction is line-scoped: frame line numbers must survive."""
    log = get_logger("unit")
    try:
        raise RuntimeError(f"query failed: {SQL_WITH_SECRET}")
    except RuntimeError:
        log.exception("boom", "failed")

    record = records(log_stream)[0]
    tb = record["traceback"]
    assert "line " in tb
    assert "line [REDACTED]" not in tb, "traceback frame line numbers must not be redacted"
    assert "hunter2" not in tb
