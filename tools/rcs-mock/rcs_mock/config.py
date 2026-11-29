"""Mock configuration.

Every value can be overridden by environment variables with the ``RCSMOCK_``
prefix. Defaults deliberately avoid ports used by the shared development
PostgreSQL (5433) and Redis (6379) plus the FactoryFlow backend (8000).
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RCSMOCK_", env_file=".env", extra="ignore"
    )

    # Loopback by default: the /_mock control plane is unauthenticated and
    # test-only, so exposing it on a network requires explicit opt-in.
    host: str = "127.0.0.1"
    allow_remote: bool = False
    port: int = 8180

    # Service prefix from the vendor document: full path = prefix + path.
    service_prefix: str = "/rcs/rtas"

    # WMS-side receiver paths. The vendor protocol marks these as
    # configurable, so they are honoured at app-build time (P0002.1 R01).
    reporter_task_path: str = "/api/robot/reporter/task"
    reporter_resource_path: str = "/api/robot/reporter/resource"

    # HMAC verification is OFF by default. Turning it on must not be presented
    # as a real RCS security guarantee (see docs/research/rcs-v44-contract-mapping.md).
    auth_enabled: bool = False
    app_key: str = "mock-appkey"
    app_secret: str = "mock-appsecret"

    # Where the mock pushes RCS -> WMS callbacks. Empty means "do not push";
    # contract tests drive the callback endpoint directly instead.
    callback_base_url: str = ""
    callback_timeout_seconds: float = 2.0

    # Fault injection defaults (all off).
    inject_timeout_seconds: float = 0.0
    inject_unreachable: bool = False


settings = Settings()
