"""短收确认需要独立批准，普通收货结批没有短收权。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import inbound_service, receipt_settlement
from factoryflow.services.locks import acquire_admin_lock


def register(registry):
    receipt = {"type": "integer", "minimum": 1}
    digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    for write, code, label in ((True, "CAP-IN-012", "批准后短收并关闭入库需求"),
                               (False, "CAP-IN-013", "核对原单短收影响与本人申请")):
        args = {"receipt_id": receipt}
        if write:
            args.update(reason={"type": "string", "minLength": 3, "maxLength": 200}, digest=digest)
        result = {"receipt_id": receipt, "receipt_no": {"type": "string"}}
        if write:
            result.update(state={"const": "closed"})
        else:
            result.update(digest=digest, order_no={"type": "string"},
                          pending={"type": ["object", "null"]},
                          items={"type": "array", "items": {"type": "object", "required": [
                              "line_no", "sku", "lot_code", "uom", "expected", "arrived", "accepted",
                              "received", "missing"]}})
        registry.register(CapabilityContract(
            capability_id=code, name=label, description="按原单所有批次累计实收核实缺口。短收不会增加库存。",
            input_schema={"type": "object", "properties": args, "required": list(args), "additionalProperties": False},
            output_schema={"type": "object", "properties": result, "required": list(result)},
            preconditions=("其他收货批次均已结束", "未决差异已处理，需求仍未收足"),
            permissions=("inbound.receive",),
            effects=("write:inbound", "write:receipt_variance") if write else ("read:inbound",),
            side_effect_level=SideEffect.HIGH_RISK if write else SideEffect.READ,
            idempotency="命令信封及一次性独立许可" if write else "只读",
            approval_scope_fields=("receipt_id", "digest", "reason") if write else (),
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT", "RECEIPT_RULE_VIOLATION"),
            audit_events=("receipt.closed",) if write else (), documentation_ref="help/capabilities/receipt-short.md"))


def handlers(session, scope, context):
    def execute(payload, apply):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由收货经办人员本人办理。")
        actor = context.principal.principal_id
        if not apply:
            return receipt_settlement.preview(session, scope, actor, payload["receipt_id"])
        acquire_admin_lock(session)
        receipt_settlement.authorize(session, payload["receipt_id"], scope)
        row = inbound_service.close_receipt(session, payload["receipt_id"], actor=actor, data_scope=scope,
                                            approved_digest=payload["digest"], note=payload["reason"],
                                            grant=payload.get("_approval_grant"))
        return dict(receipt_id=row.id, receipt_no=row.receipt_no, state=row.state)

    return {"CAP-IN-012": lambda body: execute(body, True), "CAP-IN-013": lambda body: execute(body, False)}
