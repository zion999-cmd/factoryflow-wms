"""仓库货主整批切换。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.kitting import BASE, CODE, ID, QTY, shape
from factoryflow.services import opening as svc


def many(row):
    return {"type": "array", "minItems": 1, "maxItems": 2000, "items": shape(row)}


PROOF = {"type": "string", "minLength": 1, "maxLength": 128}
CONTROL = {"sku": CODE, "uom": CODE, "qty": QTY, "held": QTY, "reserved": QTY}
ROW = {
    **CONTROL,
    "line": CODE,
    "location": CODE,
    "quality": {"type": "string", "enum": ["AVAILABLE", "QUARANTINE", "BLOCKED"]},
    "quality_ref": CODE,
    **{
        k: {"type": "string", "maxLength": 64}
        for k in (
            "lot",
            "expiry",
            "serial",
            "hu",
            "reason",
            "responsible",
            "freeze_ref",
            "order_no",
            "order_line",
        )
    },
}
BODY = {
    **BASE,
    "warehouse": CODE,
    "owner": CODE,
    "source": CODE,
    "snapshot": CODE,
    "cutoff": CODE,
    "stop_proof": PROOF,
    "restore_proof": PROOF,
    "handover": PROOF,
    "other_open": {"type": "integer", "enum": [0]},
    "rows": many(ROW),
    "controls": many(CONTROL),
}
DIGEST = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
SUMMARY = {"count": ID, "digest": DIGEST, "controls": many(CONTROL)}
RESULT = {**SUMMARY, "posting_id": ID, "status": CODE}


def register(registry):
    for key, name, params, result, rights in (
        (svc.PREVIEW, "预演期初库存与未结责任", shape(BODY), shape(SUMMARY), svc.READ),
        (
            svc.KEY,
            "独立审批后确认截止并建立期初库存",
            shape({**BODY, "digest": DIGEST}, {"observed": PROOF}),
            shape(RESULT),
            svc.WRITE,
        ),
        (
            svc.TRACE,
            "核对期初凭证与原始流水",
            shape(BASE),
            shape({"posted": {"type": "boolean"}}, {"receipt": {"type": "object"}}),
            svc.READ,
        ),
    ):
        write = key == svc.KEY
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=name,
                description=name + "。限本仓与本货主，按来源行和物料基本单位核实。",
                input_schema=params,
                output_schema=result,
                permissions=rights,
                effects=("write:stock", "write:hold", "write:reservation")
                if write
                else ("read:stock",),
                side_effect_level=SideEffect.HIGH_RISK if write else SideEffect.READ,
                approval_scope_fields=svc.FIELDS if write else (),
                preconditions=("未结责任必须可证明，禁止重复建账。",),
                idempotency="原命令重放、审批核销及仓货主唯一过账" if write else "只读",
                completion_semantics=Completion.SYNC,
                audit_events=("opening.posted",) if write else (),
                error_codes=("VALIDATION_ERROR", "CONFLICT", "PERMISSION_DENIED"),
                documentation_ref="help/capabilities/opening.md",
            )
        )


def handlers(db, scope, context):
    return {
        svc.PREVIEW: lambda data: svc.preview(db, scope, context, data),
        svc.KEY: lambda data: svc.execute(db, scope, context, data),
        svc.TRACE: lambda data: svc.trace(db, scope, data),
    }
