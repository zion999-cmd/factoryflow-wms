"""FastAPI application factory for the RCS mock."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from rcs_mock import __version__, protocol
from rcs_mock.bind import is_loopback
from rcs_mock.config import settings
from rcs_mock.control import router as control_router
from rcs_mock.fault import FaultInjector
from rcs_mock.protocol import MockProtocolError
from rcs_mock.rcs_api import router as rcs_router
from rcs_mock.receiver import build_router as build_receiver_router
from rcs_mock.store import MockState


def create_app(
    *,
    reporter_task_path: str | None = None,
    reporter_resource_path: str | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Hikrobot RCS-2000 V4.4 Mock",
        version=__version__,
        description=(
            "Protocol harness for FactoryFlow contract tests. Not a production "
            "adapter; holds no inventory database."
        ),
    )
    app.state.mock = MockState()
    app.state.injector = FaultInjector(app.state.mock)
    # Auth is OFF by default; toggled from the mock control surface in tests.
    app.state.auth_enabled = settings.auth_enabled

    task_path = reporter_task_path or settings.reporter_task_path
    resource_path = reporter_resource_path or settings.reporter_resource_path

    @app.exception_handler(MockProtocolError)
    async def _protocol_error(_request, exc: MockProtocolError) -> JSONResponse:
        return JSONResponse(
            {"code": exc.code, "message": exc.message},
            status_code=exc.http_status,
            headers={"Content-Type": "application/json;charset=UTF-8"},
        )

    app.include_router(rcs_router, prefix=settings.service_prefix, tags=["rcs"])
    app.include_router(
        build_receiver_router(task_path, resource_path), tags=["receiver"]
    )
    app.include_router(control_router, tags=["mock-control"])

    @app.get("/_mock/health")
    def health() -> dict:
        return {
            "status": "ok",
            "servicePrefix": settings.service_prefix,
            "authEnabled": app.state.auth_enabled,
            "storesInventory": False,
            "reporterTaskPath": task_path,
            "reporterResourcePath": resource_path,
            # The control plane is unauthenticated and test-only.
            "controlPlane": "unauthenticated-test-only",
            "loopbackOnly": is_loopback(settings.host) and not settings.allow_remote,
        }

    return app


app = create_app()
