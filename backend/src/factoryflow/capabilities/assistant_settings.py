"""模型配置属于平台操作，不能委托模型修改自身配置。"""

from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.kitting import shape
from factoryflow.copilot import publication as svc

LIST = "CAP-AIM-001"
PROBE = "CAP-AIM-002"
DEPLOY = "CAP-AIM-003"
INFO = "CAP-AIM-004"
NUMBER = {"type": "integer", "minimum": 0, "maximum": 2147483647}
TEXT = {"type": "string"}
ITEMS = {"type": "array", "items": {"type": "object"}}
FLAG = {"type": "boolean"}
CATALOG = shape(
    {
        "version": NUMBER,
        "connections": ITEMS,
        "history": ITEMS,
        "stats": {"type": "object"},
        "note": TEXT,
    }
)
CHECK = shape(
    {
        "connection": {**TEXT, "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,39}$"},
        "model": {**TEXT, "minLength": 1, "maxLength": 128},
        "sharing": {"enum": list(svc.LEVELS)},
        "version": NUMBER,
    }
)
PUBLISH = shape(
    {
        "enabled": FLAG,
        "version": NUMBER,
        "reason": {**TEXT, "minLength": 1, "maxLength": 180},
    },
    {"probe_ref": {**TEXT, "minLength": 1, "maxLength": 96}},
)
PROFILE = shape(
    {"available": FLAG},
    {
        **{
            k: TEXT
            for k in ("connection", "model", "protocol", "sharing", "reason", "consent")
        },
        "version": NUMBER,
        "remote": FLAG,
        "unconfigured": FLAG,
    },
)
SPECS = (
    (
        LIST,
        "模型登记、版本及运行诊断",
        shape({}, {"offset": NUMBER}),
        CATALOG,
        "read:models",
    ),
    (
        PROBE,
        "检测模型连接及工具兼容性",
        CHECK,
        shape(
            {
                "state": TEXT,
                "profile": {"type": "object"},
                "version": NUMBER,
                "reported": {"type": ["integer", "null"]},
            }
        ),
        "write:model_probe",
    ),
    (
        DEPLOY,
        "发布模型或停用推理",
        PUBLISH,
        shape({"version": NUMBER, "enabled": FLAG}),
        "write:model_release",
    ),
    (
        INFO,
        "核对本人模型与发送范围",
        shape({}, {"expected_version": NUMBER}),
        PROFILE,
        "read:model_notice",
    ),
)


def register(registry):
    for key, title, params, result, effect in SPECS:
        write = key in (PROBE, DEPLOY)
        registry.register(
            CapabilityContract(
                capability_id=key,
                name=title,
                description=title + "，密钥仅在服务端。",
                input_schema=params,
                output_schema=result,
                permissions=svc.USE if key == INFO else svc.ADMIN,
                effects=(effect,),
                side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
                completion_semantics=Completion.SYNC,
                preconditions=("本人操作，管理另需全局范围。",),
                idempotency="命令号、版本和本人检测凭证" if write else "只读",
                error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
                audit_events=(
                    ("model.probed",) if key == PROBE else ("model.published",)
                )
                if write
                else (),
                documentation_ref="help/capabilities/assistant-settings.md",
            )
        )


def handlers(db, scope, context):
    return {
        LIST: lambda p: svc.catalog(db, context, p),
        PROBE: lambda p: svc.probe(db, context, p),
        DEPLOY: lambda p: svc.publish(db, context, p),
        INFO: lambda p: svc.notice(db, context, p),
    }
