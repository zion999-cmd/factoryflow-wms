"""Scope-bound business reports."""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import report_design as design
from factoryflow.capabilities.intelligence import ID, WHEN

SCOPE = {"warehouse_id": ID, "owner_id": ID}
QUERY = "CAP-RPT-023"


def schema(props, required):
    return dict(
        type="object",
        additionalProperties=False,
        properties={**SCOPE, **props},
        required=[*SCOPE, *required],
    )


def register(registry):
    props = dict(
        design=design.DESIGN,
        since=WHEN,
        until=WHEN,
        offset={"type": "integer", "minimum": 0, "maximum": 100000},
        limit={**ID, "maximum": 200},
        snapshot={"type": "string", "minLength": 64, "maxLength": 64},
        format={"enum": ["csv", "xlsx"]},
        drill={
            "type": "object",
            "maxProperties": 4,
            "additionalProperties": {"type": ["string", "null"], "maxLength": 512},
        },
    )
    registry.register(
        CapabilityContract(
            capability_id=QUERY,
            name="受控报表设计与查询",
            description="指定仓库货主查询数据集目录。按目录提交 design，除实时库存外提供含时区的起止时点。汇总按单位分组，翻页、下钻及导出须附原快照。",
            input_schema={
                "type": "object",
                "oneOf": [
                    schema(
                        {"action": {"type": "string", "const": "catalog"}}, ["action"]
                    ),
                    schema(
                        {**props, "action": {"type": "string", "const": "query"}},
                        ["action", "design"],
                    ),
                ],
            },
            output_schema={
                "type": "object",
                "required": [*SCOPE, "topic"],
                "properties": {
                    **SCOPE,
                    "topic": {"type": ["string", "null"]},
                    "datasets": {"type": "array", "items": {"type": "object"}},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "total": {"type": "integer"},
                    "snapshot": {"type": "string"},
                    "columns": {"type": "object"},
                    "order": {"type": "array", "items": {"type": "string"}},
                    "file": {"type": ["string", "null"]},
                },
            },
            permissions=("stock.read",),
            effects=("read:report_design",),
            completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.READ,
            preconditions=("取数另需数据集全部权限，限单仓单货主",),
            idempotency="只读，导出需快照",
            audit_events=(),
            error_codes=("CONFLICT", "VALIDATION_ERROR"),
            documentation_ref="help/capabilities/intelligence.md",
        )
    )


def handlers(db, context):
    return {QUERY: lambda data: design.read(db, context, data)}
