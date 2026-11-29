"""Request/business correlation context.

Trace, request and correlation ids are deliberately distinct identifiers
(P0003.2 §三.7); they are never interchangeable with a stock ``command_ref``.

The context is stored in a :class:`contextvars.ContextVar`, so concurrent
requests (asyncio tasks or threads) cannot see each other's ids.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, fields, replace
from typing import Iterator

#: Only well-formed ids are accepted from outside; anything else is replaced.
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,63}$")

MAX_ID_BYTES = 64

#: Inbound ids longer/odd-shaped than this are reported (sanitised) in logs.
MAX_REJECTED_ECHO = 64


def is_trusted_id(value: str | None) -> bool:
    if not value:
        return False
    if len(value.encode("utf-8")) > MAX_ID_BYTES:
        return False
    return bool(SAFE_ID.fullmatch(value))


def sanitize_rejected_id(value: str | None) -> str | None:
    """Return a printable, length-capped echo of a rejected inbound id."""
    if not value:
        return None
    printable = "".join(ch if ch.isprintable() else "?" for ch in value)
    printable = printable[:MAX_REJECTED_ECHO]
    return printable or None


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Immutable per-request correlation state."""

    trace_id: str | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    #: True when an inbound trace id was present but not trusted.
    trace_id_rejected: bool = False
    rejected_trace_id: str | None = None

    # --- business references (set explicitly by business code) ------------
    command_ref: str | None = None
    task_id: str | None = None
    transport_request_id: str | None = None
    warehouse_id: str | None = None
    location_id: str | None = None

    def as_log_fields(self) -> dict[str, object]:
        supported = {
            "trace_id",
            "request_id",
            "correlation_id",
            "command_ref",
            "task_id",
            "transport_request_id",
            "warehouse_id",
            "location_id",
        }
        return {
            f.name: getattr(self, f.name)
            for f in fields(self)
            if f.name in supported and getattr(self, f.name) is not None
        }


_EMPTY = RequestContext()
_context: ContextVar[RequestContext] = ContextVar("factoryflow_context", default=_EMPTY)


def current_context() -> RequestContext:
    return _context.get()


def set_context(ctx: RequestContext) -> Token[RequestContext]:
    return _context.set(ctx)


def reset_context(token: Token[RequestContext]) -> None:
    _context.reset(token)


def start_request(
    *,
    trace_id: str,
    request_id: str | None = None,
    correlation_id: str | None = None,
    trace_id_rejected: bool = False,
    rejected_trace_id: str | None = None,
) -> Token[RequestContext]:
    return set_context(
        RequestContext(
            trace_id=trace_id,
            request_id=request_id,
            correlation_id=correlation_id,
            trace_id_rejected=trace_id_rejected,
            rejected_trace_id=rejected_trace_id,
        )
    )


@contextmanager
def bind_business(**refs: object) -> Iterator[RequestContext]:
    """Attach business references (command_ref, task_id, …) to the context.

    Unknown keys are rejected so trace/correlation ids cannot be silently
    overloaded with a different identifier.
    """
    allowed = {
        "command_ref",
        "task_id",
        "transport_request_id",
        "warehouse_id",
        "location_id",
        "correlation_id",
    }
    unknown = set(refs) - allowed
    if unknown:
        raise ValueError(f"cannot bind unknown context fields: {sorted(unknown)}")

    cleaned = {
        key: (None if value is None else str(value)) for key, value in refs.items()
    }
    token = set_context(replace(current_context(), **cleaned))
    try:
        yield current_context()
    finally:
        reset_context(token)


def bind_correlation_id(correlation_id: str) -> "contextmanager[RequestContext]":
    """Start a business correlation spanning several requests."""
    return bind_business(correlation_id=correlation_id)
