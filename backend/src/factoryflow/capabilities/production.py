"""标准生产物流。查询与写入分开，不允许经工单接口直接写在手。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import production_service as service, material_coverage, production_reservation

ID = {"type": "integer", "minimum": 1}
CODE = {"type": "string", "minLength": 1, "maxLength": 64}
TEXT = {"type": "string", "maxLength": 240}
SCOPE = {"warehouse_id": ID, "owner_id": ID}
KEY = {"order_id": ID, "version": ID}


def schema(props, required=None):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required,
            "additionalProperties": False}


LINES = {"type": "array", "minItems": 1, "maxItems": 100, "items": schema({
    "product_id": ID, "qty": {"type": "string", "pattern": r"^[0-9]{1,16}([.][0-9]{1,4})?$"},
    "uom": {"type": "string", "minLength": 1, "maxLength": 16}})}
INTENT = {"location_id": ID, "required_at": CODE, "lines": LINES, "note": TEXT,
          "priority": {"enum": ["normal", "urgent"]}, "custody": {"enum": ["wms", "mes"]}}
READ = schema({**SCOPE, "order_id": ID, "product_id": ID, "search": {"type": "string", "maxLength": 64},
               "state": {"enum": ["draft", "released", "cancelled", "closed"]},
               "limit": {**ID, "maximum": 100}, "offset": {"type": "integer", "minimum": 0}}, [])
WRITE = {"type": "object", "oneOf": []}
for action, fields in {
    "create": {**SCOPE, "order_no": CODE, **INTENT}, "revise": {**KEY, "reason": TEXT, **INTENT},
    "cancel": {**KEY, "reason": TEXT}, "release": KEY,
}.items():
    WRITE["oneOf"].append(schema({"action": {"const": action}, **fields},
                                 ["action"] + [key for key in fields if key != "note"]))


def register(registry):
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-004", name="按工单预占、补占及释放未执行占用",
        description="按剩余需求和实际货主预占可用库存，分次补足，释放须核对未执行状态。均不改变在手。",
        input_schema={"type": "object", "oneOf": [schema({**KEY, "action": {"const": "reserve"}}),
            schema({**KEY, "action": {"const": "release_claims"}, "reason": TEXT})]},
        output_schema={"type": "object", "required": ["order_no", "version", "lines"],
            "properties": {"version": ID, "order_no": CODE, "lines": {"type": "array"}}},
        permissions=("production.write", "stock.read"), effects=("write:reservation",),
        side_effect_level=SideEffect.WRITE, completion_semantics=Completion.SYNC,
        preconditions=("已下达工单、真实批次、仓库和货主授权、当前版本",),
        idempotency="命令信封、工单版本及预占组业务来源", error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=("production.reserve", "production.release_claims"),
        documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-003", name="工单齐套与突发物料需求只读测算",
        description="按物料基本单位核对可用、到期风险、未占用需求、缺口与计划供应。先保障现有需求，不改变原单或库存。",
        input_schema={"type": "object", "oneOf": [schema(KEY), schema({**SCOPE, "required_at": CODE, "lines": LINES})]},
        output_schema={"type": "object", "required": ["as_of", "required_at", "ready", "rows"], "properties": {
            "as_of": CODE, "required_at": CODE, "ready": {"type": "boolean"},
            "rows": {"type": "array", "items": {"type": "object", "required": [
                "covered", "blocked_claim", "positions", "product_id", "sku", "qty", "uom", "available", "expires_before_need", "sales", "production",
                "remaining", "gap", "prior_gap", "at_risk_if_prioritised", "scheduled", "expected", "delayed",
                "later_or_unknown"]}}}},
        permissions=("production.read", "stock.read", "inbound.read", "outbound.read"),
        effects=("read:production",), side_effect_level=SideEffect.READ, completion_semantics=Completion.SYNC,
        preconditions=("授权的工单版本或同仓同货主的展开需求",), idempotency="只读",
        error_codes=("VALIDATION_ERROR", "CONFLICT"), audit_events=(),
        documentation_ref="help/capabilities/production.md"))
    for cid, name, permission, inputs, outputs, events in (
        ("CAP-PROD-001", "按仓库货主查询工单与展开物料需求", "production.read", READ,
         ["rows", "total"], ()),
        ("CAP-PROD-002", "登记、修订、取消草稿及下达工单需求", "production.write", WRITE,
         ["id", "order_no", "state", "version", "lines"],
         ("production.create", "production.revise", "production.cancel", "production.release")),
    ):
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。工单意图不等于领用或消耗，下达须按本版审批。",
            input_schema=inputs, output_schema={"type": "object", "required": outputs, "properties": {
                "rows": {"type": "array"}, "total": {"type": "integer"}, "id": ID,
                "order_no": CODE, "state": {"type": "string"}, "version": ID, "lines": {"type": "array"}}},
            permissions=(permission,), effects=("write:production" if events else "read:production",),
            side_effect_level=SideEffect.WRITE if events else SideEffect.READ, completion_semantics=Completion.SYNC,
            preconditions=("仓库、货主与全部物料授权，工单按基本单位表达展开需求",),
            idempotency="命令信封、同仓同货主工单引用及版本" if events else "只读",
            error_codes=("VALIDATION_ERROR", "CONFLICT"), audit_events=events,
            documentation_ref="help/capabilities/production.md"))


def handlers(session, scope, context):
    def change(payload, service_method=service.change):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由生产物料经办人登录后操作。")
        return service_method(session, scope, context.principal.principal_id, payload)

    return {"CAP-PROD-004": lambda body: change(body, production_reservation.apply),
            "CAP-PROD-003": lambda body: material_coverage.analyse(session, scope, body),
            "CAP-PROD-001": lambda body: service.page(session, scope, body), "CAP-PROD-002": change}
