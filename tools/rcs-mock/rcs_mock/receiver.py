"""WMS-side receiver simulator.

The vendor document defines RCS -> WMS callbacks whose paths are configurable.
This module simulates the WMS end so contract tests can exercise duplicate,
out-of-order and lost callbacks.

Crucially, receiving ``TASK_COMPLETE`` / a ``FINISHED`` execution result does
NOT post stock. The receiver records events and reports an explicit
``stockPosted: false`` so no caller can mistake robot completion for inventory
posting.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rcs_mock import protocol
from rcs_mock.protocol import Envelope, MockProtocolError
from rcs_mock.store import CallbackRecord

router = APIRouter()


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


@router.post("/api/robot/reporter/task")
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

    if record.accepted:
        if stage == protocol.STAGE_TASK_START:
            state.transition(task, protocol.TASK_EXECUTING, source="callback")
        elif stage == protocol.STAGE_TASK_COMPLETE:
            state.transition(task, protocol.TASK_FINISHED, source="callback")
            task.execution_finished = True
        elif stage == protocol.STAGE_TASK_CANCEL:
            state.transition(task, protocol.TASK_CANCELLED, source="callback")

    return _ok(
        {
            "robotTaskCode": robot_task_code,
            "accepted": record.accepted,
            "duplicate": record.duplicate,
            "rejection": record.rejection,
            "taskStatus": task.status,
            # Robot execution result is not an inventory posting.
            "stockPosted": False,
        }
    )


@router.post("/api/robot/reporter/resource")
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
