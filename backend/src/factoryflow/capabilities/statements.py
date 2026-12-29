"""Enterprise statement reconciliation."""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.intelligence import ID, WHEN
from factoryflow.capabilities.kitting import shape
from factoryflow.services.statements import match, service as s

SCOPE = dict(warehouse_id=ID, owner_id=ID, side={"enum": list(s.MODES)})
NONNEG = {"type": "integer", "minimum": 0, "maximum": 2147483647}
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def name(n=80):
    return {"type": "string", "maxLength": n, "pattern": r"\S"}


def mappings(*keys):
    return {
        "type": "array",
        "maxItems": 2000,
        "items": shape({k: name(180) for k in keys}),
    }


def schema(action):
    flag = {"type": "boolean"}
    page = dict(offset=NONNEG)
    fields = dict(**SCOPE, action={"const": action})
    extra = {}
    if action != "partners":
        fields.update(partner_id=ID)
    if action in {"partners", "rules", "batches", "detail"}:
        extra.update(page)
    if action == "partners":
        extra.update(term={"type": "string", "maxLength": 100})
    if action in {"preview_rule", "publish"}:
        fields.update(
            title=name(),
            version=NONNEG,
            policy=shape(
                dict(
                    same_lines=flag,
                    same_items=flag,
                    columns=shape({}, {k: name() for k in (*match.HEADERS, "amount")}),
                    items=mappings("external", "sku"),
                    lines=mappings("external", "position", "doc", "line"),
                ),
                dict(events=shape({}, {k: name() for k in match.EVENTS})),
            ),
        )
    if action in {"preview", "import"}:
        fields.update(
            rule_id=ID,
            csv=name(512000),
            filename=name(120),
            internal_until=WHEN,
            external_until=WHEN,
        )
    if action in {"detail", "review", "export"}:
        fields.update(batch_id=ID)
    if action == "detail":
        fields.update(view={"enum": ["source", "normalized", "internal", "rows"]})
        extra.update(status={"enum": list(match.LABELS)})
    if action in {"review", "import", "publish"}:
        fields.update(digest=DIGEST)
    if action == "review":
        fields.update(decision={"enum": ["confirmed", "disputed"]}, opinion=name(512))
    return shape(fields, extra)


def register(registry):
    for key, title, events in (
        (s.READ, "企业对账查询、预览及导出", ()),
        (
            s.WRITE,
            "发布对账模板与导入对账单",
            ("statement.published", "statement.imported"),
        ),
        (s.REVIEW, "独立复核对账批次", ("statement.reviewed",)),
    ):
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description="限定单仓单货主及已关联伙伴。供应商需入库读权，客户需出库读权。模板、文件先预览再提交，差异登记异议。无库存变更。",
                input_schema={
                    "type": "object",
                    "oneOf": [schema(a) for a in s.OPS[key]],
                },
                output_schema=shape(
                    dict(
                        **SCOPE,
                        action={"enum": list(s.OPS[key])},
                        partner_id={"type": ["integer", "null"]},
                        data={"type": "object"},
                    )
                ),
                permissions=tuple(
                    sorted(s.ACCESS | ({"report.verify"} if key == s.REVIEW else set()))
                ),
                effects=("write:statement" if events else "read:statement",),
                completion_semantics=Completion.SYNC,
                side_effect_level=SideEffect.WRITE if events else SideEffect.READ,
                preconditions=("按方向另验读权，发布需共享权，导入需文件权，独立复核",),
                idempotency="命令号与摘要" if events else "只读",
                audit_events=events,
                error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
                documentation_ref="help/capabilities/intelligence.md",
            )
        )


def handlers(db, context):
    return {key: lambda p: s.handle(db, context, p) for key in s.OPS}
