"""按仓储任务授权检索人员。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect

ID = {"type": "integer", "minimum": 1}
ASSIGNMENT = {"account_id": ID, "expected_assignee": {"type": ["string", "null"], "maxLength": 64}}


def register(registry):
    registry.register(CapabilityContract(
        capability_id="CAP-OPS-003", name="查询任务可选执行人",
        description="覆盖整单仓库、货主和所需操作权限的人员。调用人另需分派或接管权。",
        input_schema={"type": "object", "required": ["task_id"], "additionalProperties": False,
            "properties": {"task_id": ID, "account_id": ID, "search": {"type": "string", "maxLength": 120},
                           "offset": {"type": "integer", "minimum": 0}, "limit": {**ID, "maximum": 100}}},
        output_schema={"type": "object", "required": ["rows", "total"],
            "properties": {"rows": {"type": "array", "items": {"type": "object",
                "required": ["id", "code", "name"], "properties": {"id": ID, "code": {"type": "string"},
                                                                    "name": {"type": "string"}}}},
                           "total": {"type": "integer"}}},
        permissions=("task.read",), effects=("read:task_executor",),
        completion_semantics=Completion.SYNC, side_effect_level=SideEffect.READ,
        preconditions=("任务完整可见，另需任务分派或接管权",),
        idempotency="只读", audit_events=(), error_codes=("PERMISSION_DENIED", "VALIDATION_ERROR"),
        documentation_ref="help/capabilities/cap-task-008-assign-task.md"))
