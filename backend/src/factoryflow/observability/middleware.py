"""Correlation middleware (pure ASGI) and shared observability installation.

Responsibilities (P0003.2 §三, refined by P0003.2.1 R03):
  * create or accept a trace id per HTTP request;
  * propagate a correlation id **only from a trusted source**;
  * put them in the contextvar, the logs and the HTTP response headers;
  * keep concurrent requests isolated (contextvars);
  * always reset the context, so nothing leaks between requests;
  * never conflate trace_id / request_id / correlation_id / command_ref.

Two independent checks gate an inbound correlation id:

  1. **format validity** — must match :data:`SAFE_ID` (length + charset);
  2. **source trust** — the peer must be in ``trusted_correlation_sources`` or
     present the configured shared token.

Anything else is replaced by a locally minted id, so an arbitrary client cannot
forge log correlation. The rejected value is echoed (sanitised) into the log for
security correlation.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from factoryflow.errors import AppError
from factoryflow.observability.context import (
    current_context,
    is_trusted_id,
    reset_context,
    sanitize_rejected_id,
    start_request,
)
from factoryflow.observability.logging import get_logger

log = get_logger("http")

TRACE_HEADER = "x-trace-id"
REQUEST_HEADER = "x-request-id"
CORRELATION_HEADER = "x-correlation-id"

RESPONSE_TRACE_HEADER = b"x-trace-id"
RESPONSE_REQUEST_HEADER = b"x-request-id"
RESPONSE_CORRELATION_HEADER = b"x-correlation-id"

#: Key used to stash correlation ids in the ASGI scope state.
CORRELATION_STATE_KEY = "factoryflow_correlation"


def _header(scope: dict[str, Any], name: str) -> str | None:
    target = name.lower().encode()
    for key, value in scope.get("headers", []):
        if key.lower() == target:
            return value.decode("latin-1")
    return None


def _headers_dict(scope: dict[str, Any]) -> dict[str, str]:
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }


def _client_host(scope: dict[str, Any]) -> str | None:
    client = scope.get("client")
    return client[0] if client else None


class CorrelationMiddleware:
    """Assign, propagate and clean up request correlation."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        trust_trace_id: bool = True,
        trusted_trace_sources: set[str] | None = None,
        trusted_correlation_sources: set[str] | None = None,
        trusted_correlation_header: str = "x-ffwms-trusted-source",
        trusted_correlation_token: str = "",
    ) -> None:
        self.app = app
        self.trust_trace_id = trust_trace_id
        self.trusted_trace_sources = (
            None if trusted_trace_sources is None else set(trusted_trace_sources)
        )
        self.trusted_sources = set(trusted_correlation_sources or set())
        self.trusted_header = trusted_correlation_header.lower()
        self.trusted_token = trusted_correlation_token

    def _token_ok(self, headers: dict[str, str]) -> bool:
        if not self.trusted_token:
            return False
        import secrets

        supplied = headers.get(self.trusted_header)
        return bool(supplied) and secrets.compare_digest(supplied, self.trusted_token)

    def is_trusted_trace_source(self, scope: dict[str, Any]) -> bool:
        """Trace ids: format check plus, when configured, a source check."""
        if not self.trust_trace_id:
            return False
        if self.trusted_trace_sources is None:
            return True
        host = _client_host(scope)
        if host and host in self.trusted_trace_sources:
            return True
        return self._token_ok(_headers_dict(scope))

    # -- trust -------------------------------------------------------------
    def is_trusted_correlation_source(self, scope: dict[str, Any]) -> bool:
        host = _client_host(scope)
        if host and host in self.trusted_sources:
            return True
        return self._token_ok(_headers_dict(scope))

    # -- asgi --------------------------------------------------------------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # --- trace id: distributed tracing; format + optional source check --
        inbound_trace = _header(scope, TRACE_HEADER) if self.trust_trace_id else None
        trace_acceptable = is_trusted_id(inbound_trace) and self.is_trusted_trace_source(
            scope
        )
        trace_rejected = bool(inbound_trace) and not trace_acceptable
        trace_id = inbound_trace if trace_acceptable else uuid.uuid4().hex

        # --- request id -----------------------------------------------------
        inbound_request = _header(scope, REQUEST_HEADER)
        request_id = (
            inbound_request if is_trusted_id(inbound_request) else uuid.uuid4().hex
        )

        # --- correlation id: format validity AND source trust ---------------
        inbound_corr = _header(scope, CORRELATION_HEADER)
        corr_format_valid = is_trusted_id(inbound_corr)
        corr_source_trusted = self.is_trusted_correlation_source(scope)
        if inbound_corr and corr_format_valid and corr_source_trusted:
            correlation_id: str | None = inbound_corr
            correlation_status = "accepted"
        elif inbound_corr:
            correlation_id = uuid.uuid4().hex
            correlation_status = (
                "rejected_untrusted_source"
                if corr_format_valid
                else "rejected_malformed"
            )
        else:
            correlation_id = None
            correlation_status = "absent"

        state = scope.setdefault("state", {})
        state[CORRELATION_STATE_KEY] = {
            "trace_id": trace_id,
            "request_id": request_id,
            "correlation_id": correlation_id,
        }

        token = start_request(
            trace_id=trace_id,
            request_id=request_id,
            correlation_id=correlation_id,
            trace_id_rejected=trace_rejected,
            rejected_trace_id=(
                sanitize_rejected_id(inbound_trace) if trace_rejected else None
            ),
        )

        started = time.perf_counter()
        status_holder: dict[str, int] = {}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((RESPONSE_TRACE_HEADER, trace_id.encode()))
                headers.append((RESPONSE_REQUEST_HEADER, request_id.encode()))
                if correlation_id:
                    headers.append(
                        (RESPONSE_CORRELATION_HEADER, correlation_id.encode())
                    )
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            status = status_holder.get("status")
            text = f"{scope.get('method')} {scope.get('path')} -> {status}"
            extra: dict[str, Any] = {"duration_ms": duration_ms}
            if trace_rejected:
                extra["error_code"] = "TRACE_ID_REJECTED"
            if status is not None and status >= 400:
                log.info("http_request", text, **extra)
            else:
                log.debug("http_request", text, **extra)

            if trace_rejected:
                log.warning(
                    "trace_id_rejected",
                    "inbound trace id was not trusted; generated an internal id",
                    rejected_trace_id=sanitize_rejected_id(inbound_trace),
                )
            if correlation_status.startswith("rejected"):
                # Keep the evidence, never the forged value in the response.
                log.warning(
                    "correlation_id_rejected",
                    f"inbound correlation id {correlation_status}; minted an internal id",
                    rejected_correlation_id=sanitize_rejected_id(inbound_corr),
                )
            reset_context(token)


def install_observability(
    app: FastAPI,
    *,
    trust_trace_id: bool = True,
    trusted_trace_sources: set[str] | None = None,
    trusted_correlation_sources: set[str] | None = None,
    trusted_correlation_header: str = "x-ffwms-trusted-source",
    trusted_correlation_token: str = "",
) -> None:
    """Attach the correlation middleware and shared exception handlers."""
    app.add_middleware(
        CorrelationMiddleware,
        trust_trace_id=trust_trace_id,
        trusted_trace_sources=trusted_trace_sources,
        trusted_correlation_sources=trusted_correlation_sources,
        trusted_correlation_header=trusted_correlation_header,
        trusted_correlation_token=trusted_correlation_token,
    )

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        ids = request_ids(request)
        # Internal diagnostics go to the log; the client only gets the
        # curated public payload from ``to_payload()``.
        fields = exc.log_context()
        if ids.get("trace_id"):
            fields["trace_id"] = ids["trace_id"]
        if exc.retryable:
            log.error("app_error", exc.message, **fields)
        else:
            log.warning("app_error", exc.message, **fields)
        return JSONResponse(exc.to_payload(), status_code=exc.http_status)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Internal context goes to the log; the client gets a safe payload.
        ids = request_ids(request)
        fields = {}
        if ids.get("trace_id"):
            fields["trace_id"] = ids["trace_id"]
        log.exception("unhandled_exception", type(exc).__name__, **fields)
        return JSONResponse(
            {
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "internal error",
                    "retryable": False,
                    "trace_id": ids.get("trace_id"),
                }
            },
            status_code=500,
        )


def request_ids(request: Request) -> dict[str, str | None]:
    """Read correlation ids for a request, independent of the contextvar."""
    stored = request.scope.get("state", {}).get(CORRELATION_STATE_KEY)
    if stored:
        return dict(stored)
    ctx = current_context()
    return {
        "trace_id": ctx.trace_id,
        "request_id": ctx.request_id,
        "correlation_id": ctx.correlation_id,
    }
