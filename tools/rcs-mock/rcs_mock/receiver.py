"""WMS-side receiver simulator.

The vendor document defines RCS -> WMS callbacks whose paths are *configurable*
(P0002 §3.1 items 7-8). The paths are therefore injected at app-build time from
``settings.reporter_task_path`` / ``settings.reporter_resource_path`` rather
than hard-coded.

Receiving ``TASK_COMPLETE`` / a ``FINISHED`` execution result does NOT post
stock. The receiver records events and reports an explicit ``stockPosted:
false`` so no caller can mistake robot completion for inventory posting.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rcs_mock import protocol
from rcs_mock.protocol import Envelope, MockProtocolError
from rcs_mock.store import CallbackRecord

# Stages that would normally move the task's status.
_TRANSITION_STAGES = frozenset(
    {protocol.STAGE_TASK_START, protocol.STAGE_TASK_COMPLETE, protocol.STAGE_TASK_CANCEL}
)


def _state(request: Request):
    return request.app.state.mock


def _injector(request: Request):
    return request.app.state.injector


def _ok(data: dict | None) -> JSONResponse:
    return JSONResponse(
        Envelope(data=data).body(),
        status_code=200,
        headers={"Content-Type": "application/json;charset=UTF-8"},
    )


def _err(code: str, message: str) -> JSONResponse:
    return JSONResponse(
        Envelope(code=code, message=message).body(),
        status_code=200,
        headers={"Content-Type": "application/json;charset=UTF-8"},
    )


async def _read_body(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    try:
        import json

        body = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise MockProtocolError(protocol.ERR_DATA_VALIDATION, f"invalid JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise MockProtocolError(
            protocol.ERR_DATA_VALIDATION, "request body must be a JSON object"
        )
    return body


def build_router(task_path: str, resource_path: str) -> APIRouter:
    """Build the receiver router with the configured callback paths."""
    if not task_path.startswith("/") or not resource_path.startswith("/"):
        raise ValueError("reporter paths must be absolute (start with '/')")
    if task_path == resource_path:
        raise ValueError("reporter task and resource paths must differ")

    router = APIRouter()

    @router.post(task_path)
    async def reporter_task(request: Request) -> JSONResponse:
        """2.2.1 task execution feedback (RCS -> WMS)."""
        path = request.url.path
        _injector(request).apply(path)
        injected = _injector(request).error_for(path)
        if injected:
            return _err(injected[0], injected[1])

        try:
            body = await _read_body(request)
        except MockProtocolError as exc:
            return _err(exc.code, exc.message)

        robot_task_code = body.get("robotTaskCode")
        if not robot_task_code:
            return _err(protocol.ERR_DATA_VALIDATION, "robotTaskCode is required")

        single_robot = body.get("singleRobotCode")
        extra = body.get("extra") or {}
        values = extra.get("values") or {}
        stage = values.get("taskStage")
        method = values.get("method")

        state = _state(request)
        task = state.get_task(robot_task_code)

        record = CallbackRecord(
            robot_task_code=robot_task_code,
            stage=stage,
            method=method,
            single_robot_code=single_robot,
            values=values,
        )

        if task is None:
            # Unknown task: keep the evidence, reject as not-found but do not drop it.
            record.rejection = "unknown_task"
            state.callbacks.append(record)
            return _err(protocol.ERR_TASK_NOT_FOUND, f"task {robot_task_code!r} not found")

        record = state.record_callback(record)

        # A late stage must not rewrite a terminal task, and must never leave
        # execution_finished=True while the status stays terminal-but-not-FINISHED.
        if (
            record.accepted
            and stage in _TRANSITION_STAGES
            and task.status in protocol.TERMINAL_TASK_STATUSES
        ):
            record.accepted = False
            record.rejection = "terminal_conflict"

        if record.accepted:
            if stage == protocol.STAGE_TASK_START:
                state.transition(task, protocol.TASK_EXECUTING, source="callback")
            elif stage == protocol.STAGE_TASK_COMPLETE:
                state.transition(task, protocol.TASK_FINISHED, source="callback")
            elif stage == protocol.STAGE_TASK_CANCEL:
                state.transition(task, protocol.TASK_CANCELLED, source="callback")

        # Derived strictly from the resulting status: never from a rejected event.
        task.execution_finished = task.status == protocol.TASK_FINISHED

        return _ok(
            {
                "robotTaskCode": robot_task_code,
                "accepted": record.accepted,
                "duplicate": record.duplicate,
                "rejection": record.rejection,
                "taskStatus": task.status,
                "executionFinished": task.execution_finished,
                # Robot execution result is not an inventory posting.
                "stockPosted": False,
            }
        )

    @router.post(resource_path)
    async def reporter_resource(request: Request) -> JSONResponse:
        """2.2.2 resource request (RCS -> WMS)."""
        path = request.url.path
        _injector(request).apply(path)
        injected = _injector(request).error_for(path)
        if injected:
            return _err(injected[0], injected[1])

        try:
            body = await _read_body(request)
        except MockProtocolError as exc:
            return _err(exc.code, exc.message)

        robot_task_code = body.get("robotTaskCode")
        apply_type = body.get("applyType")
        resource_type = body.get("resourceType")

        if not robot_task_code or not apply_type or not resource_type:
            return _err(
                protocol.ERR_DATA_VALIDATION,
                "robotTaskCode, applyType and resourceType are required",
            )

        known_apply_types = {
            "APPLY_SITE",
            "APPLY_BIN",
            "APPLY_PTL_BIN",
            "APPLY_CARRIER",
            "APPLY_DERIVE_BIN",
            "APPLY_CTU_TRANS_AUTO_BIN",
        }
        if apply_type not in known_apply_types:
            return _err(
                protocol.ERR_DATA_VALIDATION, f"unknown applyType {apply_type!r}"
            )

        known_resource_types = {"CARRIER", "SITE", "ZONE"}
        if resource_type not in known_resource_types:
            return _err(
                protocol.ERR_DATA_VALIDATION, f"unknown resourceType {resource_type!r}"
            )

        state = _state(request)
        state.resource_calls.append(body)

        decision = state.resource_decision
        return _ok({"type": decision.type, "code": decision.code})

    return router


# Default router (module import convenience); the app builds its own router so
# the configured paths always win.
router = build_router(
    "/api/robot/reporter/task", "/api/robot/reporter/resource"
)
