"""逆向物流执行能力。无单独库存写入通道。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import reverse_execution as service

ID = {"type": "integer", "minimum": 1}
REF = {"type": "string", "minLength": 1, "maxLength": 64}
QTY = {"type": "string", "pattern": r"^[0-9]{1,16}([.][0-9]{1,4})?$"}
PROOF = {"version": ID, "command_ref": REF, "evidence": {**REF, "maxLength": 200}}


def schema(props, optional=()):
    return {"type": "object", "required": [k for k in props if k not in optional],
            "properties": props, "additionalProperties": False}


def choices(*items):
    return {"type": "object", "oneOf": list(items)}


READ = choices(schema({"order_id": ID}), schema({"document_id": ID}),
    schema({"kind": {"enum": ["shipment", "receipt"]}, "warehouse_id": ID, "owner_id": ID,
            "search": {"type": "string", "maxLength": 64}, "offset": {"type": "integer", "minimum": 0},
            "limit": {**ID, "maximum": 100}}, ("search", "offset", "limit")))
END = schema({"order_id": ID, "action": {"enum": ["close", "cancel", "reject"]}, **PROOF})
VENDOR = choices(
    schema({"document_id": ID, "action": {"enum": ["close", "cancel"]}, **PROOF}),
    schema({"document_id": ID, "line_no": ID, "qty": QTY,
            "action": {"enum": ["reserve", "pick", "unpick", "ship"]}, **PROOF}))
QA = choices(
    schema({"order_id": ID, "intake_id": ID, "action": {"enum": ["pass", "fail", "release", "block"]}, **PROOF}),
    schema({"order_id": ID, "block_id": ID, "action": {"const": "rework"}, **PROOF}))
DEFS = [
    ("CAP-RET-007", "查询可退来源、占用额度与逆向凭证", "return.read", READ, ("read:return",)),
    ("CAP-RET-008", "客户退货拒收、取消余量和关闭", "return.write", END, ("write:return",)),
    ("CAP-RET-009", "按原批准数量执行退供拣发与反馈", "return.supplier", VENDOR,
     ("write:return", "write:reservation", "write:stock")),
    ("CAP-RET-010", "客户实收检验、恢复或转不合格", "return.quality", QA,
     ("write:return", "write:stock")),
]


def register(registry):
    for cid, name, perm, inputs, effects in DEFS:
        read = inputs is READ
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。校验整单仓库货主与原始业务证据。",
            input_schema=inputs, output_schema={"type": "object",
                "required": ["rows", "total"] if read else ["state", "step_id", "replayed"],
                "properties": {"rows": {"type": "array"}, "total": {"type": "integer"},
                    "events": {"type": "array"}, "version": ID, "step_id": ID,
                    "state": REF, "replayed": {"type": "boolean"}}},
            permissions=(perm,), effects=effects, completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.READ if read else SideEffect.WRITE,
            preconditions=("原单及全部实物范围经过授权，退供交接须绑定分步发运批准",),
            idempotency="只读" if read else "信封及业务凭证号、操作者和版本",
            error_codes=("CONFLICT", "VALIDATION_ERROR", "RETURN_RULE_VIOLATION"),
            audit_events=() if read else tuple("reverse."+a for a in (
                ["close","cancel","reject"] if inputs is END else ["pass","fail","release","block","rework"]
                if inputs is QA else ["reserve","pick","unpick","ship","cancel","close"])),
            documentation_ref="help/capabilities/reverse-execution.md"))


def handlers(session, scope, context):
    def apply(data, perm):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由实际经办人员本人操作。")
        return service.change(session, scope, context.principal.principal_id, data, perm)
    return {cid: (lambda data: service.page(session, scope, data)) if inputs is READ else
            (lambda data, perm=permission: apply(data, perm)) for cid, _, permission, inputs, _ in DEFS}
