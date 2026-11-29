"""Unified engineering foundation: logging, correlation, errors, audit.

Downstream WMS Core modules, plugins and adapters reuse these instead of
inventing their own logging, correlation, error responses or audit plumbing
(P0003.2 acceptance criterion).
"""

from factoryflow.observability.context import (
    RequestContext,
    bind_business,
    bind_correlation_id,
    current_context,
)
from factoryflow.observability.logging import (
    BoundLogger,
    configure_logging,
    get_logger,
    reset_logging,
)

__all__ = [
    "BoundLogger",
    "RequestContext",
    "bind_business",
    "bind_correlation_id",
    "configure_logging",
    "current_context",
    "get_logger",
    "reset_logging",
]
