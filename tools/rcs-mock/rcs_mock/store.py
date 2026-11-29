"""In-memory mock state: robot tasks, carrier bindings, callback records.

No database. This keeps the mock a pure protocol harness and guarantees it
cannot write to FactoryFlow's stock ledger.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from rcs_mock import protocol


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RouteStep:
    type: str
    code: str
    autoStart: int = 1
    operation: str | None = None


@dataclass
class RobotTask:
    robot_task_code: str
    task_type: str
    target_route: list[RouteStep]
    request_id: str
    status: str = protocol.TASK_QUEUE
    current_seq: int = 1
    single_robot_code: str | None = None
    init_priority: int | None = None
    deadline: str | None = None
    expected_start_time: str | None = None
    carrier_speed_scale: float | None = None
    robot_type: str | None = None
    robot_codes: list[str] = field(default_factory=list)
    interrupt: int | None = None
    group_code: str | None = None
    extra: dict | None = None
    warning: dict | None = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    # Set when a FINISHED callback arrives. Never a stock posting flag.
    execution_finished: bool = False
    cancelled_reason: str | None = None

    def to_query_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "robotTaskCode": self.robot_task_code,
            "taskType": self.task_type,
            "targetRoute": [
                {
                    "type": step.type,
                    "code": step.code,
                    "autoStart": step.autoStart,
                    **({"operation": step.operation} if step.operation else {}),
                }
                for step in self.target_route
            ],
            "taskStatus": self.status,
            "currentSeq": self.current_seq,
            "waring": self.warning,
            "extra": self.extra,
        }
        if self.init_priority is not None:
            data["initPriority"] = self.init_priority
        if self.deadline is not None:
            data["deadline"] = self.deadline
        if self.single_robot_code is not None:
            data["singleRobotCode"] = self.single_robot_code
        return data


@dataclass
class CallbackRecord:
    """One received RCS -> WMS callback.

    Every callback is kept, including duplicates, so duplicates can be counted
    and distinguished from legitimate repeated stages.
    """

    robot_task_code: str
    stage: str | None
    method: str | None
    single_robot_code: str | None
    values: dict | None
    received_at: str = field(default_factory=_now)
    duplicate: bool = False
    accepted: bool = False
    rejection: str | None = None


@dataclass
class ResourceDecision:
    type: str
    code: str


class MockState:
    """All mutable mock state, plus the idempotency and callback bookkeeping."""

    def __init__(self) -> None:
        self.tasks: dict[str, RobotTask] = {}
        self.bindings: dict[str, str] = {}  # carrier_code -> site_code
        self.callbacks: list[CallbackRecord] = []
        # request_id -> (fingerprint, response body) for idempotent replay
        self.request_log: dict[str, tuple[str, dict]] = {}
        # (robot_task_code, stage) -> times accepted
        self.stage_counts: dict[tuple[str, str], int] = {}
        self.resource_calls: list[dict] = []
        self.resource_decision = ResourceDecision(type="STORAGE", code="MOCK-BIN-01")
        self.faults: dict[str, Any] = {}
        self.task_seq = 0

    # -- lifecycle ---------------------------------------------------------
    def reset(self) -> None:
        self.__init__()

    # -- tasks -------------------------------------------------------------
    def next_task_code(self) -> str:
        self.task_seq += 1
        return f"MOCK-TASK-{self.task_seq:06d}"

    def get_task(self, robot_task_code: str) -> RobotTask | None:
        return self.tasks.get(robot_task_code)

    def tasks_in_status(self, status: str) -> list[RobotTask]:
        return [t for t in self.tasks.values() if t.status == status]

    def active_tasks_for_carrier(self, carrier_code: str) -> list[RobotTask]:
        return [
            t
            for t in self.tasks.values()
            if t.status not in protocol.TERMINAL_TASK_STATUSES
            and any(
                step.code == carrier_code or step.code == carrier_code
                for step in t.target_route
            )
        ]

    # -- status ------------------------------------------------------------
    @staticmethod
    def status_rank(status: str) -> int:
        """Monotonic rank for out-of-order protection.

        Terminal states rank highest; among them FINISHED outranks CANCELLED
        only for reporting, so callers must use ``is_terminal`` to decide.
        """
        ranks = {
            protocol.TASK_QUEUE: 0,
            protocol.TASK_WAIT: 1,
            protocol.TASK_EXECUTING: 2,
            protocol.TASK_MANUALED: 3,
            protocol.TASK_CANCELLED: 3,
            protocol.TASK_FINISHED: 3,
        }
        return ranks.get(status, -1)

    def transition(self, task: RobotTask, new_status: str, *, source: str) -> bool:
        """Apply a status change without regressing.

        Returns True when the status actually changed. A regression attempt
        (including any change out of a terminal state) is ignored — the vendor
        document does not define regression semantics, so this is an
        ASSUMPTION recorded in the contract mapping document.
        """
        if not protocol.is_known_status(new_status):
            raise ValueError(f"unknown task status {new_status!r}")
        if task.status in protocol.TERMINAL_TASK_STATUSES:
            return False
        if self.status_rank(new_status) < self.status_rank(task.status):
            return False
        if new_status == task.status:
            return False
        task.status = new_status
        task.updated_at = _now()
        if new_status == protocol.TASK_EXECUTING and not task.single_robot_code:
            task.single_robot_code = task.robot_codes[0] if task.robot_codes else "MOCK-AMR-01"
        return True

    # -- callbacks ---------------------------------------------------------
    def record_callback(self, record: CallbackRecord) -> CallbackRecord:
        """Record a callback, flagging duplicates.

        A duplicate is the *same* (robotTaskCode, stage) reported again for a
        stage that may not repeat. Repeatable stages (e.g. GET_CARRIER across
        multiple legs) are accepted again and counted.
        """
        stage = record.stage or ""
        key = (record.robot_task_code, stage)

        if stage not in protocol.KNOWN_STAGES:
            record.duplicate = False
            record.accepted = False
            record.rejection = "unknown_stage"
            self.callbacks.append(record)
            return record

        seen = self.stage_counts.get(key, 0)
        if seen and stage not in protocol.REPEATABLE_STAGES:
            record.duplicate = True
            record.accepted = False
            record.rejection = "duplicate_stage"
            self.callbacks.append(record)
            return record

        self.stage_counts[key] = seen + 1
        record.accepted = True
        self.callbacks.append(record)
        return record

    def callbacks_for(self, robot_task_code: str) -> list[CallbackRecord]:
        return [c for c in self.callbacks if c.robot_task_code == robot_task_code]

    def accepted_stages(self, robot_task_code: str) -> list[str]:
        return [
            c.stage
            for c in self.callbacks
            if c.robot_task_code == robot_task_code and c.accepted and c.stage
        ]
