"""P0007 授权预览和打印登记。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import printing

ID = {"type": "integer", "minimum": 1}
BASE = {"warehouse_id": ID, "kind": {"enum": list(printing.SOURCES)}}
DETAIL = {**BASE, "object_id": ID}
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def _schema(required, **extra):
    return {"type": "object", "required": list(required),
            "properties": {**required, **extra}, "additionalProperties": False}


def register(registry):
    for write in (False, True):
        registry.register(CapabilityContract(
            capability_id="CAP-OPS-002" if write else "CAP-OPS-001",
            name="登记业务打印及补打" if write else "扫描、查询和预览业务标签及单据",
            description="按当前仓库和来源业务读权限核对打印对象，登记请求不证明设备已输出。",
            input_schema=_schema({**DETAIL, "digest": DIGEST,
                "reason": {"type": "string", "minLength": 1, "maxLength": 160}}) if write else {
                    "type": "object", "oneOf": [_schema(DETAIL), _schema(BASE,
                        search={"type": "string", "maxLength": 1800},
                        offset={"type": "integer", "minimum": 0}, limit={**ID, "maximum": 100})]},
            output_schema=_schema({"requested": {"const": True}, "ordinal": ID, "digest": DIGEST})
                if write else _schema({"rows": {"type": "array", "items": {"type": "object"}},
                                       "total": {"type": "integer", "minimum": 0}}),
            permissions=("task.read", "task.print") if write else ("task.read",),
            effects=("write:print_request",) if write else ("read:print_source",),
            completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            preconditions=("人员本人，具备来源业务读权限，完整对象在授权范围内",),
            idempotency="信封命令号和预览摘要，重复提交不再次登记" if write else "只读",
            error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
            audit_events=(printing.EVENT,) if write else (),
            documentation_ref="help/capabilities/operations-print.md"))


def handlers(session, context):
    return {"CAP-OPS-001": lambda data: printing.execute(session, context, data),
            "CAP-OPS-002": lambda data: printing.execute(session, context, data, write=True)}
