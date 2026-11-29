"""Stable application error taxonomy.

Every error carries a stable machine code, an HTTP mapping and a retryability
flag so clients and adapters can react without parsing messages.

Two channels are kept strictly apart (P0003.2.1 R02):

* **public** — ``public_message`` / ``public_details``: what the API client sees.
  Always curated and redacted.
* **internal** — ``internal_message`` / ``internal_details``: diagnostics for the
  logs only, never serialised into a response.

A developer therefore cannot leak internals by passing a raw exception string
into ``message`` or ``details``: infrastructure-level errors replace the message
with a curated default and drop details from the payload, and everything else is
redacted before it can reach the client.
"""

from __future__ import annotations

from typing import Any

from factoryflow.observability.redaction import redact_text, sanitize

MAX_PUBLIC_MESSAGE = 300


class AppError(Exception):
    """Base class for all application errors surfaced through the API."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500
    retryable: bool = False
    #: safe, client-facing message used when the instance message is not curated
    default_message: str = "internal error"

    #: Whether the caller-supplied message may be shown to clients. Classes that
    #: wrap infrastructure/integration failures set this to False so a raw
    #: driver message ("relation stock_ledger does not exist") cannot escape.
    expose_message: bool = True
    #: Whether caller-supplied details may be shown to clients.
    expose_details: bool = True

    def __init__(
        self,
        message: str | None = None,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool | None = None,
        internal: str | None = None,
    ) -> None:
        # --- internal diagnostics (logs only, never in a response) ---------
        self.internal_message = internal if internal is not None else (message or "")
        self.internal_details: dict[str, Any] = dict(details or {})

        # --- public channel (curated + redacted) ---------------------------
        candidate = message or self.default_message
        if self.expose_message:
            self.message = redact_text(str(candidate), max_length=MAX_PUBLIC_MESSAGE)
        else:
            self.message = self.default_message
        self.details = sanitize(details or {}) if self.expose_details else {}
        if not isinstance(self.details, dict):
            self.details = {}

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

    def log_context(self) -> dict[str, Any]:
        """Diagnostics for the logs (never for the HTTP response)."""
        context: dict[str, Any] = {"error_code": self.code}
        if self.internal_message and self.internal_message != self.message:
            context["internal_message"] = redact_text(
                str(self.internal_message), max_length=MAX_PUBLIC_MESSAGE * 2
            )
        if self.internal_details:
            context["internal_details"] = sanitize(self.internal_details)
        return context

    def __repr__(self) -> str:  # keeps repr free of details by default
        return f"{type(self).__name__}(code={self.code!r})"


class DomainError(AppError):
    """A business rule was violated. Messages here are written by our own code."""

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
    """An external system failed or returned an unusable answer.

    External systems produce raw, potentially sensitive text, so the public
    message is the curated default and details stay internal.
    """

    code = "INTEGRATION_ERROR"
    http_status = 502
    retryable = True
    default_message = "external integration failed"
    expose_message = False
    expose_details = False


class InfrastructureError(AppError):
    """A local dependency (database, cache…) is unavailable.

    Driver errors can disclose SQL, schema names or connection strings, so the
    public message is always the curated default.
    """

    code = "INFRASTRUCTURE_ERROR"
    http_status = 503
    retryable = True
    default_message = "dependency unavailable"
    expose_message = False
    expose_details = False
