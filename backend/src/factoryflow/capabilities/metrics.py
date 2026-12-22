"""按业务读权分别发现和调用标准报表。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import metric_report as service
from factoryflow.services.metric_facts import BOOKS

ID = {"type": "integer", "minimum": 1}
DATE = {"type": "string", "minLength": 10, "maxLength": 42}
CODES = {book.code: [name for name, item in BOOKS.items() if item.code == book.code] for book in BOOKS.values()}


def register(registry):
    for code, topics in CODES.items():
        books = [BOOKS[key] for key in topics]
        label = "、".join(b.label for b in books)
        registry.register(CapabilityContract(
            capability_id="CAP-RPT-" + code, name=label,
            description="分期汇总与明细。"+ " ".join(f"{k} {BOOKS[k].source}，{BOOKS[k].note}" for k in topics),
            input_schema={"type": "object", "additionalProperties": False,
                "required": ["warehouse_id", "owner_id", "topic", "since", "interval", "group"],
                "properties": {"topic": {"enum": topics}, "warehouse_id": ID, "owner_id": ID,
                    "product_id": ID, "since": DATE, "until": DATE, "interval": {"enum": list(service.INTERVALS)},
                    "group": {"enum": ["all", "detail", *service.DIMENSIONS]},
                    "sort": {"enum": ["planned", "actual", "hours", "percent"]},
                    "ascending": {"type": "boolean"}, "search": {"type": "string", "maxLength": 80},
                    "snapshot": {"type": "string", "maxLength": 80}, "xlsx": {"type": "boolean"},
                    "drill": {"type": "object", "minProperties": 1, "maxProperties": 3,
                              "additionalProperties": {"type": ["string", "null"], "maxLength": 255}},
                    "limit": {**ID, "maximum": 200}, "offset": {"type": "integer", "minimum": 0}}},
            output_schema={"type": "object", "required": ["info", "columns", "dimensions", "rows", "total",
                                                         "snapshot", "since", "until", "view", "workbook"],
                "properties": {"info": {"type": "object"}, "columns": {"type": "object"},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "dimensions": {"type": "array", "items": {"type": "string"}},
                    "total": {"type": "integer"}, "workbook": {"type": ["string", "null"]},
                    "snapshot": {"type": "string"}, "since": DATE, "until": DATE, "view": {"enum": topics}}},
            permissions=books[0].permissions, effects=("read:metric_report",), completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.READ, preconditions=("单仓单货主，主题读权及完整业务可见范围",),
            idempotency="只读，原条件和摘要校验后下钻、导出", audit_events=(),
            error_codes=("CONFLICT", "VALIDATION_ERROR"), documentation_ref="help/capabilities/intelligence.md"))


def handlers(db, scope, actor):
    return {"CAP-RPT-" + code: lambda body: service.report(db, scope, actor(), body) for code in CODES}
