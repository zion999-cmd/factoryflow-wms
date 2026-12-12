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

from factoryflow.observability.redaction import redact_sql, redact_text, sanitize

MAX_PUBLIC_MESSAGE = 300


class AppError(Exception):
    """Base class for all application errors surfaced through the API."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500
    retryable: bool = False
    #: safe, client-facing message used when the instance message is not curated
    default_message: str = "internal error"

    #: Whether the caller-supplied message may be shown to clients.
    #: The BASE class is default-safe (False): instantiating ``AppError``
    #: directly always yields the curated ``default_message``. Only subclasses
    #: whose messages are written by this repository opt in.
    expose_message: bool = False
    #: Whether caller-supplied details may be shown to clients (default-safe).
    expose_details: bool = False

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
        """Diagnostics for the logs (never for the HTTP response).

        Statement *shape* is kept so an ERROR log stays actionable, but SQL
        literal values are redacted (see error-handling.md §3). Credentials are
        redacted by the usual rules.
        """
        context: dict[str, Any] = {"error_code": self.code}
        if self.internal_message and self.internal_message != self.message:
            context["internal_message"] = redact_sql(
                redact_text(
                    str(self.internal_message), max_length=MAX_PUBLIC_MESSAGE * 2
                )
            )
        if self.internal_details:
            details = sanitize(self.internal_details)
            context["internal_details"] = _redact_sql_values(details)
        return context

    def __repr__(self) -> str:  # keeps repr free of details by default
        return f"{type(self).__name__}(code={self.code!r})"


def _redact_sql_values(value: Any, depth: int = 0) -> Any:
    """Redact SQL literals inside an already-sanitized structure."""
    if depth > 6:
        return value
    if isinstance(value, dict):
        return {key: _redact_sql_values(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_sql_values(item, depth + 1) for item in value]
    if isinstance(value, str):
        return redact_sql(value)
    return value


class DomainError(AppError):
    """A business rule was violated. Messages here are written by our own code."""

    code = "DOMAIN_ERROR"
    http_status = 422
    default_message = "domain rule violated"
    # Messages are composed by our domain code (ids, quantities), never raw
    # driver text, so they may be exposed after redaction.
    expose_message = True
    expose_details = True


class ValidationError(AppError, ValueError):
    """Input failed validation.

    Also a ``ValueError`` so existing ``except ValueError`` handlers (and the
    posting service's current contract) keep working unchanged.
    """

    code = "VALIDATION_ERROR"
    http_status = 422
    default_message = "invalid request"
    expose_message = True
    expose_details = True


class NotFoundError(AppError):
    """The object does not exist, or the caller may not know that it does (404)."""

    code = "NOT_FOUND"
    http_status = 404
    default_message = "not found"
    #: Which object was asked for is not a secret the caller already knows; still, the message
    #: is composed by our code and never carries another scope's data.
    expose_message = True
    expose_details = True


class ConflictError(AppError):
    """The request conflicts with current state."""

    code = "CONFLICT"
    http_status = 409
    default_message = "conflict with current state"
    expose_message = True
    expose_details = True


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


class DataIntegrityError(AppError):
    """Stored data contradicts itself (e.g. a negative available quantity).

    Raised instead of silently clamping, so the defect surfaces in
    reconciliation rather than being absorbed.
    """

    code = "DATA_INTEGRITY_ERROR"
    http_status = 409
    retryable = False
    default_message = "stored data is inconsistent"
    expose_message = True
    expose_details = True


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


class EquipmentError(AppError):
    """A logistics-unit or carrier rule was violated (P0005.2).

    Grouping, mixing and carrier occupancy are business rules, not validation trivia, so
    they get their own stable code instead of borrowing VALIDATION_ERROR.
    """

    code = "EQUIPMENT_RULE_VIOLATION"
    http_status = 422
    default_message = "equipment rule violated"
