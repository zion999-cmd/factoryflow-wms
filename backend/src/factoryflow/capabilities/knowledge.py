"""Independent, versioned public product references."""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.assistant_settings import NUMBER, TEXT, ITEMS
from factoryflow.capabilities.kitting import shape
from factoryflow.copilot import knowledge as kb

SHOW = "CAP-KB-002"
PUBLISH = "CAP-KB-003"
SEARCH = shape(
    {"query": {**TEXT, "minLength": 1, "maxLength": 160}},
    {
        "offset": NUMBER,
        "category": {
            "enum": ["产品规则", "操作手册", "通用知识", "岗位模板", "能力契约"]
        },
    },
)
RESULT = shape(
    dict(
        version=NUMBER,
        edition=TEXT,
        release=TEXT,
        total=NUMBER,
        offset=NUMBER,
        rows=ITEMS,
    )
)
HASH = {**TEXT, "pattern": "^[0-9a-f]{64}$"}
SPECS = (
    (kb.READ, "检索产品规则、岗位与操作手册", SEARCH, RESULT, "read:product_manual"),
    (
        SHOW,
        "核实知识包与发布历史",
        shape({}, {"offset": NUMBER}),
        shape(
            dict(version=NUMBER, digest=HASH, package={"type": "object"}, history=ITEMS)
        ),
        "read:manual_preview",
    ),
    (
        PUBLISH,
        "发布已核实的知识包",
        shape(
            dict(
                version=NUMBER,
                digest=HASH,
                reason={**TEXT, "minLength": 1, "maxLength": 180},
            )
        ),
        shape(dict(version=NUMBER, release=TEXT)),
        "write:manual_release",
    ),
)


def register(registry):
    for key, title, params, result, effect in SPECS:
        write = key == PUBLISH
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "。仅供参考，不提供实时业务事实。",
                input_schema=params,
                output_schema=result,
                permissions=("copilot.use",) if key == kb.READ else kb.ADMIN,
                effects=(effect,),
                side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
                completion_semantics=Completion.SYNC,
                preconditions=("管理需全局范围本人操作。",),
                idempotency="版本、摘要与命令号" if write else "只读",
                error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
                audit_events=("knowledge.published",) if write else (),
                documentation_ref="help/capabilities/knowledge.md",
            )
        )


def handlers(db, scope, context):
    return {
        kb.READ: lambda p: kb.search(db, context, p),
        SHOW: lambda p: kb.preview(db, context, p),
        PUBLISH: lambda p: kb.publish(db, context, p),
    }
