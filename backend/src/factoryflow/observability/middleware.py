"""Correlation middleware (pure ASGI) and shared observability installation.

Responsibilities (P0003.2 §三):
  * create or accept a trusted trace id per HTTP request;
  * put it in the contextvar, the logs and the HTTP response headers;
  * keep concurrent requests isolated (contextvars);
  * always reset the context, so nothing leaks between requests;
  * never conflate trace_id / request_id / correlation_id / command_ref.

Inbound ids are only trusted when they match :data:`SAFE_ID`; otherwise a fresh
internal id is generated and the rejected value is only echoed (sanitised) into
the log for security correlation.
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


class CorrelationMiddleware:
    """Assign, propagate and clean up request correlation."""

    def __init__(self, app: ASGIApp, trusted_headers: bool = True) -> None:
        self.app = app
        self.trusted_headers = trusted_headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound_trace = _header(scope, TRACE_HEADER) if self.trusted_headers else None
        rejected = bool(inbound_trace) and not is_trusted_id(inbound_trace)
        trace_id = inbound_trace if is_trusted_id(inbound_trace) else uuid.uuid4().hex

        inbound_request = _header(scope, REQUEST_HEADER) if self.trusted_headers else None
        request_id = (
            inbound_request if is_trusted_id(inbound_request) else uuid.uuid4().hex
        )

        inbound_corr = _header(scope, CORRELATION_HEADER) if self.trusted_headers else None
        correlation_id = inbound_corr if is_trusted_id(inbound_corr) else None

        # Publish ids in the ASGI scope state: Starlette's outermost
        # ServerErrorMiddleware runs *after* this middleware has cleaned the
        # contextvar, so handlers need a context-independent copy.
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
            trace_id_rejected=rejected,
            rejected_trace_id=sanitize_rejected_id(inbound_trace) if rejected else None,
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
            message = f"{scope.get('method')} {scope.get('path')} -> {status}"
            extra: dict[str, Any] = {"duration_ms": duration_ms}
            if rejected:
                extra["error_code"] = "TRACE_ID_REJECTED"
            if status is not None and status >= 400:
                log.info("http_request", message, **extra)
            else:
                log.debug("http_request", message, **extra)
            if rejected:
                log.warning(
                    "trace_id_rejected",
                    "inbound trace id was not trusted; generated an internal id",
                    rejected_trace_id=sanitize_rejected_id(inbound_trace),
                )
            reset_context(token)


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


def install_observability(app: FastAPI, *, trusted_headers: bool = True) -> None:
    """Attach the correlation middleware and shared exception handlers."""
    app.add_middleware(CorrelationMiddleware, trusted_headers=trusted_headers)

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        ids = request_ids(request)
        fields = {"error_code": exc.code}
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
