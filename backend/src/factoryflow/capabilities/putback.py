"""实物退拣影响和确认。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services.putback_service import PERMISSIONS, process


def register(registry):
    code = {"type": "string", "minLength": 1, "maxLength": 200}
    actual = {"type": "object", "additionalProperties": False, "required": ["step", "to_code", "qty"],
              "properties": {"step": {"type": "integer", "minimum": 1}, "to_code": code,
                             "qty": {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"},
                             "hu_code": code, "serial_no": code}}
    digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    result = {"order_no": code, "digest": digest, "returns": {"type": "array", "items": {
        "type": "object", "required": ["step", "line_no", "sku", "qty", "uom", "from_code", "to_code",
                                        "lot_code", "hu_code", "serial_no"]}}}
    for write, key, label in ((False, "CAP-OUT-020", "核对退拣实物和原货位"),
                              (True, "CAP-OUT-021", "退拣回原货位并保留原单预占")):
        args = {"order_id": {"type": "integer", "minimum": 1}}
        if write:
            args.update(digest=digest, reason={"type": "string", "minLength": 1, "maxLength": 500},
                        observed={"type": "array", "minItems": 1, "items": actual})
        registry.register(CapabilityContract(
            capability_id=key, name=label, description="原单全部未发暂存实物退回原位。已发记录不变，仍由本单预占。",
            input_schema={"type": "object", "properties": args, "required": list(args), "additionalProperties": False},
            output_schema={"type": "object", "properties": result, "required": list(result)},
            preconditions=("原单未结束，已撤销草稿和未发实物包装", "无在办拣货，实际退回内容全部相符"),
            permissions=PERMISSIONS, effects=("write:stock", "write:outbound_order", "write:putaway_demand") if write else ("read:outbound",),
            side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            idempotency="命令信封和已核对的绑定摘要" if write else "只读",
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("outbound.putback",) if write else (), documentation_ref="help/capabilities/outbound-putback.md"))


def handlers(session, scope, context):
    def execute(payload, apply):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由现场人员本人办理退拣。")
        return process(session, scope, context.principal.principal_id, payload, apply=apply)

    return {"CAP-OUT-020": lambda body: execute(body, False), "CAP-OUT-021": lambda body: execute(body, True)}
