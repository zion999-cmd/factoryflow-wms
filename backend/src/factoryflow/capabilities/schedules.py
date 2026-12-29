"""值守服务只能按数据库签发的当前票据执行。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.kitting import shape
from factoryflow.services import duty

ID = {"type": "integer", "minimum": 1}
VER = {"type": "integer", "minimum": 0}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
WHY = {"type": "string", "pattern": r"\S", "maxLength": 160}
PAGE = {"offset": VER}
SCOPE = dict(warehouse_id=ID, owner_id=ID, kind={"enum": [k for k in duty.KINDS if k not in duty.REPORTS]})
WORKER = dict(SCOPE, kind={"enum": list(duty.KINDS)})
POLICY = dict(
    source_id=ID,
    worker_id=ID,
    version=VER,
    minutes={**ID, "maximum": 10080},
    dispatch={"type": "boolean"},
)
DAY = {**ID, "maximum": 3660}
OPTIONS = dict(
    cycle=shape(dict(A=DAY, B=DAY, C=DAY, UNCLASSIFIED=DAY, short={"type": "boolean"}))
)
TICKET = dict(schedule_id=ID, version=ID)


def action(name, fields=None, optional=None):
    return shape({**SCOPE, "action": {"const": name}, **(fields or {})}, optional)


def variants(*values):
    return {"type": "object", "oneOf": list(values)}


SPECS = [
    (
        "查看值守排程与发布影响",
        variants(
            action("list", optional=PAGE),
            action("history", dict(schedule_id=ID), PAGE),
            action("sources", optional=PAGE),
            action("workers", optional=PAGE),
            action("preview", POLICY, OPTIONS),
        ),
        "schedule.read",
        "read:duty_schedule",
    ),
    (
        "发布、暂停或补跑值守",
        variants(
            action("publish", dict(**POLICY, digest=HASH, reason=WHY), OPTIONS),
            action("pause", dict(**TICKET, reason=WHY)),
            action("resume", dict(**TICKET, reason=WHY)),
        ),
        "schedule.manage",
        "write:duty_schedule",
    ),
    ("领取到期值守票据", shape(WORKER), "schedule.run", "read:duty_ticket"),
    (
        "按票据执行到期值守",
        shape(dict(**WORKER, **TICKET)),
        "schedule.run",
        "write:duty_record",
    ),
    (
        "确认整位盘点建议并冻结",
        shape(
            dict(
                SCOPE,
                kind={"const": "cycle"},
                **TICKET,
                digest=HASH,
                plan_no={**WHY, "maxLength": 64},
                reason=WHY,
            )
        ),
        "count.write",
        "write:count_plan",
    ),
]


def receipt_actions(n):
    schema = SPECS[n - 1][1]
    if "oneOf" in schema:
        return tuple(v["properties"]["action"]["const"] for v in schema["oneOf"])
    return ({3: "poll", 4: "tick", 5: "open_count"}[n],)


def register(registry):
    for n, (title, params, right, effect) in enumerate(SPECS, 1):
        write = n in (2, 4, 5)
        registry.register(
            CapabilityContract(
                capability_id=f"CAP-SCH-{n:03}",
                name=title,
                description=title
                + "。按仓库、货主与来源业务权核实，禁止代替现场实绩。",
                input_schema=params,
                output_schema=shape(
                    {"action": {"type": "string"}, "data": {"type": "object"}}
                ),
                permissions=tuple(sorted(duty.rights(5, {"kind": "cycle"})))
                if n == 5
                else (right,),
                effects=(effect, "write:stock_held", "write:duty_record")
                if n == 5
                else (effect,),
                side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
                completion_semantics=Completion.SYNC,
                preconditions=("专用限域服务。" if n in (3, 4) else "本人岗位操作。",),
                idempotency="命令号与值守版本" if write else "只读",
                error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
                audit_events=("duty.recorded",) if write else (),
                documentation_ref="help/capabilities/schedules.md",
            )
        )


def handlers(db, scope, context):
    return {
        f"CAP-SCH-{n:03}": lambda p, n=n: duty.handle(db, scope, context, n, p)
        for n in range(1, 6)
    }
