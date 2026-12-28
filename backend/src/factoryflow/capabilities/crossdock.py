"""授权采购实收与销售需求之间的显式关联。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import crossdock as service

ID = {"type": "integer", "minimum": 1, "maximum": 2147483647}
BASE = {"warehouse_id": ID, "owner_id": ID}
SELECT = {"demand_id": ID}
BIND = {
    **SELECT,
    "identity_id": ID,
    "order_id": ID,
    "line_no": ID,
    "staging_location_id": ID,
    "qty": {"type": "string", "pattern": r"^[0-9]{1,16}(\.[0-9]{1,4})?$"},
}
UNDO = {
    "order_id": ID,
    "allocation_id": ID,
    "reason": {"type": "string", "minLength": 1, "maxLength": 120},
}
RESULT = {
    "order_id": ID,
    "order_no": {"type": "string"},
    "allocation_id": ID,
    "demand_id": ID,
    "qty": {"type": "string"},
    "state": {"enum": ["bound", "released"]},
}
EFFECTS = ("write:outbound_allocation", "write:stock_reserved", "write:putaway_demand")


def register(registry):
    for key, title, rights, fields, event in (
        ("CAP-XD-001", "按实收查询可匹配出库需求", service.READ, SELECT, None),
        (
            "CAP-XD-002",
            "绑定收货份额并预占越库数量",
            service.BIND,
            BIND,
            "crossdock.bound",
        ),
        (
            "CAP-XD-003",
            "解除未执行越库并恢复待上架",
            service.UNDO,
            UNDO,
            "crossdock.released",
        ),
    ):
        params = {**BASE, **fields}
        properties = dict(params)
        result = RESULT
        if not event:
            properties.update(
                search={"type": "string", "maxLength": 64},
                offset={"type": "integer", "minimum": 0, "maximum": 1000000},
                limit={"type": "integer", "minimum": 1, "maximum": 100},
            )
            result = {
                "rows": {"type": "array"},
                "total": {"type": "integer"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
            }
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "，实际移动另经拣货确认和过账。",
                input_schema={
                    "type": "object",
                    "required": list(params),
                    "properties": properties,
                    "additionalProperties": False,
                },
                output_schema={
                    "type": "object",
                    "required": list(result),
                    "properties": result,
                },
                preconditions=(
                    "同仓同货主，写入需人员本人及命令号，恢复前先核实实物及在办作业。",
                ),
                permissions=rights,
                effects=EFFECTS if event else ("read:outbound",),
                side_effect_level=SideEffect.WRITE if event else SideEffect.READ,
                idempotency="命令号和完整请求摘要" if event else "只读",
                completion_semantics=Completion.SYNC,
                audit_events=(event,) if event else (),
                error_codes=("VALIDATION_ERROR", "CONFLICT", "PERMISSION_DENIED"),
                documentation_ref="help/capabilities/crossdock.md",
            )
        )


def handlers(db, scope, context):
    def write(data, undo):
        if (
            not context
            or context.delegation
            or context.principal.principal_type.value != "user"
        ):
            raise PermissionDenied("实收越库须由有权岗位本人核实。")
        from factoryflow.api.identity_review import locked_person

        actor = locked_person(db, context, service.UNDO if undo else service.BIND)
        return service.write(db, scope, actor, data, undo=undo)

    return {
        "CAP-XD-001": lambda data: service.options(db, scope, data),
        "CAP-XD-002": lambda data: write(data, False),
        "CAP-XD-003": lambda data: write(data, True),
    }
