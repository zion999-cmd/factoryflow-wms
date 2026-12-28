"""Scoped replenishment reads and attended physical handovers."""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.kitting import ID, CODE, QTY, shape
from factoryflow.services.replenishment_guard import READ, POST

PAGE = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
    "offset": {"type": "integer", "minimum": 0},
    "owner_id": ID,
}
LIST = {
    "type": "object",
    "oneOf": [
        shape(
            {"action": {"type": "string", "const": "list_rules"}, "warehouse_id": ID},
            {**PAGE, "search": {"type": "string", "maxLength": 120}, "rule_id": ID},
        ),
        shape(
            {"action": {"type": "string", "const": "list_tasks"}, "rule_id": ID},
            {**PAGE, "warehouse_id": ID},
        ),
    ],
}
MOVE = shape(
    {"task_id": ID, "task_no": CODE, "source": CODE, "target": CODE, "qty": QTY}
)


def register(registry):
    for key, title, schema, rights, write in [
        ("CAP-IE-006", "补货策略和交接任务查询", LIST, READ, False),
        ("CAP-IE-007", "确认补货或退回储备位的实物移交", MOVE, POST, True),
    ]:
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "，按授权范围核实原策略与任务。",
                permissions=rights,
                input_schema=schema,
                output_schema={
                    "type": "object",
                    "required": ["action", "task", "moved"]
                    if write
                    else ["action", "rows", "total"],
                },
                side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
                effects=("write:task", "write:stock")
                if write
                else ("read:task", "read:stock"),
                preconditions=(
                    "本人核实任务号、来源、目标和实物数量。"
                    if write
                    else "按授权仓库和货主查询。",
                ),
                completion_semantics=Completion.SYNC,
                idempotency="命令号和任务状态" if write else "只读",
                error_codes=(
                    "VALIDATION_ERROR",
                    "CONFLICT",
                    "PERMISSION_DENIED",
                    "SCOPE_VIOLATION",
                ),
                audit_events=("replenishment.task_confirmed",) if write else (),
                documentation_ref="help/capabilities/cap-ie-001-replenishment.md",
            )
        )
