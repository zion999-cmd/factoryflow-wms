"""P0007 预警。声明基础权限，按来源额外核对业务读权。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.production import ID, SCOPE, schema
from factoryflow.services import alert_service as service, risk_facts

BASE = {**SCOPE, "kind": {"enum": list(risk_facts.CATALOG)}}
PRODUCT = {"product_id": ID}
PAGE = {"limit": {**ID, "maximum": 100}, "offset": {"type": "integer", "minimum": 0}}
NOTE = {"note": {"type": "string", "minLength": 1, "maxLength": 240}}
AMOUNT = {"threshold": {"type": "string", "pattern": r"^[0-9]{1,16}([.][0-9]{1,4})?$"}}
CONFIG = {**AMOUNT, "recipient": ID, "version": {"type": "integer", "minimum": 0},
          "severity": {"enum": ["normal", "high"]}, "enabled": {"type": "boolean"}}
CASE = {"alert_id": ID, "version": ID, **NOTE}
ROWS = {"rows": {"type": "array", "items": {"type": "object"}}, "total": {"type": "integer", "minimum": 0}}
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def _variant(action, fields, extra=PRODUCT):
    required = {**BASE, "action": {"const": action}, **fields}
    return schema({**required, **extra}, list(required))


OPERATIONS = {
    "CAP-ALR-001": ("查询岗位风险与预警", service.READ, [
        _variant("live", AMOUNT, {**PRODUCT, **PAGE}),
        _variant("queue", {}, {**PAGE, "mine": {"type": "boolean"}, "topics": {
            "type": "array", "uniqueItems": True, "maxItems": len(risk_facts.CATALOG),
            "items": {"enum": list(risk_facts.CATALOG)}}}),
        _variant("inbox", {}, {**PRODUCT, **PAGE, "alert_id": ID, "mine": {"type": "boolean"}, "resolved": {"type": "boolean"}}),
        _variant("history", {"alert_id": ID}, {**PRODUCT, **PAGE}),
        _variant("people", {}, {**PAGE, "search": {"type": "string", "maxLength": 64}}),
        _variant("preview", CONFIG)],
        {"type": "object", "anyOf": [{"required": ["rows", "total"], "properties": ROWS},
                                      {"required": ["digest", "active", "proposed", "matches"]}]}),
    "CAP-ALR-002": ("发布预警规则与重新分派", service.MANAGE, [
        _variant("publish", {**CONFIG, **NOTE, "digest": DIGEST}),
        _variant("assign", {**CASE, "recipient": ID})], schema({"version": ID, "state": {"const": "open"}}, ["version"])),
    "CAP-ALR-003": ("检查已发布规则并通知责任人", service.SCAN, [_variant("scan", {"version": ID})],
        schema({"matches": {"type": "integer"}, "created": {"type": "integer"}, "version": ID})),
    "CAP-ALR-004": ("登记处置和复查解除", service.HANDLE, [_variant(a, CASE) for a in ("handle", "verify")],
        schema({"version": ID, "state": {"enum": ["handled", "resolved"]}})),
}


def register(registry):
    for cid, (name, permissions, variants, output) in OPERATIONS.items():
        write = cid != "CAP-ALR-001"
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。按来源读权限限定单仓单货主，不能变更库存或业务单据。",
            input_schema={"type": "object", "oneOf": variants}, output_schema=output,
            permissions=permissions, effects=("write:alert",) if write else ("read:alert",),
            completion_semantics=Completion.SYNC, side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            preconditions=("人员本人，同时具备对应业务读权限，预览另需配置权。",),
            idempotency="命令号及来源范围重验，持续风险按规则和来源合并" if write else "只读",
            error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
            audit_events=(service.AUDIT,) if write else (),
            documentation_ref="help/capabilities/alerts.md"))


def handlers(db, context):
    return {cid: lambda data: service.execute(db, context, data) for cid in OPERATIONS}
