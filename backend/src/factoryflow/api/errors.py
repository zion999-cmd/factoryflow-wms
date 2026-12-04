"""Uniform HTTP error surface (RP-01 W3-D).

Maps application errors onto the three public answers:

* 401 - not authenticated            (`UNAUTHENTICATED`)
* 404 - absent *or* outside scope    (`SCOPE_VIOLATION`, `NOT_FOUND`-style codes)
* 403 - in scope, action not allowed (`PERMISSION_DENIED`)

The response body is the curated public payload only: no object identifiers of
other owners, no internal ids, no policy detail. Those go to the logs.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from factoryflow.audit.security import audit_refusal
from factoryflow.capabilities.approval import ApprovalError
from factoryflow.capabilities.client import ContractError
from factoryflow.errors import AppError
from factoryflow.observability.logging import get_logger
from factoryflow.security import CapabilityNotAdmitted

#: Non-`AppError` exceptions that must still leave through a defined, sanitised
#: answer (P0005.1 §5). Each entry is (status, public code); the message is fixed.
_TRANSLATED = (
    (ApprovalError, 400, "APPROVAL_INVALID"),
    (ContractError, 400, "CONTRACT_VIOLATION"),
    (CapabilityNotAdmitted, 404, "NOT_FOUND"),
)


def install_error_handlers(app: FastAPI) -> None:
    for exc_type, status, code in _TRANSLATED:
        @app.exception_handler(exc_type)
        async def _translated(request: Request, exc, _s=status, _c=code) -> JSONResponse:  # noqa: ANN001
            log = get_logger("api")
            # The detail (which approval, which field) stays in the log, never in the body.
            log.info("request_refused", path=request.url.path, error_code=_c,
                     detail=str(exc)[:200])
            if request.url.path.startswith("/v1/capabilities/"):
                audit_refusal(action="capability.refused", entity="http_request",
                              entity_id=request.url.path,
                              actor=_principal_of(request), reason_code=_c,
                              metadata={"path": request.url.path})
            return JSONResponse(
                status_code=_s,
                content={"error": _c.lower(), "message": _public_message(_s)},
                headers={"x-error-code": _c},
            )

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:  # noqa: ANN001
        log = get_logger("api")
        context = {"http_status": exc.http_status, "path": request.url.path, **exc.log_context()}
        log.info("request_refused", **context)
        if request.url.path.startswith("/v1/capabilities/"):
            audit_refusal(action="capability.refused", entity="http_request",
                          entity_id=request.url.path, actor=_principal_of(request),
                          reason_code=exc.code, metadata={"path": request.url.path})
        return JSONResponse(
            status_code=exc.http_status,
            content=exc.to_payload(),
            headers={"x-error-code": exc.code},
        )


def _public_message(status: int) -> str:
    return {
        400: "request rejected",
        401: "unauthenticated",
        403: "forbidden",
        404: "not found",
        409: "conflict",
        422: "invalid request",
    }.get(status, "request failed")


def _principal_of(request: Request) -> str:
    """Best-effort actor for a refusal; never the credential itself."""
    state = getattr(request, "state", None)
    principal = getattr(state, "principal_id", None) if state else None
    return str(principal or "anonymous")
