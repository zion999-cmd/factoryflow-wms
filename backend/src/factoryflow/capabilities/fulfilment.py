"""出库履约分析与未发原因登记。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.domain.outbound import OUTBOUND_STATES
from factoryflow.security import PermissionDenied
from factoryflow.services import fulfilment_service as service


def register(registry):
    ident = {"type": "integer", "minimum": 1}
    text = {"type": "string", "maxLength": 64}
    read = {
        "promised_from": text, "promised_before": text,
        "warehouse_id": ident, "owner_id": ident, "order_id": ident, "product_id": ident,
        "status": {"enum": list(OUTBOUND_STATES)}, "priority": {"enum": ["normal", "urgent"]},
        "view": {"enum": ["open", "all", "late", "unknown"]}, "search": text,
        "held_hours": {"type": "integer", "minimum": 0, "maximum": 876000},
        "offset": {"type": "integer", "minimum": 0}, "limit": {**ident, "maximum": 100},
    }
    write = {"order_id": ident, "revision": {"type": "integer", "minimum": 0},
             "reason": {"enum": list(service.REASONS)}, "note": {"type": "string", "minLength": 1, "maxLength": 500}}
    moment = {"type": ["string", "null"], "format": "date-time"}
    decimal = {"type": "string", "pattern": r"^[0-9]+(?:[.][0-9]+)?$"}
    row = {
        "order_id": ident, "order_no": text, "warehouse": text, "owner": text, "sku": {"type": "string"},
        "line_no": ident, "uom": text, "state": read["status"], "priority": read["priority"],
        **{key: moment for key in ("promised_at", "held_since", "first_reserved_at", "last_reserved_at")},
        **{key: decimal for key in ("qty", "shipped", "waived", "remaining", "unallocated", "awaiting_reservation",
                                     "reserved", "unpicked", "staged", "packed", "other_unallocated", "review_ceiling")},
        "held_seconds": {"type": ["integer", "null"], "minimum": 0},
        "overdue": {"type": ["boolean", "null"]}, "awaiting_approval": {"type": "boolean"},
        "live": {"type": "boolean"}, "incomplete_terminal": {"type": "boolean"},
        "reason": {"enum": [r for r in service.REASONS if r != "resolved"] + [None]},
        "responsible": {"type": ["string", "null"]}, "revision": write["revision"],
        "history": {"type": "array", "items": {"type": "object", "required": ["reason", "note", "actor", "at", "revision"],
                    "properties": {"reason": write["reason"], "note": write["note"], "actor": text,
                                   "at": moment, "revision": ident}}},
    }
    for key, title, args, result in [
        ("CAP-OUT-015", "订单行履约与占用分析", read, ["rows", "total", "as_of"]),
        ("CAP-OUT-016", "登记或解除订单未发原因", write, ["order_no", "revision", "actor", "at", "reason", "note"]),
    ]:
        change = args is write
        registry.register(CapabilityContract(
            capability_id=key, name=title,
            description=("记录履约跟进人、原因及核实依据，不释放库存。" if change else
                         "按单据、物料和单位核对需求、实际预占和发运。已拣未发包含已装未发，禁止重复扣减。"),
            input_schema={"type": "object", "properties": args, "additionalProperties": False,
                          "required": list(args) if change else []},
            output_schema={"type": "object", "required": result, "properties": {
                "total": {"type": "integer"}, "rows": {"type": "array", "items": {"type": "object", "properties": row, "required": list(row)}},
                "as_of": {"type": "string"}} if not change else {
                    **{k: v for k, v in write.items() if k != "order_id"}, "actor": text, "at": {"type": "string"}, "order_no": text}},
            preconditions=("当前仓库和货主在授权范围内",),
            permissions=("outbound.write" if change else "outbound.read",),
            effects=("write:outbound" if change else "read:outbound",),
            side_effect_level=SideEffect.WRITE if change else SideEffect.READ,
            idempotency="命令信封和跟进修订号" if change else "只读",
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("outbound.follow_up",) if change else (),
            documentation_ref="help/capabilities/outbound-fulfilment.md"))


def handlers(session, scope, context):
    def write(body):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由实际跟进人登录并核实原因。")
        return service.follow_up(session, scope, context.principal.principal_id, body, actor_type="user")

    return {"CAP-OUT-015": lambda body: service.analyse(session, scope, body), "CAP-OUT-016": write}
