"""Application settings.

Credentials are injected via environment variables (FFWMS_* prefix) and are
never committed. See backend/.env.example for the expected format.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FFWMS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Defaults intentionally contain no credentials; provide a full URL via
    # FFWMS_DATABASE_URL / FFWMS_TEST_DATABASE_URL.
    database_url: str = "postgresql+psycopg://localhost:5433/factoryflow_dev"
    test_database_url: str = "postgresql+psycopg://localhost:5433/factoryflow_test"


settings = Settings()
