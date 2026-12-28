"""增值任务操作和证据。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.kitting import BASE, ID, CODE, QTY, shape
from factoryflow.services import vas

TEXT = {"type": "string", "minLength": 1, "maxLength": 200}


def action(name, fields, optional=None):
    return shape(
        {**BASE, "action": {"type": "string", "const": name}, **fields}, optional
    )


TASK = {"task_id": ID, "version": ID}
ROW = {"identity_id": ID, "qty": QTY}
OBSERVED = shape({"sku": CODE, "qty": QTY}, {"lot": CODE, "hu": CODE, "serial": CODE})
FINISH = {
    **TASK,
    "evidence": TEXT,
    "location": CODE,
    "observed": {"type": "array", "minItems": 1, "maxItems": 30, "items": OBSERVED},
}
SEARCH = shape(
    BASE,
    {
        "search": CODE,
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "offset": {"type": "integer", "minimum": 0, "maximum": 1000000},
        "open_only": {"type": "boolean"},
    },
)
BOOK = {
    "type": "object",
    "oneOf": [
        action(
            "book",
            {
                "number": {"type": "string", "maxLength": 36, "minLength": 1},
                "operation": {"enum": ["label", "check", "bundle", "repack"]},
                "location_id": ID,
                "instruction": TEXT,
                "rows": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "items": shape(ROW),
                },
            },
            {"target_id": ID},
        ),
        action("cancel", {**TASK, "reason": TEXT}),
    ],
}
WORK = {
    "type": "object",
    "oneOf": [
        action("claim", TASK),
        action("problem", {**TASK, "reason": TEXT}),
        action("finish", FINISH, {"label": {**TEXT, "maxLength": 800}}),
    ],
}
PACK = action("pack", {**FINISH, "target": CODE})
SPECS = {
    "CAP-VAS-001": ("增值作业与实绩", vas.READ, SEARCH, ("read:task",), ()),
    "CAP-VAS-002": (
        "下达或取消增值任务",
        vas.BOOK,
        BOOK,
        ("write:task",),
        ("vas.book", "vas.cancel"),
    ),
    "CAP-VAS-003": (
        "认领、报告异常或登记贴标检查",
        vas.WORK,
        WORK,
        ("write:task",),
        ("vas.claim", "vas.problem", "vas.finish"),
    ),
    "CAP-VAS-004": (
        "同位换装或简单组合",
        vas.PACK,
        PACK,
        ("write:task", "write:stock", "write:handling_unit"),
        ("vas.pack",),
    ),
}


def register(registry):
    for key, (title, rights, params, effects, events) in SPECS.items():
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "，以现场复核和任务实绩为准。",
                input_schema=params,
                output_schema={
                    "type": "object",
                    "required": ["task_id", "state", "version"]
                    if events
                    else ["rows", "total"],
                },
                preconditions=("同仓同货主同位可用实物，执行人本人核实。",),
                permissions=rights,
                effects=effects,
                side_effect_level=SideEffect.WRITE if events else SideEffect.READ,
                idempotency="任务编号、命令与版本" if events else "只读",
                completion_semantics=Completion.SYNC,
                error_codes=("VALIDATION_ERROR", "CONFLICT", "PERMISSION_DENIED"),
                audit_events=events,
                documentation_ref="help/capabilities/vas.md",
            )
        )


def handlers(db, scope, context):
    return {
        key: (lambda data, r=rights: vas.execute(db, scope, context, data, r))
        if events
        else (lambda data: vas.page(db, scope, data))
        for key, (_, rights, _, _, events) in SPECS.items()
    }
