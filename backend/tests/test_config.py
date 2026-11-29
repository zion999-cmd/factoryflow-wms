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
