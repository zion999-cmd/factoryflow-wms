"""部分发运剩余处置和未预占计划重选。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services.disposition_service import dispose

ACTIONS = ["stop", "discard_plan", "reopen"]


def register(registry):
    base = {"order_id": {"type": "integer", "minimum": 1}, "action": {"enum": ACTIONS}}
    digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    for write, key, title in [(False, "CAP-OUT-017", "核对出库剩余处置影响"),
                              (True, "CAP-OUT-018", "处理出库剩余需求或未预占计划")]:
        args = {**base, "digest": digest,
                "reason": {"type": "string", "minLength": 1, "maxLength": 500}} if write else base
        output = {"order_no": {"type": "string"}, "lines": {"type": "array", "items": {
            "type": "object", "required": ["line_no", "sku", "qty", "uom", "shipped", "remaining", "unreserved", "held"]}}}
        if write:
            output.update(state={"type": "string"}, action=base["action"])
        else:
            output["digest"] = digest
        registry.register(CapabilityContract(
            capability_id=key, name=title,
            description="按整单核对实发、未发、未预占计划和剩余占用。处置不允许回退已发库存。",
            input_schema={"type": "object", "properties": args, "additionalProperties": False,
                          "required": list(args)},
            output_schema={"type": "object", "required": list(output), "properties": output},
            preconditions=("有权查看并取消整单", "无在办拣货、待发实物和未结草稿"),
            permissions=("outbound.read", "outbound.cancel"),
            effects=("write:stock", "write:outbound_order", "write:putaway_demand") if write else ("read:outbound",),
            side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            idempotency="命令信封和处置预览摘要" if write else "只读",
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=tuple("outbound." + a for a in ACTIONS) if write else (),
            documentation_ref="help/capabilities/outbound-disposition.md"))


def handlers(session, scope, context):
    def execute(body, *, apply):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由经办人本人核对并处置。")
        return dispose(session, scope, context.principal.principal_id, body, apply=apply)

    return {"CAP-OUT-017": lambda body: execute(body, apply=False),
            "CAP-OUT-018": lambda body: execute(body, apply=True)}
