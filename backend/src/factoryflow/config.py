"""Unified configuration with environment separation and startup validation.

Credentials come from the environment (``FFWMS_`` prefix) and are never
committed. Production must never silently fall back to a development default.
"""

from __future__ import annotations

import os
from enum import StrEnum

from pydantic_settings import BaseSettings, SettingsConfigDict

# The development default is deliberately obvious; production refuses it.
DEV_DATABASE_URL = "postgresql+psycopg://localhost:5433/factoryflow_dev"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class ConfigError(RuntimeError):
    """Raised when the configuration is unsafe or incomplete at startup."""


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
    test_database_url: str = "postgresql+psycopg://localhost:5433/factoryflow_test"

    # --- logging ----------------------------------------------------------
    log_level: str = "INFO"
    log_format: str = "json"  # json | text
    log_max_traceback_chars: int = 4000

    # --- correlation ------------------------------------------------------
    # Inbound trace/correlation ids are only trusted when they match this
    # pattern; anything else is replaced with a freshly generated id.
    correlation_header_trusted: bool = True

    # --- readiness --------------------------------------------------------
    readiness_check_database: bool = True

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

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


def load_settings(**overrides) -> Settings:
    """Build settings with explicit overrides (tests use this)."""
    return Settings(**overrides) if overrides else Settings()


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


settings = Settings()
