"""统一经营情报查询，仓库和货主均由调用人明确选择。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import stock_history

ID = {"type": "integer", "minimum": 1}
WHEN = {"type": "string", "minLength": 10, "maxLength": 42}
BASE = {"warehouse_id": ID, "owner_id": ID, "product_id": ID, "since": WHEN, "until": WHEN,
        "limit": {**ID, "maximum": 200}, "offset": {"type": "integer", "minimum": 0},
        "snapshot": {"type": "string", "maxLength": 80}}
VIEWS = {"CAP-RPT-002": ("历史时点、收发存和模拟库龄", "view", ["sku", "position", "flow"],
                          ("stock.read",), ("read:stock_history",)),
         "CAP-RPT-003": ("按期间统计生产实耗", "interval", ["day", "week", "month", "quarter", "year"],
                          ("stock.read", "production.read"), ("read:production_consumption",))}


def register(registry):
    for cid, (label, dimension, choices, permissions, effects) in VIEWS.items():
        registry.register(CapabilityContract(
            capability_id=cid, name=label,
            description=label + "。按物料和单位核对，使用含时区的起止时间，包含起点不包含截止点。",
            input_schema={"type": "object", "additionalProperties": False,
                "required": ["warehouse_id", "owner_id", "since", dimension],
                "properties": {**BASE, dimension: {"type": "string", "enum": choices}}},
            output_schema={"type": "object", "required": ["rows", "total", "snapshot", "since", "until", "view"],
                "properties": {"rows": {"type": "array", "items": {"type": "object"}},
                    "total": {"type": "integer"}, "snapshot": {"type": "string"},
                    "since": WHEN, "until": WHEN, "view": {"type": "string"}}},
            permissions=permissions, effects=effects, completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.READ, preconditions=("授权内单仓、单货主，不跨物料计量",),
            idempotency="只读，跨页复用同一截止点与结果摘要", audit_events=(),
            error_codes=("CONFLICT", "VALIDATION_ERROR"),
            documentation_ref="help/capabilities/intelligence.md"))


def handlers(db, scope):
    return {cid: lambda payload: stock_history.query(db, scope, payload) for cid in VIEWS}
