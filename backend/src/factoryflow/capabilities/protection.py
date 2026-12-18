"""读取冻结与释放事实。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import protection_query

ID = {"type": "integer", "minimum": 1}


def register(registry):
    registry.register(CapabilityContract(
        capability_id="CAP-INV-017", name="按库存身份和实际来源查询保护及释放历史",
        description="按授权仓库、货主、物料、位置和状态检索冻结，区分人工、异常、盘点和其他业务保护。",
        input_schema={"type": "object", "additionalProperties": False, "properties": {
            "warehouse_id": ID, "owner_id": ID, "location_id": ID, "product_id": ID,
            "state": {"enum": ["open", "released"]}, "search": {"type": "string", "maxLength": 64},
            "offset": {"type": "integer", "minimum": 0}, "limit": {**ID, "maximum": 100}}},
        output_schema={"type": "object", "required": ["rows", "total"], "properties": {
            "total": {"type": "integer"}, "rows": {"type": "array", "items": {
                "type": "object", "required": ["source", "state", "qty", "remaining", "released", "uom"]}}}},
        preconditions=("按库存身份和实际库位授权，异常引用还需异常读取权限",),
        permissions=("stock.read", "count.write"), effects=("read:stock",), side_effect_level=SideEffect.READ,
        completion_semantics=Completion.SYNC, idempotency="只读", error_codes=("CONFLICT",),
        audit_events=(), documentation_ref="help/capabilities/cap-ie-002-freeze.md"))


def handlers(session, scope, context):
    return {"CAP-INV-017": lambda data: protection_query.records(
        session, scope, data, set(context.permissions) if context else set())}
