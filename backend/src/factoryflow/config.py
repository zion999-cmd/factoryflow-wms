"""Unified configuration with environment separation and startup validation.

Credentials come from the environment (``FFWMS_`` prefix) and are never
committed. Production must never silently fall back to a development default.
"""

from __future__ import annotations

import json
import os
import secrets
from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# The development default is deliberately obvious; production refuses it.
DEV_DATABASE_URL = "postgresql+psycopg://ff_dev@127.0.0.1:55680/factoryflow_dev"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class ConfigError(RuntimeError):
    """Raised when the configuration is unsafe or incomplete at startup."""


def parse_str_set(value: Any) -> set[str]:
    """Parse a set of strings from an env var or a literal.

    Accepts (P0003.2.1 hotfix):
      * ``"a,b"``          – comma separated (the documented form)
      * ``"a, b , c"``     – whitespace tolerated, empty entries dropped
      * ``"a b"``          – whitespace separated
      * ``'["a", "b"]'``   – JSON array
      * ``"a"``            – single value
      * ``set/list/tuple`` – passthrough for programmatic use
      * ``""`` / ``None``  – empty set
    """
    if value is None:
        return set()
    if isinstance(value, (set, frozenset)):
        return {str(item).strip() for item in value if str(item).strip()}
    if isinstance(value, (list, tuple)):
        return {str(item).strip() for item in value if str(item).strip()}
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return set()
        if text[:1] in {"[", "{"}:
            # JSON-shaped input must parse *and* be a list; a malformed or
            # object-valued entry is a configuration error, not a fallback.
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSON list for string set: {text!r}") from exc
            if not isinstance(parsed, list):
                raise ValueError(f"expected a JSON list, got {type(parsed).__name__}")
            return {str(item).strip() for item in parsed if str(item).strip()}
        for separator in (",", " ", ";", "\n"):
            if separator in text:
                return {
                    part.strip()
                    for part in text.replace("\n", separator).split(separator)
                    if part.strip()
                }
        return {text}
    raise ValueError(f"cannot parse a string set from {type(value).__name__}")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FFWMS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- identity / environment -------------------------------------------
    service_name: str = "factoryflow-wms"
    environment: Environment = Environment.DEVELOPMENT

    # --- storage ----------------------------------------------------------
    # A development default is provided for local work; production refuses it.
    database_url: str = DEV_DATABASE_URL
    test_database_url: str = "postgresql+psycopg://ff_test@127.0.0.1:55680/factoryflow_test"

    # --- logging ----------------------------------------------------------
    log_level: str = "INFO"
    log_format: str = "json"  # json | text
    log_max_traceback_chars: int = 4000

    # --- correlation / trust boundaries -----------------------------------
    # Format validity and source trust are separate concerns (P0003.2.1 R03).
    #   * A well-formed inbound id is *format valid*.
    #   * It is only *trusted* when the request comes from a configured
    #     trusted source; otherwise an internal id is generated so clients
    #     cannot forge log correlation.
    #
    # Trust boundary (see docs/architecture/observability.md §2.2):
    #   public edge   -> client-supplied ids are never trusted
    #   reverse proxy -> proxy address listed in *_SOURCES
    #   internal mesh -> shared token or listed peers
    trust_inbound_trace_id: bool = True
    #: When set, an inbound X-Trace-ID is only honoured from these peers.
    #: ``None`` (default) keeps the format-only behaviour controlled by
    #: ``trust_inbound_trace_id``.
    trusted_trace_sources: Annotated[set[str] | None, NoDecode] = None

    #: Client addresses allowed to pass an inbound X-Correlation-ID. Empty
    #: (default) means "nobody": correlation ids are always minted locally.
    trusted_correlation_sources: Annotated[set[str], NoDecode] = Field(
        default_factory=set
    )
    #: Optional shared token for upstream services that are not identifiable by
    #: address. When set and matched, the request counts as a trusted source.
    trusted_correlation_header: str = "x-ffwms-trusted-source"
    trusted_correlation_token: str = ""

    # --- readiness --------------------------------------------------------
    readiness_check_database: bool = True

    # --- env parsing ------------------------------------------------------
    @field_validator("trusted_correlation_sources", mode="before")
    @classmethod
    def _parse_correlation_sources(cls, value: Any) -> set[str]:
        return parse_str_set(value)

    @field_validator("trusted_trace_sources", mode="before")
    @classmethod
    def _parse_trace_sources(cls, value: Any) -> set[str] | None:
        if value is None:
            return None
        return parse_str_set(value)

    # --- validation -------------------------------------------------------
    def validate_for_startup(self) -> None:
        """Fail fast on unsafe configuration. Called when the app is built."""
        level = self.log_level.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ConfigError(
                f"FFWMS_LOG_LEVEL={self.log_level!r} is not one of {sorted(allowed)}"
            )

        if self.log_format not in {"json", "text"}:
            raise ConfigError(
                f"FFWMS_LOG_FORMAT={self.log_format!r} must be 'json' or 'text'"
            )

        if not self.database_url:
            raise ConfigError("FFWMS_DATABASE_URL is required")

        if self.environment is Environment.PRODUCTION:
            # Requirement: production must never fall back to the dev default.
            if self.database_url == DEV_DATABASE_URL:
                raise ConfigError(
                    "refusing to start in production with the development database "
                    "default; set FFWMS_DATABASE_URL explicitly"
                )
            if self.log_format != "json":
                raise ConfigError(
                    "production requires FFWMS_LOG_FORMAT=json for structured logging"
                )

    # --- trust helpers ----------------------------------------------------
    def _host_or_token_trusted(
        self, host: str | None, headers: dict[str, str] | None
    ) -> bool:
        if host and host in self.trusted_correlation_sources:
            return True
        token = self.trusted_correlation_token
        if token and headers:
            supplied = headers.get(self.trusted_correlation_header.lower())
            if supplied and secrets.compare_digest(supplied, token):
                return True
        return False

    def is_trusted_correlation_source(
        self, client_host: str | None, headers: dict[str, str] | None = None
    ) -> bool:
        """Decide whether this request may pass an inbound correlation id."""
        return self._host_or_token_trusted(client_host, headers)

    def is_trusted_trace_source(
        self, client_host: str | None, headers: dict[str, str] | None = None
    ) -> bool:
        """Decide whether this request may pass an inbound trace id.

        When ``trusted_trace_sources`` is configured, only those peers (or a
        valid shared token) may supply a trace id. When it is ``None``, the
        legacy format-only behaviour applies, gated by
        ``trust_inbound_trace_id``.
        """
        if not self.trust_inbound_trace_id:
            return False
        if self.trusted_trace_sources is None:
            return True
        if client_host and client_host in self.trusted_trace_sources:
            return True
        token = self.trusted_correlation_token
        if token and headers:
            supplied = headers.get(self.trusted_correlation_header.lower())
            if supplied and secrets.compare_digest(supplied, token):
                return True
        return False

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


def load_settings(**overrides) -> Settings:
    """Build settings with explicit overrides (tests use this)."""
    return Settings(**overrides) if overrides else Settings()


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


settings = Settings()
