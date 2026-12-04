"""Request body size limit (P0005.1 §5).

Starlette/Pydantic validate *shape*, not size: a 200 MB JSON document would be parsed
before any schema check. This middleware rejects oversized bodies before the app sees
them, and it does not trust `Content-Length` alone - a chunked request may simply omit
the header, so the streamed bytes are counted too.
"""

from __future__ import annotations

import os

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

DEFAULT_MAX_BYTES = 1_048_576  # 1 MiB


def _limit() -> int:
    try:
        return int(os.environ.get("FFWMS_MAX_BODY_BYTES", DEFAULT_MAX_BYTES))
    except ValueError:
        return DEFAULT_MAX_BYTES


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        limit = _limit()
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    return _too_large(limit)
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"error": "invalid_request", "message": "invalid request"},
                )
        if request.method in ("POST", "PUT", "PATCH"):
            body = await request.body()
            if len(body) > limit:
                return _too_large(limit)

            async def _replay():
                return {"type": "http.request", "body": body, "more_body": False}

            request._receive = _replay  # type: ignore[attr-defined]
        return await call_next(request)


def _too_large(limit: int) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={"error": "payload_too_large", "message": "request body too large"},
        headers={"x-error-code": "PAYLOAD_TOO_LARGE", "x-max-body-bytes": str(limit)},
    )
