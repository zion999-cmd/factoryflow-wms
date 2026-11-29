"""Configuration and secret-governance tests (P0003.2 §五 / §8).

Covers: environment separation, startup validation, refusal of the development
database default in production, and redaction of every credential-bearing
field.
"""

from __future__ import annotations

import pytest

from factoryflow.config import (
    DEV_DATABASE_URL,
    ConfigError,
    Environment,
    Settings,
    load_settings,
)
from factoryflow.observability.redaction import (
    REDACTED,
    is_sensitive_key,
    redact_text,
    sanitize,
)


# --- environment separation ----------------------------------------------
def test_defaults_are_development():
    s = Settings()
    assert s.environment is Environment.DEVELOPMENT
    assert not s.is_production


@pytest.mark.parametrize("env", ["development", "test", "production"])
def test_environments_are_recognised(env):
    assert Settings(environment=env).environment.value == env


def test_invalid_environment_is_rejected():
    with pytest.raises(Exception):
        Settings(environment="staging-ish")


# --- startup validation ---------------------------------------------------
def test_development_startup_is_valid():
    Settings(environment=Environment.DEVELOPMENT).validate_for_startup()


def test_test_environment_startup_is_valid():
    Settings(environment=Environment.TEST).validate_for_startup()


def test_invalid_log_level_is_rejected():
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        Settings(log_level="LOUD").validate_for_startup()


def test_invalid_log_format_is_rejected():
    with pytest.raises(ConfigError, match="LOG_FORMAT"):
        Settings(log_format="xml").validate_for_startup()


def test_missing_database_url_is_rejected():
    with pytest.raises(ConfigError, match="DATABASE_URL"):
        Settings(database_url="").validate_for_startup()


def test_production_refuses_development_database_default():
    """The core rule: production must not silently use the dev default."""
    s = Settings(environment=Environment.PRODUCTION, database_url=DEV_DATABASE_URL)
    with pytest.raises(ConfigError, match="development database default"):
        s.validate_for_startup()


def test_production_requires_explicit_database_url():
    s = Settings(
        environment=Environment.PRODUCTION,
        database_url="postgresql+psycopg://wms@prod-db:5432/wms",
    )
    s.validate_for_startup()  # explicit URL is accepted


def test_production_requires_json_logging():
    s = Settings(
        environment=Environment.PRODUCTION,
        database_url="postgresql+psycopg://wms@prod-db:5432/wms",
        log_format="text",
    )
    with pytest.raises(ConfigError, match="json"):
        s.validate_for_startup()


def test_load_settings_supports_overrides():
    s = load_settings(environment=Environment.TEST, log_level="DEBUG")
    assert s.environment is Environment.TEST
    assert s.log_level == "DEBUG"


# --- redaction rules ------------------------------------------------------
@pytest.mark.parametrize(
    "key",
    [
        "authorization",
        "Authorization",
        "Cookie",
        "set-cookie",
        "password",
        "passwd",
        "secret",
        "client_secret",
        "app_secret",
        "appkey",
        "app_key",
        "X-lr-appkey",
        "token",
        "access_token",
        "api_key",
        "apikey",
        "database_url",
        "dsn",
    ],
)
def test_sensitive_keys_are_detected(key):
    assert is_sensitive_key(key) is True


@pytest.mark.parametrize("key", ["trace_id", "location_id", "quantity", "action"])
def test_benign_keys_are_not_redacted(key):
    assert is_sensitive_key(key) is False


def test_sanitize_redacts_nested_secrets():
    payload = {
        "trace_id": "trace-0123456789",
        "headers": {"Authorization": "Bearer abc123", "Accept": "application/json"},
        "connection": {"password": "hunter2", "dsn": "postgres://u:p@h/db"},
        "items": [{"token": "tok_1"}, {"quantity": 5}],
    }
    clean = sanitize(payload)
    assert clean["trace_id"] == "trace-0123456789"
    assert clean["headers"]["Authorization"] == REDACTED
    assert clean["headers"]["Accept"] == "application/json"
    assert clean["connection"]["password"] == REDACTED
    assert clean["connection"]["dsn"] == REDACTED
    assert clean["items"][0]["token"] == REDACTED
    assert clean["items"][1]["quantity"] == 5


def test_sensitive_container_key_redacts_whole_subtree():
    """A key like "credentials" hides everything under it."""
    clean = sanitize({"credentials": {"user": "wms", "password": "hunter2"}})
    assert clean["credentials"] == REDACTED


def test_sanitize_redacts_credentials_inside_urls():
    clean = sanitize(
        {"detail": "connect postgresql+psycopg://wms:topsecret@db:5432/wms failed"}
    )
    assert "topsecret" not in clean["detail"]
    assert REDACTED in clean["detail"]


def test_sanitize_redacts_inline_password_fragments():
    assert "hunter2" not in redact_text("login password=hunter2 failed")
    assert "hunter2" not in redact_text("pwd: hunter2")


def test_sanitize_replaces_arbitrary_objects():
    class Conn:
        def __repr__(self):
            return "<Connection postgres://u:secret@h>"

    clean = sanitize({"conn": Conn()})
    assert clean["conn"] == "<Conn>"


def test_sanitize_is_depth_limited():
    deep: dict = {}
    cursor = deep
    for _ in range(10):
        cursor["next"] = {}
        cursor = cursor["next"]
    assert "TRUNCATED" in str(sanitize(deep))


def test_sanitize_caps_string_length():
    out = sanitize({"note": "x" * 1000})
    assert len(out["note"]) < 600
    assert "truncated" in out["note"]


# --- R03 (P0003.2.1): correlation trust policy -----------------------------
def test_no_trusted_correlation_sources_by_default():
    s = Settings()
    assert s.trusted_correlation_sources == set()
    assert s.trusted_correlation_token == ""
    assert s.is_trusted_correlation_source("10.0.0.9") is False
    assert s.is_trusted_correlation_source(None) is False


def test_trusted_source_by_address():
    s = Settings(trusted_correlation_sources={"10.0.0.5", "gateway"})
    assert s.is_trusted_correlation_source("10.0.0.5") is True
    assert s.is_trusted_correlation_source("gateway") is True
    assert s.is_trusted_correlation_source("10.0.0.6") is False


def test_trusted_source_by_shared_token():
    s = Settings(
        trusted_correlation_header="x-ffwms-trusted-source",
        trusted_correlation_token="token-abc",
    )
    headers = {"x-ffwms-trusted-source": "token-abc"}
    assert s.is_trusted_correlation_source("203.0.113.9", headers) is True
    assert (
        s.is_trusted_correlation_source(
            "203.0.113.9", {"x-ffwms-trusted-source": "wrong"}
        )
        is False
    )
    assert s.is_trusted_correlation_source("203.0.113.9", {}) is False


def test_trace_id_trust_is_configured_separately():
    s = Settings()
    assert s.trust_inbound_trace_id is True
    assert Settings(trust_inbound_trace_id=False).trust_inbound_trace_id is False


def test_correlation_trust_does_not_affect_startup_validation():
    s = Settings(
        environment=Environment.PRODUCTION,
        database_url="postgresql+psycopg://wms@prod-db:5432/wms",
        trusted_correlation_sources={"gateway"},
    )
    s.validate_for_startup()  # trust configuration is not a startup blocker


# --- P0003.2.2 item 3: trusted-source env parsing --------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("127.0.0.1,gateway", {"127.0.0.1", "gateway"}),
        ("a, b , c ,,", {"a", "b", "c"}),
        ("single", {"single"}),
        ("", set()),
        ('["10.0.0.5", "gw"]', {"10.0.0.5", "gw"}),
        ("a b", {"a", "b"}),
        ("a;b", {"a", "b"}),
    ],
)
def test_parse_str_set_accepts_documented_forms(raw, expected):
    from factoryflow.config import parse_str_set

    assert parse_str_set(raw) == expected


def test_parse_str_set_rejects_invalid_json():
    from factoryflow.config import parse_str_set

    with pytest.raises(ValueError, match="invalid JSON"):
        parse_str_set("[not, json")
    with pytest.raises(ValueError, match="expected a JSON list"):
        parse_str_set('{"a": 1}')


def test_trusted_correlation_sources_from_real_env(monkeypatch):
    """The documented comma-separated env form must actually load."""
    monkeypatch.setenv("FFWMS_TRUSTED_CORRELATION_SOURCES", "127.0.0.1,gateway")
    s = Settings()
    assert s.trusted_correlation_sources == {"127.0.0.1", "gateway"}
    assert s.is_trusted_correlation_source("gateway") is True
    assert s.is_trusted_correlation_source("203.0.113.7") is False


def test_trusted_correlation_sources_from_env_json(monkeypatch):
    monkeypatch.setenv("FFWMS_TRUSTED_CORRELATION_SOURCES", '["10.0.0.5", "gw"]')
    assert Settings().trusted_correlation_sources == {"10.0.0.5", "gw"}


def test_trusted_correlation_sources_env_empty(monkeypatch):
    monkeypatch.setenv("FFWMS_TRUSTED_CORRELATION_SOURCES", "")
    assert Settings().trusted_correlation_sources == set()


def test_trusted_trace_sources_from_real_env(monkeypatch):
    monkeypatch.setenv("FFWMS_TRUSTED_TRACE_SOURCES", "proxy-1,proxy-2")
    s = Settings()
    assert s.trusted_trace_sources == {"proxy-1", "proxy-2"}
    assert s.is_trusted_trace_source("proxy-1") is True
    assert s.is_trusted_trace_source("evil-client") is False


def test_trusted_trace_sources_unset_keeps_format_only_behaviour():
    s = Settings()
    assert s.trusted_trace_sources is None
    assert s.is_trusted_trace_source("any-client") is True
    assert Settings(trust_inbound_trace_id=False).is_trusted_trace_source("x") is False


def test_both_source_sets_load_together_from_env(monkeypatch):
    monkeypatch.setenv("FFWMS_TRUSTED_CORRELATION_SOURCES", "gw")
    monkeypatch.setenv("FFWMS_TRUSTED_TRACE_SOURCES", "gw")
    s = Settings()
    assert s.is_trusted_correlation_source("gw") is True
    assert s.is_trusted_trace_source("gw") is True


def test_mutable_default_is_not_shared_between_instances():
    a = Settings()
    b = Settings()
    a.trusted_correlation_sources.add("x")
    assert "x" not in b.trusted_correlation_sources
