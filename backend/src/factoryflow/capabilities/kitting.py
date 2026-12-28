"""组合转换和库存追溯。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import kitting as service

ID = {"type": "integer", "minimum": 1, "maximum": 2147483647}
CODE = {"type": "string", "minLength": 1, "maxLength": 64}
QTY = {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"}
BASE = {"warehouse_id": ID, "owner_id": ID}
ROW = {
    "location_id": ID,
    "location": CODE,
    "sku": CODE,
    "uom": CODE,
    "lot": {"type": "string", "maxLength": 64},
    "qty": QTY,
    "version": ID,
}


def shape(fields, optional=None):
    return dict(
        type="object",
        properties={**fields, **(optional or {})},
        required=list(fields),
        additionalProperties=False,
    )


PLAN = shape(
    {
        **BASE,
        "action": {"type": "string", "enum": ["assemble", "disassemble", "reverse"]},
        "kit": shape({**ROW, "product_id": ID}, {"source": ID}),
        "components": {
            "type": "array",
            "minItems": 2,
            "maxItems": 50,
            "items": shape({**ROW, "identity_id": ID, "loss": QTY}),
        },
        "basis": {"type": "string", "minLength": 1, "maxLength": 200},
    },
    {"observed": {"type": "string", "minLength": 1, "maxLength": 200}},
)
SEARCH = shape(
    BASE,
    {
        "lot": CODE,
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "offset": {"type": "integer", "minimum": 0, "maximum": 1000000},
    },
)


def register(registry):
    for key, title, write in (
        ("CAP-KIT-001", "组拆套批次与流水追溯", False),
        (service.KEY, "实际组套、拆套或完整撤销", True),
    ):
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "。按仓库、货主和原始组合批次核对。",
                input_schema=PLAN if write else SEARCH,
                output_schema=shape(
                    {
                        "action": CODE,
                        "sku": CODE,
                        "lot": CODE,
                        "posting_id": ID,
                        "qty": QTY,
                        "status": CODE,
                    }
                )
                if write
                else shape({"rows": {"type": "array"}, "total": {"type": "integer"}}),
                preconditions=("按仓库与货主授权，转换须先审批并另行核实现场。",),
                permissions=service.WRITE if write else service.READ,
                effects=("write:stock",) if write else ("read:stock",),
                side_effect_level=SideEffect.HIGH_RISK if write else SideEffect.READ,
                approval_scope_fields=service.FIELDS if write else (),
                idempotency="审批核销、业务批次与命令号" if write else "只读",
                completion_semantics=Completion.SYNC,
                audit_events=("kit.posted",) if write else (),
                error_codes=("VALIDATION_ERROR", "CONFLICT", "PERMISSION_DENIED"),
                documentation_ref="help/capabilities/kitting.md",
            )
        )


def handlers(db, scope, context):
    return {
        "CAP-KIT-001": lambda data: service.history(db, scope, data),
        service.KEY: lambda data: service.execute(db, scope, context, data),
    }
