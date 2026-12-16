"""订单要求的实物复核与装车交接。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services.dispatch_service import execute


def register(registry):
    code = {"type": "string", "minLength": 1, "maxLength": 200}
    action = {"enum": ["verify", "load", "unload"]}
    actual = {"type": "object", "additionalProperties": False, "required": ["line_no", "sku", "qty"],
              "properties": {"line_no": {"type": "integer", "minimum": 1},
                             "qty": {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"},
                             "sku": code, "hu_code": code, "packing_code": code,
                             "lot_code": code, "serial_no": code}}
    args = {"shipment_id": {"type": "integer", "minimum": 1}, "revision": {"type": "integer", "minimum": 0},
            "action": action, "observed": {"type": "array", "minItems": 1, "items": actual},
            "transport_ref": {"type": "string", "minLength": 1, "maxLength": 120},
            "note": {"type": "string", "maxLength": 500}}
    result = {"shipment_no": code, "revision": {"type": "integer"}, "action": action,
              "actor": code, "at": {"type": "string"}}
    registry.register(CapabilityContract(
        capability_id="CAP-OUT-019", name="发运实物复核与装卸交接",
        description="逐行核实现场实物，装车填写交接标识，卸车核对原标识并记录原因。库存仅在正式发运时扣减。",
        input_schema={"type": "object", "properties": args, "additionalProperties": False,
                      "required": ["action", "revision", "shipment_id"]},
        output_schema={"type": "object", "properties": result, "required": list(result)},
        preconditions=("有权查看和发运整单的本人", "按单要求现场复核的发运草稿"),
        permissions=("outbound.read", "outbound.ship"), effects=("write:outbound",),
        side_effect_level=SideEffect.WRITE, idempotency="命令信封及每批次的现场记录版本",
        completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=("shipment.verify", "shipment.load", "shipment.unload"),
        documentation_ref="help/capabilities/outbound-dispatch.md"))


def handlers(session, scope, context):
    def apply(body):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由有权发运的人员本人确认现场事实。")
        return execute(session, scope, context.principal.principal_id, body)

    return {"CAP-OUT-019": apply}
