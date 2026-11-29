"""Mock control surface (NOT part of the vendor protocol).

These endpoints exist so contract tests can drive time, inject faults and read
state deterministically. They are namespaced under ``/_mock`` and have no
counterpart in the Hikrobot RCS API.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rcs_mock import protocol
from rcs_mock.fault import Fault, describe
from rcs_mock.store import CallbackRecord

router = APIRouter(prefix="/_mock")


def _state(request: Request):
    return request.app.state.mock


def _injector(request: Request):
    return request.app.state.injector


@router.post("/reset")
def reset(request: Request) -> dict:
    state = _state(request)
    state.reset()
    _injector(request).clear()
    return {"reset": True}


@router.get("/state")
def state_view(request: Request) -> dict:
    state = _state(request)
    return {
        "tasks": {
            code: {
                "status": t.status,
                "currentSeq": t.current_seq,
                "requestId": t.request_id,
                "singleRobotCode": t.single_robot_code,
                "executionFinished": t.execution_finished,
            }
            for code, t in state.tasks.items()
        },
        "bindings": dict(state.bindings),
        "callbacks": [
            {
                "robotTaskCode": c.robot_task_code,
                "stage": c.stage,
                "method": c.method,
                "accepted": c.accepted,
                "duplicate": c.duplicate,
                "rejection": c.rejection,
            }
            for c in state.callbacks
        ],
        "resourceCalls": state.resource_calls,
        "faults": describe(state),
        "storesInventory": False,
    }


@router.post("/tasks/{robot_task_code}/status")
async def set_status(robot_task_code: str, request: Request) -> dict:
    """Drive a task to a given vendor status (test control only)."""
    body = await request.json()
    target = body.get("status")
    state = _state(request)
    task = state.get_task(robot_task_code)
    if task is None:
        return {"error": f"task {robot_task_code!r} not found"}
    if target not in protocol.KNOWN_TASK_STATUSES:
        return {"error": f"unknown status {target!r}"}
    changed = state.transition(task, target, source="mock-control")
    return {"changed": changed, "taskStatus": task.status}


@router.post("/auth")
async def set_auth(request: Request) -> dict:
    """Toggle Authorization-header checking (documented shape only)."""
    body = await request.json()
    request.app.state.auth_enabled = bool(body.get("enabled", False))
    return {"authEnabled": request.app.state.auth_enabled}


@router.post("/faults")
async def add_fault(request: Request) -> dict:
    body = await request.json()
    fault = Fault(
        kind=body["kind"],
        count=int(body.get("count", 1)),
        code=body.get("code"),
        message=body.get("message"),
        seconds=float(body.get("seconds", 0.0)),
        match=body.get("match"),
    )
    _injector(request).add(fault)
    return {"added": body["kind"]}


@router.delete("/faults")
def clear_faults(request: Request) -> dict:
    _injector(request).clear()
    return {"cleared": True}


@router.post("/callbacks/task")
async def push_callback(request: Request) -> dict:
    """Shorthand to record a callback without HTTP round-tripping through RCS."""
    body: dict[str, Any] = await request.json()
    state = _state(request)
    record = state.record_callback(
        CallbackRecord(
            robot_task_code=body.get("robotTaskCode", ""),
            stage=body.get("taskStage"),
            method=body.get("method"),
            single_robot_code=body.get("singleRobotCode"),
            values=body,
        )
    )
    return {
        "accepted": record.accepted,
        "duplicate": record.duplicate,
        "rejection": record.rejection,
    }


@router.get("/callbacks/{robot_task_code}")
def callbacks(request: Request, robot_task_code: str) -> JSONResponse:
    state = _state(request)
    rows = state.callbacks_for(robot_task_code)
    return JSONResponse(
        {
            "robotTaskCode": robot_task_code,
            "count": len(rows),
            "acceptedStages": state.accepted_stages(robot_task_code),
            "records": [
                {
                    "stage": c.stage,
                    "method": c.method,
                    "accepted": c.accepted,
                    "duplicate": c.duplicate,
                    "rejection": c.rejection,
                }
                for c in rows
            ],
        }
    )
