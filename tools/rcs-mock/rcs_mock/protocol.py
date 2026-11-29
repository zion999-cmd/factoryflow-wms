"""Wire-level protocol helpers: envelope, error codes, header validation.

Provenance of every rule below is recorded in
``docs/research/rcs-v44-contract-mapping.md``. Anything not stated by the
vendor document is marked ASSUMPTION and must not be called "vendor standard".
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- generic message codes (vendor document, section 1.7) -------------------
SUCCESS = "SUCCESS"
ERR_INTERNAL = "Err_Internal"
ERR_DATA_VALIDATION = "Err_DataValidationFailed"
ERR_REQUEST_DUPLICATE = "Err_RequestDuplicate"
ERR_INVALID_VERSION = "Err_InvalidVersion"

# --- task submit codes ------------------------------------------------------
ERR_TASK_TYPE_NOT_SUPPORT = "Err_TaskTypeNotSupport"
ERR_ROBOT_GROUPS_NOT_MATCH = "Err_RobotGroupsNotMatch"
ERR_ROBOT_CODE_NOT_MATCH = "Err_RobotCodeNotMatch"
ERR_TARGET_ROUTE_ERROR = "Err_TargetRouteError"

# --- query / cancel / continue ---------------------------------------------
ERR_TASK_CODE_NOT_FOUND = "Err_TaskCodeNotFound"
ERR_TASK_NOT_FOUND = "Err_TaskNotFound"

# --- carrier bind / unbind -------------------------------------------------
ERR_TASK_FOUND = "Err_TaskFound"
ERR_BOUND = "Err_Bound"

# --- header limits from the vendor document --------------------------------
HEADER_REQUEST_ID = "x-lr-request-id"
HEADER_APP_KEY = "x-lr-appkey"
HEADER_TRACE_ID = "x-lr-trace-id"
HEADER_VERSION = "x-lr-version"
HEADER_SOURCE = "x-lr-source"
HEADER_AUTHORIZATION = "authorization"

MAX_REQUEST_ID_BYTES = 16  # vendor document: X-lr-request-id, max 16 bytes
MAX_TRACE_ID_BYTES = 32
MAX_SOURCE_BYTES = 32
MAX_APP_KEY_BYTES = 32

# --- task status vocabulary (vendor document, section 2.1.16) --------------
TASK_QUEUE = "QUEUE"
TASK_WAIT = "WAIT"
TASK_EXECUTING = "EXECUTING"
TASK_MANUALED = "MANUALED"
TASK_FINISHED = "FINISHED"
TASK_CANCELLED = "CANCELLED"

KNOWN_TASK_STATUSES = frozenset(
    {TASK_QUEUE, TASK_WAIT, TASK_EXECUTING, TASK_MANUALED, TASK_FINISHED, TASK_CANCELLED}
)
TERMINAL_TASK_STATUSES = frozenset({TASK_MANUALED, TASK_FINISHED, TASK_CANCELLED})

# --- callback stages (vendor document, section 2.2.1) ---------------------
STAGE_TASK_START = "TASK_START"
STAGE_GET_CARRIER = "GET_CARRIER"
STAGE_LEAVE_START_POS = "LEAVE_START_POS"
STAGE_TASK_COMPLETE = "TASK_COMPLETE"
STAGE_TASK_INTERRUPT = "TASK_INTERRUPT"
STAGE_APPLY_BEFORE_PUT = "APPLY_BEFORE_PUT"
STAGE_TASK_CANCEL = "TASK_CANCEL"

KNOWN_STAGES = frozenset(
    {
        STAGE_TASK_START,
        STAGE_GET_CARRIER,
        STAGE_LEAVE_START_POS,
        STAGE_TASK_COMPLETE,
        STAGE_TASK_INTERRUPT,
        STAGE_APPLY_BEFORE_PUT,
        STAGE_TASK_CANCEL,
    }
)

# Stages that may legitimately occur more than once inside one task.
REPEATABLE_STAGES = frozenset({STAGE_GET_CARRIER, STAGE_LEAVE_START_POS})


class MockProtocolError(Exception):
    """A protocol-level rejection carrying a vendor message code."""

    def __init__(self, code: str, message: str, http_status: int = 200):
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(f"{code}: {message}")


@dataclass(slots=True)
class Envelope:
    """The vendor response body: code + message + optional data."""

    code: str = SUCCESS
    message: str = "成功"
    data: dict | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)

    def body(self) -> dict:
        out: dict = {"code": self.code, "message": self.message}
        if self.data is not None:
            out["data"] = self.data
        return out


def validate_request_id(value: str | None) -> str:
    """``X-lr-request-id`` is required and limited to 16 bytes (UTF-8)."""
    if not value:
        raise MockProtocolError(ERR_DATA_VALIDATION, "X-lr-request-id is required")
    if len(value.encode("utf-8")) > MAX_REQUEST_ID_BYTES:
        raise MockProtocolError(
            ERR_DATA_VALIDATION,
            f"X-lr-request-id exceeds {MAX_REQUEST_ID_BYTES} bytes",
        )
    return value


def validate_optional_header(value: str | None, name: str, limit: int) -> str | None:
    if value is None:
        return None
    if len(value.encode("utf-8")) > limit:
        raise MockProtocolError(
            ERR_DATA_VALIDATION, f"{name} exceeds {limit} bytes"
        )
    return value


def is_known_status(value: str) -> bool:
    return value in KNOWN_TASK_STATUSES
