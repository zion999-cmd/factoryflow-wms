"""P0007 业务审批与待办。分离配置、经办、审批和只读权限。"""
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import document_review_service as service

ID = {"type": "integer", "minimum": 1}
VERSION = {"type": "integer", "minimum": 0}
KIND = {"type": "string", "enum": ["inbound", "outbound", "production"]}
NOTE = {"type": "string", "maxLength": 500}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
PAGE = {"limit": {**ID, "maximum": 100}, "offset": VERSION,
        "search": {"type": "string", "maxLength": 64}}
RULE = {"kind": KIND, "warehouse_id": ID, "owner_id": ID,
        "role_ids": {"type": "array", "items": ID, "maxItems": 5},
        "min_lines": ID, "uom": {"type": "string", "minLength": 1, "maxLength": 16},
        "min_qty": {"type": "string", "pattern": "^[0-9]{1,16}([.][0-9]{1,4})?$"}}
RULE_KEYS = ["kind", "warehouse_id", "owner_id"]


def _input(props, keys=None):
    return {"type": "object", "properties": props, "required": list(props) if keys is None else keys,
            "additionalProperties": False}


def _enum(*choices):
    return {"type": "string", "enum": list(choices)}


START = _input({"action": _enum("submit", "withdraw", "remind"), "document_id": ID,
                "digest": HASH, "revision": VERSION, "rule_version": VERSION, "note": NOTE},
               ["action", "document_id", "digest", "revision", "rule_version"])
READ = _input({**PAGE, "document_id": ID, "view": _enum("mine")}, [])
READ["oneOf"] = [{"required": ["document_id"]}, {"required": ["view"]}]
PREVIEW = _input({**RULE, **PAGE, "action": _enum("read", "preview")}, RULE_KEYS + ["action"])
PREVIEW.update({"if": {"properties": {"action": {"const": "preview"}}},
                "then": {"required": ["role_ids"]}})
APPLY = _input({**RULE, "version": VERSION, "digest": HASH, "reason": NOTE},
               RULE_KEYS + ["role_ids", "version", "digest", "reason"])

def _flows():
    from factoryflow.services.flow_graph import TOPICS
    from factoryflow.services.flow_rules import SOURCES

    def action(verb, props, optional=None):
        fields={"action":_enum(verb),"topic":_enum(*TOPICS),**props}
        return _input({**fields,**(optional or {})}, list(fields))

    drawing=_input({"nodes":{"type":"array","maxItems":64,"items":{"type":"object"}},
                    "edges":{"type":"array","maxItems":128,"items":{"type":"object"}}})
    basis={"version":VERSION,"reason":{"type":"string","minLength":1,"maxLength":255}}
    return (
        {"type":"object","oneOf":[PREVIEW,
            action("flow_read",{},{**PAGE,"revision":ID}),
            action("flow_choices",{"source":_enum("role","person",*SOURCES)},
                   {**PAGE,"role_id":ID,"selected_id":ID}),
            action("flow_preview",basis,{"retire":{"type":"boolean"}}),
            action("flow_simulate",{"version":VERSION,"graph":drawing,"facts":{"type":"object"}})]},
        {"type":"object","oneOf":[APPLY,
            action("flow_save",{**basis,"graph":drawing}),
            action("flow_publish",{**basis,"digest":HASH}),
            action("flow_retire",{**basis,"digest":HASH})]},
    )


CONFIG_READ,CONFIG_WRITE=_flows()

SPECS = {
    "CAP-DOC-001": ("业务审批待办与已处理记录", "approval.read", "read:document_review",
                    _input({**PAGE, "view": _enum("pending", "mine", "processed"), "kind": KIND},
                           ["view"]), ["rows", "total"]),
    "CAP-DOC-002": ("入库单送审、撤回和催办", "inbound.write", "write:document_review",
                    START, ["id", "state", "revision"]),
    "CAP-DOC-003": ("出库单送审、撤回和催办", "outbound.write", "write:document_review",
                    START, ["id", "state", "revision"]),
    "CAP-DOC-004": ("当前步骤的本人签核", "approval.decide", "write:document_review",
                    {"type": "object", "oneOf": [
                        _input({"review_id": ID, "step": ID, "digest": HASH,
                                "action": _enum("approve", "reject"), "note": NOTE}),
                        _input({"action": _enum("handover"), "warehouse_id": ID, "owner_id": ID,
                                "demand_id": ID, "flow_version": ID,
                                "note": {"type": "string", "minLength": 1, "maxLength": 200}}),
                    ]}, ["id", "state"]),
    "CAP-DOC-005": ("审批岗位、条件及规则变更预览", "config.manage", "read:document_review",
                    CONFIG_READ, ["version"]),
    "CAP-DOC-006": ("按已核对的影响应用审批规则", "config.manage", "write:configuration",
                    CONFIG_WRITE, ["version", "digest"]),
    "CAP-DOC-007": ("入库单签核进度与历史", "inbound.read", "read:document_review",
                    READ, []),
    "CAP-DOC-009": ("生产需求送审、撤回和催办", "production.write", "write:document_review",
                    START, ["id", "state", "revision"]),
    "CAP-DOC-010": ("生产需求签核进度与历史", "production.read", "read:document_review", READ, []),
    "CAP-DOC-008": ("出库单签核进度与历史", "outbound.read", "read:document_review",
                    READ, []),
}


def register(registry):
    for cid, (name, permission, effect, schema, result) in SPECS.items():
        write = effect.startswith("write:")
        events = {"CAP-DOC-004": ("approve", "reject"),
                  "CAP-DOC-006": ("rule_changed", "invalidate")}.get(
                      cid, ("submit", "withdraw", "remind", "invalidate") if write else ())
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。按单据及真实仓库、货主授权，不签发强制审批令牌。",
            input_schema=schema, output_schema={"type": "object", **(
                {"required": result} if result else {"oneOf": [
                    {"required": ["required", "revision", "history"]}, {"required": ["rows", "total"]}]})},
            preconditions=("已验证身份及单据数据范围",), permissions=(permission,),
            effects=(effect,), side_effect_level=SideEffect.WRITE if write else SideEffect.READ,
            idempotency="命令信封重放和业务状态校验" if write else "只读",
            completion_semantics=Completion.SYNC, error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=tuple("document_review." + e for e in events),
            documentation_ref="help/capabilities/document-review.md"))


def handlers(session, scope, context):
    def invoke(cid, body):
        if not context or not scope or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("业务审批要求本人登录。")
        actor = context.principal.principal_id
        if cid == "CAP-DOC-001":
            return service.inbox(session, scope, actor, body)
        if cid == "CAP-DOC-004":
            if body["action"] == "handover":
                from factoryflow.services.flow_receipts import handover
                return handover(session,scope,context,body)
            return service.decide(session, scope, actor, body)
        if cid in ("CAP-DOC-005", "CAP-DOC-006"):
            if body.get("action","").startswith("flow_"):
                from factoryflow.services.flow_rules import configure
                return configure(session,context,body)
            return service.configure(session, scope, actor, body, apply=cid == "CAP-DOC-006")
        kind = "inbound" if cid in ("CAP-DOC-002", "CAP-DOC-007") else "outbound"
        if cid in ("CAP-DOC-009", "CAP-DOC-010"):
            kind = "production"
        if cid in ("CAP-DOC-007", "CAP-DOC-008", "CAP-DOC-010") and "view" in body:
            return service.inbox(session, scope, actor, {**body, "kind": kind})
        return service.by_document(session, scope, actor, kind, body,
                                   write=cid in ("CAP-DOC-002", "CAP-DOC-003", "CAP-DOC-009"))

    return {cid: (lambda body, key=cid: invoke(key, body)) for cid in SPECS}
