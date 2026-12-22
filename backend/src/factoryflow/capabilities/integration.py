"""集成可发现入口，服务主体不得使用操作员入口。"""
from factoryflow.adapters.standard.schema import CODE, SCHEMAS
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.capabilities.alerts import ID, NOTE, PAGE, DIGEST
from factoryflow.capabilities.production import SCOPE, schema
from factoryflow.services import integration_gateway as gateway

BASE = {**SCOPE, "kind": {"enum": list(SCHEMAS)}}
PEER = {"peer": CODE}
QUERY = {**PAGE, "search": {"type": "string", "maxLength": 64}}
OBJECT = {"type": "object"}
CONFIG = {**PEER, "version": {"type": "integer", "minimum": 0}, "enabled": {"type": "boolean"},
          "sample": OBJECT, "negative": OBJECT}
MESSAGE = {**PEER, "message_id": CODE}
STATES = {"enum": ["received", "waiting", "failed", "executed", "rejected", "disputed", "resolved"]}
RESULT = schema({"message_id": CODE, "version": ID, "state": STATES})
PAGE_RESULT = schema({"rows": {"type": "array", "items": OBJECT}, "total": {"type": "integer"}})


def variant(action, required, extra=None):
    fields = {**BASE, "action": {"const": action}, **required}
    return schema({**fields, **(extra or {})}, list(fields))


def configuration(action, extra):
    return {**variant(action, {**CONFIG, **extra}, {"mapping": OBJECT, "restore": ID}),
            "oneOf": [{"required": ["mapping"]}, {"required": ["restore"]}]}


OPS = {
    "CAP-IGW-001": ("接收外部意图、投递结果和登记回执", gateway.EXCHANGE, [
        variant("accept", {"message": OBJECT}), variant("poll", {}), variant("ack", {"event": CODE}),
        variant("compare", {"event": CODE, "observed": OBJECT, "check_version": ID})],
        {"type": "object", "oneOf": [
            schema({"kind": BASE["kind"], "message_id": CODE, "state": STATES, "duplicate": {"type": "boolean"}}),
            schema({"kind": BASE["kind"], "events": {"type": "array", "items": OBJECT}}),
            schema({"kind": BASE["kind"], "comparison": CODE, "event": CODE}),
            schema({"kind": BASE["kind"], "confirmed": {"const": True}, "event": CODE})]}, ("write:integration",)),
    "CAP-IGW-002": ("查询集成运行、查看消息和测试映射", gateway.READ, [
        variant("services", {}, QUERY), variant("templates", PEER), variant("routes", {}, QUERY), variant("releases", PEER, PAGE),
        variant("messages", PEER, {**QUERY, "state": STATES}), variant("detail", MESSAGE),
        configuration("preview", {})],
        {"type": "object", "oneOf": [PAGE_RESULT, {"required": ["envelope", "result", "events"]},
                                    schema({"digest": DIGEST, "sample": OBJECT, "impact": OBJECT,
                                            "version": CONFIG["version"]})]}, ("read:integration",)),
    "CAP-IGW-003": ("发布或回退路由版本", gateway.MANAGE, [
        configuration("publish", {"digest": DIGEST, **NOTE})],
        schema({"version": ID, "enabled": {"type": "boolean"}}), ("write:integration",)),
    "CAP-IGW-004": ("执行业务消息、重试、拒绝或复核结果", gateway.OPERATE, [
        variant(a, {**MESSAGE, "version": ID, **NOTE}) for a in ("process", "reject", "refresh", "resolve")]+[
        variant("verify", {**MESSAGE, "version": ID, "event": CODE, **NOTE})],
        RESULT, ("write:integration", "write:production", "write:arrival_notice")),
}


def register(registry):
    for cid, (name, perms, variants, output, effects) in OPS.items():
        write = cid != "CAP-IGW-002"
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。接收与业务执行、实绩、回执相互独立。",
            input_schema={"type": "object", "oneOf": variants}, output_schema=output,
            permissions=perms, effects=effects, completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            preconditions=(("仅绑定服务账号，明确仓库及货主。" if cid == "CAP-IGW-001" else
                            "人员本人，按类型核实来源读写权限及本版审批，查看映射另需配置权。"),),
            idempotency="命令号及完整授权，另按路由、消息号、幂等键及外部单据版本防重。" if write else "只读",
            error_codes=("CONFLICT", "VALIDATION_ERROR", "PERMISSION_DENIED"),
            audit_events=(gateway.AUDIT,) if write else (), documentation_ref="help/capabilities/integration.md"))


def handlers(db, context):
    return {cid: lambda data: gateway.execute(db, context, data) for cid in OPS}
