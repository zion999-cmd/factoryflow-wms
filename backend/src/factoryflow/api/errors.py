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

from factoryflow.errors import AppError
from factoryflow.observability.logging import get_logger


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:  # noqa: ANN001
        log = get_logger("api")
        context = {"http_status": exc.http_status, "path": request.url.path, **exc.log_context()}
        log.info("request_refused", **context)
        return JSONResponse(
            status_code=exc.http_status,
            content=exc.to_payload(),
            headers={"x-error-code": exc.code},
        )
