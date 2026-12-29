"""Scope-bound business reports."""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.services import report_design as design, report_library as library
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
        period={"enum":["month","today","rolling30"]},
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

    register_library(registry)


def handlers(db, context):
    return {
        QUERY: lambda data: design.read(db, context, data),
        library.READ: lambda p: library.handle(db, context, p),
        library.WRITE: lambda p: library.handle(db, context, p),
    }


def register_library(registry):
    from factoryflow.capabilities.kitting import shape

    def option(action, required=None, optional=None):
        return shape(
            dict(
                **SCOPE,
                action={"const": action},
                topic={"enum": list(design.SOURCES)},
                **(required or {}),
            ),
            optional,
        )

    version = {"type": "integer", "minimum": 0}
    page = dict(offset=version)
    format_field = {"enum": ["csv", "xlsx"]}
    rev = dict(revision_id=ID)
    target = dict(**rev, version=version)
    policy = dict(
        **target,
        worker_id=ID,
        minutes={"type": "integer", "minimum": 0, "maximum": 10080},
        format=format_field,
    )
    reason = {"type": "string", "maxLength": 160, "pattern": r"\S"}
    queries = [
        option(a, optional=page) for a in ("library", "versions", "runs", "workers")
    ]
    queries.extend(
        [
            option("download", dict(run_id=ID)),
            option("schedule", rev),
            option("attempts", rev, page),
            option("preview", policy),
        ]
    )
    commands = [
        option(
            "save",
            dict(
                title={**reason, "maxLength": 80},
                design=design.DESIGN,
                version=version,
                days={**ID, "maximum": 3660},
                shared={"type": "boolean"},
                archived={"type": "boolean"},
            ),
        ),
        option("generate", dict(**rev, format=format_field)),
        option(
            "publish",
            dict(
                **policy,
                digest={"type": "string", "pattern": "^[0-9a-f]{64}$"},
                reason=reason,
            ),
        ),
        *[option(a, dict(**target, reason=reason)) for a in ("pause", "resume")],
    ]
    for key, options, name in (
        (library.READ, queries, "报表模板、运行证据与排程预演"),
        (library.WRITE, commands, "维护报表、生成文件与管理排程"),
    ):
        write = key == library.WRITE
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=name,
                description="按数据集权限访问。共享只发布当前模板，生成结果本人可见。周期分钟数为零时只运行一次，预演后才能发布。",
                input_schema={"type": "object", "oneOf": options},
                output_schema=shape(
                    {
                        **SCOPE,
                        "action": {"type": "string"},
                        "topic": {"type": "string"},
                        "data": {"type": "object"},
                    }
                ),
                permissions=("report.design", "stock.read")
                if write
                else ("stock.read",),
                effects=("write:report_library",)
                if write
                else ("read:report_library",),
                completion_semantics=Completion.SYNC,
                side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
                preconditions=("限单仓单货主，发布另需共享或排程权，委托仅可查模板",),
                idempotency="命令号与版本" if write else "只读",
                audit_events=("report.saved", "report.generated", "duty.recorded")
                if write
                else (),
                error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
                documentation_ref="help/capabilities/intelligence.md",
            )
        )
