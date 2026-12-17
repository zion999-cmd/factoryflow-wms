"""到货计划版本、月台预约和实到登记。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect

WRITE = "CAP-IN-014"
READ = "CAP-IN-015"
ID = {"type": "integer", "minimum": 1}
NUMBER = {"type": "string", "minLength": 1, "maxLength": 64}
TIME = {"type": "string", "format": "date-time", "maxLength": 40}
LINE = {"type": "object", "additionalProperties": False, "required": ["line_no", "qty"],
        "properties": {"line_no": ID, "qty": {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"}}}
PLAN = {"expected_at": TIME, "lines": {"type": "array", "minItems": 1, "maxItems": 500, "items": LINE}}
VERSION = {"notice_id": ID, "version": ID}
REASON = {"type": "string", "minLength": 1, "maxLength": 200}


def _schema(action, fields, **extra):
    args = {"action": {"const": action}, "inbound_order_id": ID, **fields}
    return {"type": "object", "additionalProperties": False, "required": list(args),
            "properties": {**args, **extra}}


def register(registry):
    write = {"type": "object", "oneOf": [
        _schema("create", dict(notice_no=NUMBER, **PLAN), dock_id=ID, window_end=TIME,
                supplier_ref={"type": "string", "maxLength": 120}),
        _schema("revise", dict(**VERSION, **PLAN, reason=REASON), dock_id=ID, window_end=TIME),
        _schema("cancel", dict(**VERSION, reason=REASON)),
        _schema("arrive", dict(**VERSION, receipt_no=NUMBER)),
    ]}
    read = {"type": "object", "additionalProperties": False, "properties": {
        "warehouse_id": ID, "owner_id": ID, "inbound_order_id": ID, "notice_id": ID,
        "state": {"enum": ["expected", "scheduled", "arrived", "cancelled"]},
        "search": {"type": "string", "maxLength": 120}, "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200}}}
    result = {"type": "object", "required": [
        "notice_id", "notice_no", "state", "version", "inbound_order_id", "expected_at", "receipt_id"],
        "properties": {"notice_id": ID, "notice_no": NUMBER, "version": ID, "inbound_order_id": ID,
                       "expected_at": TIME, "state": read["properties"]["state"],
                       "receipt_id": {"type": ["integer", "null"]}}}
    page = {"type": "object", "required": ["rows", "total", "offset", "limit"],
            "properties": {"rows": {"type": "array", "items": {**result, "required": [
                *result["required"], "order_no", "warehouse_code", "owner_code", "overdue", "lines", "late"]}},
                           "total": {"type": "integer"}}}
    for code, label, request, response in (
            (WRITE, "安排到货、调整预约、撤销或登记实到", write, result),
            (READ, "到货计划及月台预约进度", read, page)):
        change = code == WRITE
        registry.register(CapabilityContract(
            capability_id=code, name=label, description="按入库单和通知版本核对分车数量与月台时段。到达不入账。",
            input_schema=request, output_schema=response,
            preconditions=("有权操作原单，修改时提供最新版本",) if change else ("按入库权限查询",),
            permissions=("inbound.receive",) if change else ("inbound.read",),
            effects=("write:arrival_notice", "write:receipt") if change else ("read:inbound",),
            side_effect_level=SideEffect.WRITE if change else SideEffect.READ,
            idempotency="命令信封、通知号及版本" if change else "只读",
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT", "RECEIPT_RULE_VIOLATION"),
            audit_events=tuple("inbound.notice_" + action for action in ("create", "revise", "arrive", "cancel"))
            if change else (), documentation_ref="help/capabilities/arrival-notice.md"))
