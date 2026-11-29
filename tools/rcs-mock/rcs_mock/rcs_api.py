"""RCS-side endpoints: the surface a WMS calls on Hikrobot RCS.

Paths follow the vendor document. Status and error semantics that the vendor
document does not define are marked ``ASSUMPTION`` in
``docs/research/rcs-v44-contract-mapping.md`` and must not be called "vendor
standard behaviour".
"""

from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rcs_mock import protocol
from rcs_mock.auth import AuthorizationError, parse_authorization
from rcs_mock.protocol import Envelope, MockProtocolError
from rcs_mock.store import RouteStep, RobotTask

router = APIRouter()


def _state(request: Request):
    return request.app.state.mock


def _injector(request: Request):
    return request.app.state.injector


def _headers(request: Request) -> dict[str, str]:
    if getattr(request.app.state, "auth_enabled", False):
        # Only the documented header *shape* is checked; HMAC verification is
        # intentionally not implemented (see rcs_mock/auth.py).
        try:
            parse_authorization(request.headers.get(protocol.HEADER_AUTHORIZATION))
        except AuthorizationError as exc:
            raise MockProtocolError(protocol.ERR_DATA_VALIDATION, str(exc)) from exc
    request_id = protocol.validate_request_id(request.headers.get(protocol.HEADER_REQUEST_ID))
    trace = protocol.validate_optional_header(
        request.headers.get(protocol.HEADER_TRACE_ID), "X-lr-trace-id", protocol.MAX_TRACE_ID_BYTES
    )
    protocol.validate_optional_header(
        request.headers.get(protocol.HEADER_SOURCE), "X-lr-source", protocol.MAX_SOURCE_BYTES
    )
    protocol.validate_optional_header(
        request.headers.get(protocol.HEADER_APP_KEY), "X-lr-appkey", protocol.MAX_APP_KEY_BYTES
    )
    out = {protocol.HEADER_REQUEST_ID: request_id}
    if trace:
        out[protocol.HEADER_TRACE_ID] = trace
    version = request.headers.get(protocol.HEADER_VERSION)
    if version:
        out[protocol.HEADER_VERSION] = version
    return out


def _json_headers(headers: dict[str, str]) -> dict[str, str]:
    return {"Content-Type": "application/json;charset=UTF-8", **headers}


def _ok(data: dict | None, headers: dict[str, str]) -> JSONResponse:
    env = Envelope(data=data)
    return JSONResponse(env.body(), status_code=200, headers=_json_headers(headers))


def _err(code: str, message: str, headers: dict[str, str]) -> JSONResponse:
    env = Envelope(code=code, message=message)
    return JSONResponse(env.body(), status_code=200, headers=_json_headers(headers))


def _fingerprint(body: dict) -> str:
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, default=str).encode()
    ).hexdigest()


async def _read_body(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MockProtocolError(protocol.ERR_DATA_VALIDATION, f"invalid JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise MockProtocolError(
            protocol.ERR_DATA_VALIDATION,
            "request body must be a JSON object (arrays are not allowed)",
        )
    return body


# --------------------------------------------------------------------------
# 2.1.2 task submit
# --------------------------------------------------------------------------
@router.post("/api/robot/controller/task/submit")
async def submit_task(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    request_id = headers[protocol.HEADER_REQUEST_ID]
    state = _state(request)
    fingerprint = _fingerprint(body)

    # Idempotent replay (ASSUMPTION: the vendor document declares submit
    # idempotent but does not spell out the replay response).
    if request_id in state.request_log:
        stored_fingerprint, stored_body = state.request_log[request_id]
        if stored_fingerprint != fingerprint:
            return _err(
                protocol.ERR_REQUEST_DUPLICATE,
                "X-lr-request-id already used with different content",
                headers,
            )
        return JSONResponse(stored_body, status_code=200, headers=_json_headers(headers))

    task_type = body.get("taskType")
    if not task_type:
        return _err(protocol.ERR_DATA_VALIDATION, "taskType is required", headers)
    if task_type != "PF-LMR-COMMON":
        return _err(
            protocol.ERR_TASK_TYPE_NOT_SUPPORT,
            f"taskType {task_type!r} is not configured on this mock",
            headers,
        )

    route = body.get("targetRoute")
    if not isinstance(route, list) or not route:
        return _err(protocol.ERR_TARGET_ROUTE_ERROR, "targetRoute must be a non-empty array", headers)

    steps: list[RouteStep] = []
    for raw in route:
        if not isinstance(raw, dict) or not raw.get("type") or not raw.get("code"):
            return _err(
                protocol.ERR_TARGET_ROUTE_ERROR,
                "each targetRoute entry needs type and code",
                headers,
            )
        steps.append(
            RouteStep(
                type=raw["type"],
                code=str(raw["code"]),
                autoStart=int(raw.get("autoStart", 1)),
                operation=raw.get("operation"),
            )
        )

    robot_codes = body.get("robotCode")
    if isinstance(robot_codes, str):
        robot_codes = [c.strip() for c in robot_codes.split(",") if c.strip()]
    elif not isinstance(robot_codes, list):
        robot_codes = []

    robot_type = body.get("robotType")
    if robot_type and robot_type not in ("GROUPS", "ROBOTS"):
        return _err(
            protocol.ERR_ROBOT_GROUPS_NOT_MATCH,
            f"robotType {robot_type!r} is not supported",
            headers,
        )

    carrier_speed = body.get("carrierSpeedScale")
    if carrier_speed is not None and not (0 < float(carrier_speed) <= 1):
        return _err(
            protocol.ERR_DATA_VALIDATION,
            "carrierSpeedScale must be within (0, 1]",
            headers,
        )

    robot_task_code = body.get("robotTaskCode") or state.next_task_code()
    if robot_task_code in state.tasks:
        return _err(
            protocol.ERR_REQUEST_DUPLICATE,
            f"robotTaskCode {robot_task_code!r} already exists",
            headers,
        )

    task = RobotTask(
        robot_task_code=robot_task_code,
        task_type=task_type,
        target_route=steps,
        request_id=request_id,
        init_priority=body.get("initPriority"),
        deadline=body.get("deadline"),
        expected_start_time=body.get("expectedStartTime"),
        carrier_speed_scale=carrier_speed,
        robot_type=robot_type,
        robot_codes=robot_codes,
        interrupt=body.get("interrupt"),
        group_code=body.get("groupCode"),
        extra=body.get("extra"),
        single_robot_code=robot_codes[0] if robot_codes else None,
    )
    state.tasks[robot_task_code] = task

    payload = Envelope(data={"robotTaskCode": robot_task_code, "extra": None}).body()
    state.request_log[request_id] = (fingerprint, payload)
    return JSONResponse(payload, status_code=200, headers=_json_headers(headers))


# --------------------------------------------------------------------------
# 2.1.16 task query
# --------------------------------------------------------------------------
@router.post("/api/robot/controller/task/query")
async def query_task(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    code = body.get("robotTaskCode")
    if not code:
        return _err(protocol.ERR_DATA_VALIDATION, "robotTaskCode is required", headers)

    state = _state(request)
    task = state.get_task(code)
    if task is None:
        return _err(protocol.ERR_TASK_CODE_NOT_FOUND, f"task {code!r} not found", headers)

    data = task.to_query_data()
    if _injector(request).is_inconsistent(path):
        # Deliberately disagree with the callback log to exercise reconciliation.
        data["taskStatus"] = protocol.TASK_EXECUTING
        data["extra"] = {"mockInconsistent": True}

    return _ok(data, headers)


# --------------------------------------------------------------------------
# 2.1.4 task cancel
# --------------------------------------------------------------------------
@router.post("/api/robot/controller/task/cancel")
async def cancel_task(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    code = body.get("robotTaskCode")
    if not code:
        return _err(protocol.ERR_DATA_VALIDATION, "robotTaskCode is required", headers)

    state = _state(request)
    task = state.get_task(code)
    if task is None:
        # Vendor document: after Err_TaskNotFound do not retry cancel.
        return _err(protocol.ERR_TASK_NOT_FOUND, f"task {code!r} not found", headers)

    if task.status == protocol.TASK_CANCELLED:
        # Idempotent repeat cancel.
        return _ok({"robotTaskCode": task.robot_task_code, "taskStatus": task.status}, headers)

    if task.status in (protocol.TASK_FINISHED, protocol.TASK_MANUALED):
        # ASSUMPTION: the vendor document does not define the cancel/finish race.
        return _ok(
            {
                "robotTaskCode": task.robot_task_code,
                "taskStatus": task.status,
                "cancelled": False,
                "note": "task already terminal; cancel is a no-op",
            },
            headers,
        )

    state.transition(task, protocol.TASK_CANCELLED, source="cancel")
    task.cancelled_reason = body.get("reason")
    return _ok(
        {"robotTaskCode": task.robot_task_code, "taskStatus": task.status, "cancelled": True},
        headers,
    )


# --------------------------------------------------------------------------
# 2.1.3 task continue
# --------------------------------------------------------------------------
@router.post("/api/robot/controller/task/extend/continue")
async def continue_task(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    code = body.get("robotTaskCode")
    if not code:
        return _err(protocol.ERR_DATA_VALIDATION, "robotTaskCode is required", headers)

    state = _state(request)
    task = state.get_task(code)
    if task is None:
        return _err(protocol.ERR_TASK_NOT_FOUND, f"task {code!r} not found", headers)

    # ASSUMPTION: the vendor document says repeated continue on the executing
    # step is idempotent but does not define continuing a terminal task.
    if task.status in protocol.TERMINAL_TASK_STATUSES:
        return _err(
            protocol.ERR_DATA_VALIDATION,
            f"task {code!r} is terminal ({task.status}); cannot continue",
            headers,
        )

    requested_seq = body.get("sequence", body.get("currentSeq"))
    if requested_seq is not None:
        try:
            requested_seq = int(requested_seq)
        except (TypeError, ValueError):
            return _err(protocol.ERR_DATA_VALIDATION, "sequence must be an integer", headers)
        if requested_seq not in (task.current_seq, task.current_seq + 1):
            return _err(
                protocol.ERR_DATA_VALIDATION,
                f"sequence {requested_seq} is not reachable from {task.current_seq}",
                headers,
            )
        # Idempotent: repeating the current sequence does not double-advance.
        if requested_seq == task.current_seq + 1 and task.current_seq < len(task.target_route):
            task.current_seq = requested_seq

    state.transition(task, protocol.TASK_EXECUTING, source="continue")
    return _ok(
        {
            "robotTaskCode": task.robot_task_code,
            "taskStatus": task.status,
            "currentSeq": task.current_seq,
        },
        headers,
    )


# --------------------------------------------------------------------------
# 2.1.10 / 2.1.11 carrier bind & unbind
# --------------------------------------------------------------------------
@router.post("/api/robot/controller/carrier/bind")
async def bind_carrier(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    carrier = body.get("carrierCode")
    site = body.get("siteCode")
    if not carrier or not site:
        return _err(
            protocol.ERR_DATA_VALIDATION, "carrierCode and siteCode are required", headers
        )

    state = _state(request)
    if state.active_tasks_for_carrier(carrier):
        return _err(
            protocol.ERR_TASK_FOUND,
            f"carrier {carrier!r} or its site has an active task",
            headers,
        )

    current = state.bindings.get(carrier)
    if current is not None and current != site:
        return _err(
            protocol.ERR_BOUND,
            f"carrier {carrier!r} is already bound to {current!r}",
            headers,
        )

    state.bindings[carrier] = site
    return _ok({"extra": None, "carrierCode": carrier, "siteCode": site}, headers)


@router.post("/api/robot/controller/carrier/unbind")
async def unbind_carrier(request: Request) -> JSONResponse:
    path = request.url.path
    _injector(request).apply(path)
    injected = _injector(request).error_for(path)
    if injected:
        return _err(injected[0], injected[1], {})

    try:
        headers = _headers(request)
        body = await _read_body(request)
    except MockProtocolError as exc:
        return _err(exc.code, exc.message, {})

    carrier = body.get("carrierCode")
    site = body.get("siteCode")
    if not carrier and not site:
        return _err(
            protocol.ERR_DATA_VALIDATION,
            "at least one of carrierCode / siteCode is required",
            headers,
        )

    state = _state(request)
    if carrier and state.active_tasks_for_carrier(carrier):
        return _err(
            protocol.ERR_TASK_FOUND,
            f"carrier {carrier!r} has an active task",
            headers,
        )

    if carrier:
        bound_site = state.bindings.get(carrier)
        if bound_site is None:
            # Vendor document: unbinding an unbound carrier is a repeated unbind.
            return _ok({"extra": None, "alreadyUnbound": True}, headers)
        if site and site != bound_site:
            return _err(
                protocol.ERR_BOUND,
                f"site {site!r} is bound to a different carrier",
                headers,
            )
        state.bindings.pop(carrier, None)
        return _ok({"extra": None, "carrierCode": carrier, "siteCode": bound_site}, headers)

    # Only siteCode given: find the carrier currently bound to that site.
    for bound_carrier, bound_site in list(state.bindings.items()):
        if bound_site == site:
            state.bindings.pop(bound_carrier, None)
            return _ok({"extra": None, "carrierCode": bound_carrier, "siteCode": site}, headers)

    return _ok({"extra": None, "alreadyUnbound": True}, headers)
