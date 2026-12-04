"""FastAPI application factory.

Wires the shared engineering foundation (P0003.2) around the existing stock
core. Nothing here changes stock posting semantics.
"""

from __future__ import annotations

from fastapi import FastAPI

from factoryflow.api.body_limit import BodySizeLimitMiddleware
from factoryflow.api.capability_api import router as capability_router
from factoryflow.api.health import router as health_router
from factoryflow.api.routes import router
from factoryflow.config import Settings, settings as default_settings
from factoryflow.observability.logging import configure_logging, get_logger
from factoryflow.api.errors import install_error_handlers
from factoryflow.observability.middleware import install_observability


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or default_settings
    config.validate_for_startup()

    configure_logging(config)
    log = get_logger("app")
    log.info(
        "app_startup",
        f"starting {config.service_name}",
        environment=str(config.environment),
    )

    app = FastAPI(title="FactoryFlow WMS", version="0.1.0")
    app.add_middleware(BodySizeLimitMiddleware)
    install_error_handlers(app)
    install_observability(
        app,
        trust_trace_id=config.trust_inbound_trace_id,
        trusted_trace_sources=config.trusted_trace_sources,
        trusted_correlation_sources=config.trusted_correlation_sources,
        trusted_correlation_header=config.trusted_correlation_header,
        trusted_correlation_token=config.trusted_correlation_token,
    )
    app.include_router(health_router)
    app.include_router(router)
    app.include_router(capability_router)
    return app


_REGISTRY = None


def get_app_registry():
    """The one capability registry the API exposes (built once)."""
    global _REGISTRY
    if _REGISTRY is None:
        from factoryflow.capabilities.contracts import build_registry

        _REGISTRY = build_registry()
    return _REGISTRY


app = create_app()
