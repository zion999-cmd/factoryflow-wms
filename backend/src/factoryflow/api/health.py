"""Health endpoints: liveness vs readiness, with a stable `/health` alias.

* ``/health/live``  — the process is up; never touches dependencies.
* ``/health/ready`` — core dependencies are usable, so the process may take
  business traffic.
* ``/health``       — legacy alias kept for compatibility (same body as live).

A database outage makes readiness report *not ready*. It never implies that a
logistics task failed or completed: task outcomes come from the task's own
state, never from a health probe.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from factoryflow.config import settings
from factoryflow.db import get_session
from factoryflow.errors import InfrastructureError
from factoryflow.observability.logging import get_logger

log = get_logger("health")

router = APIRouter()


def check_database(session: Session) -> None:
    """Raise :class:`InfrastructureError` if the database is unusable."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        # Internal detail stays in the log; the response stays generic.
        log.error("readiness_database_unavailable", "database check failed")
        raise InfrastructureError(
            "database unavailable",
            details={"check": "database"},
            internal=f"{type(exc).__name__}: {exc}",
        ) from exc


@router.get("/health")
def health() -> dict[str, str]:
    """Legacy endpoint: unchanged behaviour."""
    return {"status": "ok"}


@router.get("/health/live")
def health_live() -> dict[str, str]:
    return {"status": "live"}


@router.get("/health/ready")
def health_ready(db: Session = Depends(get_session)):
    checks: dict[str, str] = {}
    failures: list[str] = []

    if settings.readiness_check_database:
        try:
            check_database(db)
            checks["database"] = "ok"
        except InfrastructureError:
            checks["database"] = "unavailable"
            failures.append("database")

    if failures:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "checks": checks,
                "failed": failures,
                # A health probe result is not a task verdict.
                "taskOutcome": "unknown",
            },
        )

    return {"status": "ready", "checks": checks}
