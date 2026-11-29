"""Stable application error taxonomy.

Every error carries a stable machine code, an HTTP mapping and a retryability
flag so clients and adapters can react without parsing messages.

Rules (P0003.2 §四):
  * messages are safe to return to API clients;
  * no connection strings, SQL, secrets or stack traces may be exposed;
  * generic middleware never retries stock posting automatically.
"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class for all application errors surfaced through the API."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500
    retryable: bool = False
    #: safe, client-facing message; subclasses may override per-instance
    default_message: str = "internal error"

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool | None = None,
    ) -> None:
        self.message = message or self.default_message
        # details must already be safe: identifiers and scalars only, never SQL,
        # DSNs, headers or raw payloads.
        self.details = details or {}
        if retryable is not None:
            self.retryable = retryable
        super().__init__(self.message)

    def to_payload(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.details:
            error["details"] = self.details
        return {"error": error}

    def __repr__(self) -> str:  # keeps logs free of details by default
        return f"{type(self).__name__}(code={self.code!r})"


class DomainError(AppError):
    """A business rule was violated."""

    code = "DOMAIN_ERROR"
    http_status = 422
    default_message = "domain rule violated"


class ValidationError(AppError, ValueError):
    """Input failed validation.

    Also a ``ValueError`` so existing ``except ValueError`` handlers (and the
    posting service's current contract) keep working unchanged.
    """

    code = "VALIDATION_ERROR"
    http_status = 422
    default_message = "invalid request"


class ConflictError(AppError):
    """The request conflicts with current state."""

    code = "CONFLICT"
    http_status = 409
    default_message = "conflict with current state"


class IntegrationError(AppError):
    """An external system failed or returned an unusable answer."""

    code = "INTEGRATION_ERROR"
    http_status = 502
    retryable = True
    default_message = "external integration failed"


class InfrastructureError(AppError):
    """A local dependency (database, cache…) is unavailable."""

    code = "INFRASTRUCTURE_ERROR"
    http_status = 503
    retryable = True
    default_message = "dependency unavailable"
