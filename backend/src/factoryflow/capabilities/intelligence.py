"""统一经营情报查询，仓库和货主均由调用人明确选择。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.production import LINES, schema
from factoryflow.services import material_profile, stock_health, stock_history, supply_projection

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
    health = {k: {"type": "string", "minLength": 1, "maxLength": 160} for k in stock_health.FILTERS}
    health.update({k: v for k, v in BASE.items() if k not in ("since", "until")})
    health.update(state={"enum": list(stock_health.STATES)}, days={"type": "integer", "minimum": 0, "maximum": 3650},
                  quality={"enum": ["AVAILABLE", "QUARANTINE", "BLOCKED", "SCRAPPED"]})
    registry.register(CapabilityContract(
        capability_id="CAP-RPT-015", name="库存健康与载具绑定",
        description="查询仓库业务日的正余额、临期、质量、占用与当前直接装载关系，按效期升序。",
        input_schema={"type": "object", "additionalProperties": False, "required": ["warehouse_id", "owner_id"],
                      "properties": health},
        output_schema=schema({"rows": {"type": "array", "items": {"type": "object", "required": [
            "sku", "uom", "location", "quality", "on_hand", "held", "reserved", "expires", "hu", "carrier"]}},
            "total": {"type": "integer"}, "snapshot": {"type": "string"}, "business_date": WHEN}),
        permissions=("stock.read",), effects=("read:stock_health",), completion_semantics=Completion.SYNC,
        side_effect_level=SideEffect.READ, preconditions=("授权内单仓单货主",),
        idempotency="只读，跨页复用全范围摘要", audit_events=(),
        error_codes=("CONFLICT", "VALIDATION_ERROR"), documentation_ref="help/capabilities/intelligence.md"))
    profile = {k: v for k, v in BASE.items() if k not in ("since", "until")}
    profile["search"] = {"type": "string", "maxLength": 160}
    registry.register(CapabilityContract(
        capability_id="CAP-RPT-022", name="物料综合档案",
        description="按物料核对当前库存、占用、供应、需求、在途、最近实耗与未结作业。",
        input_schema=schema(profile, ["warehouse_id", "owner_id", "product_id"]),
        output_schema=schema({"as_of": WHEN, "snapshot": {"type": "string"}, "total": {"type": "integer"},
            "summary": {"type": "object", "required": ["sku", "uom", "physical", "available", "prior_gap"]},
            "rows": {"type": "array", "items": {"type": "object", "required": ["number", "kind", "line"]}}}),
        permissions=("stock.read", "production.read", "inbound.read", "outbound.read", "task.read"),
        effects=("read:material_profile",), completion_semantics=Completion.SYNC,
        side_effect_level=SideEffect.READ, preconditions=("授权内单仓单货主和物料",),
        idempotency="只读，跨页复用完整档案摘要", audit_events=(),
        error_codes=("CONFLICT", "VALIDATION_ERROR"), documentation_ref="help/capabilities/intelligence.md"))
    material = LINES["items"]
    properties = material["properties"]
    item = {**material, "properties": {**properties, "safety": properties["qty"]}}
    inputs = {"warehouse_id": ID, "owner_id": ID, "required_at": WHEN, "lines": {**LINES, "items": item}}
    registry.register(CapabilityContract(
        capability_id="CAP-RPT-004", name="突发订单和生产供需测算",
        description="按物料分别核对占用来源和争用、效期、供需时间与可用缺口，使用上游明确展开的物料行。",
        input_schema={"type": "object", "oneOf": [
            schema({**inputs, "kind": {"const": "production"}}),
            schema({**inputs, "kind": {"const": "customer"}, "finished": item,
                    "lines": {**inputs["lines"], "minItems": 0}})]},
        output_schema=schema({"as_of": WHEN, "required_at": WHEN, "kind": {"enum": ["production", "customer"]},
            "rows": {"type": "array", "items": {"type": "object", "required": [
                "sku", "uom", "physical", "available", "gap", "sources", "curve", "protected_gap"]}},
            "estimated_material_at": {"type": ["string", "null"]},
            "materials_ready": {"type": ["boolean", "null"]}, "delivery_at": {"type": "null"}}),
        permissions=("stock.read", "production.read", "inbound.read", "outbound.read", "task.read"),
        effects=("read:supply_projection",), completion_semantics=Completion.SYNC,
        side_effect_level=SideEffect.READ, preconditions=("授权内单仓单货主，明确基本单位和将来的需用时间",),
        idempotency="只读，按本次业务事实重算", audit_events=(),
        error_codes=("CONFLICT", "VALIDATION_ERROR"), documentation_ref="help/capabilities/intelligence.md"))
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
    queries = {cid: lambda payload: stock_history.query(db, scope, payload) for cid in VIEWS}
    queries["CAP-RPT-004"] = lambda payload: supply_projection.simulate(db, scope, payload)
    queries["CAP-RPT-015"] = lambda payload: stock_health.query(db, scope, payload)
    queries["CAP-RPT-022"] = lambda payload: material_profile.profile(db, scope, payload)
    return queries
