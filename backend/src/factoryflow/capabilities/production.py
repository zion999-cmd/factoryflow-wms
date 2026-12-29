"""标准生产物流。查询与写入分开，不允许经工单接口直接写在手。"""
from factoryflow.capabilities import business_reasons
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import production_settlement as settlement
from factoryflow.services import production_execution as execution, production_notice as notice
from factoryflow.services import production_service as service, material_coverage, production_reservation

ID = {"type": "integer", "minimum": 1}
CODE = {"type": "string", "minLength": 1, "maxLength": 64}
TEXT = {"type": "string", "maxLength": 240}
SCOPE = {"warehouse_id": ID, "owner_id": ID}
KEY = {"order_id": ID, "version": ID}


def schema(props, required=None):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required,
            "additionalProperties": False}


LINES = {"type": "array", "minItems": 1, "maxItems": 100, "items": schema({
    "product_id": ID, "qty": {"type": "string", "pattern": r"^[0-9]{1,16}([.][0-9]{1,4})?$"},
    "uom": {"type": "string", "minLength": 1, "maxLength": 16}})}
INTENT = {"location_id": ID, "required_at": CODE, "lines": LINES, "note": TEXT,
          "priority": {"enum": ["normal", "urgent"]}, "custody": {"enum": ["wms", "mes"]}}
READ = schema({**SCOPE, "order_id": ID, "product_id": ID, "search": {"type": "string", "maxLength": 64},
               "state": {"enum": ["draft", "released", "cancelled", "closed"]},
               "limit": {**ID, "maximum": 100}, "offset": {"type": "integer", "minimum": 0}}, [])
WRITE = {"type": "object", "oneOf": []}
for action, fields in {
    "create": {**SCOPE, "order_no": CODE, **INTENT}, "revise": {**KEY, "reason": TEXT, **INTENT},
    "cancel": {**KEY, "reason": TEXT}, "release": KEY,
}.items():
    WRITE["oneOf"].append(schema({"action": {"const": action}, **fields},
                                 ["action"] + [key for key in fields if key != "note"]))


def register(registry):
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-009", name="预览生产停供与结单影响及处置历史",
        description="逐物料核实预占、出账、消耗、制造实退及未结工作。仅返回当前允许动作。",
        input_schema=schema(KEY), output_schema={"type": "object",
            "required": ["allowed", "lines", "blockers", "history"],
            "properties": {key: {"type": "array"} for key in ("allowed", "lines", "blockers", "history")}},
        permissions=settlement.READ, effects=("read:production",),
        side_effect_level=SideEffect.READ, completion_semantics=Completion.SYNC,
        preconditions=("工单版本及生产、库存、任务与入库读取范围",), idempotency="只读",
        error_codes=("CONFLICT",), audit_events=(), documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-010", name="停止生产供料、撤销未实作需求或核清结单",
        description="锁内核对现场及同一预览。停止供料不自动释放，取消与关闭只解除未用占用。",
        input_schema=schema({**KEY, "action": {"enum": ["stop", "cancel", "close"]},
                             "digest": {"type": "string", "pattern": "^[a-f0-9]{64}$"}, "reason": TEXT}),
        output_schema={"type": "object", "required": ["version", "order_no", "state", "action"],
            "properties": {"version": ID, "order_no": CODE, "state": CODE, "action": CODE}},
        permissions=settlement.WRITE, effects=("write:production", "write:reservation"),
        side_effect_level=SideEffect.WRITE, completion_semantics=Completion.SYNC,
        preconditions=("下达工单、全量现场预览及处置依据",), idempotency="命令信封、当前工单版本及摘要",
        error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=("production.settle.stop", "production.settle.cancel", "production.settle.close"),
        documentation_ref="help/capabilities/production.md"))
    base = {**KEY, "reference": CODE}
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-007", name="登记完工或制造退回并关联入库草稿",
        description="按已下达工单登记单一产出批次或按接管任务登记余料、不良退回，须单独实收。",
        input_schema={"type": "object", "oneOf": [
            schema({**base, "kind": {"const": "finished"}, "item": LINES["items"], "lot": CODE},
                   [*base, "kind", "item"]),
            schema({**base, "kind": {"enum": ["unused", "defect"]}, "task_id": ID,
                    "qty": LINES["items"]["properties"]["qty"]})]},
        output_schema={"type": "object", "required": ["version", "reference", "inbound_id", "inbound_no", "kind"],
            "properties": {"version": ID, "reference": CODE, "inbound_id": ID, "inbound_no": CODE, "kind": CODE}},
        permissions=notice.PERMISSIONS, effects=("write:production", "write:inbound_order"),
        side_effect_level=SideEffect.WRITE, completion_semantics=Completion.SYNC,
        preconditions=("已下达工单，制造退料须有实际接管和剩余量",),
        idempotency="命令信封、仓库货主通知引用和版本", error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=("production.notice", "inbound_order.created"), documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-008", name="按工单核实完工与退料入库进度",
        description="分页核对每笔原始通知、入库草稿、实际接收和已完成上架。",
        input_schema=schema({**KEY, "limit": READ["properties"]["limit"], "offset": READ["properties"]["offset"]},
                            list(KEY)),
        output_schema={"type": "object", "required": ["rows", "total"], "properties": {
            "rows": {"type": "array"}, "total": {"type": "integer"}}},
        permissions=("production.read", "inbound.read", "stock.read"), effects=("read:production",),
        side_effect_level=SideEffect.READ, completion_semantics=Completion.SYNC,
        preconditions=("原工单及相关收货范围",), idempotency="只读", error_codes=("CONFLICT",),
        audit_events=(), documentation_ref="help/capabilities/production.md"))
    forms = []
    for action in ("prepare", "withdraw", "deliver", "handover", "consume", "return"):
        props = {**KEY, "action": {"const": action}, "event_no": CODE, "qty": LINES["items"]["properties"]["qty"],
                 ("piece_id" if action == "prepare" else "task_id"): ID}
        if action in ("deliver", "return"):
            props["destination"] = CODE
        if action in ("return", "withdraw"):
            props["note"] = {"type": "string", "minLength": 1, "maxLength": 200}
        forms.append(schema({**props, "serial": {"type": "string", "maxLength": 128}}, list(props)))
    business_reasons.register(registry, CapabilityContract(
        capability_id="CAP-PROD-005", name="按工单备料、送达、交接、消耗与退料",
        description="按真实工单占用和现场凭据分批执行，仓管线边在消耗时出账，制造接管在交接时出账。",
        input_schema={"type": "object", "oneOf": forms},
        output_schema={"type": "object", "required": ["version", "task_id", "event_no", "action", "qty", "issued"],
            "properties": {"version": ID, "task_id": ID, "event_no": CODE, "action": CODE, "qty": CODE, "issued": CODE}},
        permissions=execution.PERMISSIONS, effects=("write:stock", "write:task_execution", "write:production"),
        side_effect_level=SideEffect.WRITE, completion_semantics=Completion.SYNC,
        preconditions=("下达工单、未结实物、原任务和授权的生产岗位",),
        idempotency="命令信封、仓库货主唯一实作凭据、工单版本", error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=tuple("production." + form["properties"]["action"]["const"] for form in forms) + ("production.delegated",),
        documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-006", name="核对生产可备实物与任务交接记录",
        description="展示当前未排任务的占用、任务实际经办人、现场事件、剩余量及逐笔出账。",
        input_schema=schema(KEY), output_schema={"type": "object", "required": ["positions", "feeds"],
            "properties": {"positions": {"type": "array"}, "feeds": {"type": "array"}}},
        permissions=("production.read", "stock.read", "task.read"), effects=("read:production",),
        side_effect_level=SideEffect.READ, completion_semantics=Completion.SYNC,
        preconditions=("工单当前版本、整单仓库货主及库存和任务读取权限",), idempotency="只读",
        error_codes=("CONFLICT",), audit_events=(), documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-004", name="按工单预占、补占及释放未执行占用",
        description="按剩余需求和实际货主预占可用库存，分次补足，释放须核对未执行状态。均不改变在手。",
        input_schema={"type": "object", "oneOf": [schema({**KEY, "action": {"const": "reserve"}}),
            schema({**KEY, "action": {"const": "release_claims"}, "reason": TEXT})]},
        output_schema={"type": "object", "required": ["order_no", "version", "lines"],
            "properties": {"version": ID, "order_no": CODE, "lines": {"type": "array"}}},
        permissions=("production.write", "stock.read"), effects=("write:reservation",),
        side_effect_level=SideEffect.WRITE, completion_semantics=Completion.SYNC,
        preconditions=("已下达工单、真实批次、仓库和货主授权、当前版本",),
        idempotency="命令信封、工单版本及预占组业务来源", error_codes=("VALIDATION_ERROR", "CONFLICT"),
        audit_events=("production.reserve", "production.release_claims"),
        documentation_ref="help/capabilities/production.md"))
    registry.register(CapabilityContract(
        capability_id="CAP-PROD-003", name="工单齐套与突发物料需求只读测算",
        description="按物料基本单位核对可用、到期风险、未占用需求、缺口与计划供应。先保障现有需求，不改变原单或库存。",
        input_schema={"type": "object", "oneOf": [schema(KEY), schema({**SCOPE, "required_at": CODE, "lines": LINES})]},
        output_schema={"type": "object", "required": ["as_of", "required_at", "ready", "rows"], "properties": {
            "as_of": CODE, "required_at": CODE, "ready": {"type": "boolean"},
            "rows": {"type": "array", "items": {"type": "object", "required": [
                "issued", "covered", "blocked_claim", "positions", "product_id", "sku", "qty", "uom", "available", "expires_before_need", "sales", "production",
                "remaining", "gap", "prior_gap", "at_risk_if_prioritised", "scheduled", "expected", "delayed",
                "later_or_unknown"]}}}},
        permissions=("production.read", "stock.read", "inbound.read", "outbound.read"),
        effects=("read:production",), side_effect_level=SideEffect.READ, completion_semantics=Completion.SYNC,
        preconditions=("授权的工单版本或同仓同货主的展开需求",), idempotency="只读",
        error_codes=("VALIDATION_ERROR", "CONFLICT"), audit_events=(),
        documentation_ref="help/capabilities/production.md"))
    for cid, name, permission, inputs, outputs, events in (
        ("CAP-PROD-001", "按仓库货主查询工单与展开物料需求", "production.read", READ,
         ["rows", "total"], ()),
        ("CAP-PROD-002", "登记、修订、取消草稿及下达工单需求", "production.write", WRITE,
         ["id", "order_no", "state", "version", "lines"],
         ("production.create", "production.revise", "production.cancel", "production.release", "production.delegated")),
    ):
        registry.register(CapabilityContract(
            capability_id=cid, name=name, description=name + "。工单意图不等于领用或消耗，下达须按本版审批。",
            input_schema=inputs, output_schema={"type": "object", "required": outputs, "properties": {
                "rows": {"type": "array"}, "total": {"type": "integer"}, "id": ID,
                "order_no": CODE, "state": {"type": "string"}, "version": ID, "lines": {"type": "array"}}},
            permissions=(permission,), effects=("write:production" if events else "read:production",),
            side_effect_level=SideEffect.WRITE if events else SideEffect.READ, completion_semantics=Completion.SYNC,
            preconditions=("仓库、货主与全部物料授权，工单按基本单位表达展开需求",),
            idempotency="命令信封、同仓同货主工单引用及版本" if events else "只读",
            error_codes=("VALIDATION_ERROR", "CONFLICT"), audit_events=events,
            documentation_ref="help/capabilities/production.md"))


def handlers(session, scope, context):
    def change(payload, service_method=service.change, key=None):
        if context and context.delegation and key:
            from factoryflow.api.tool_policy import confirmed_delegator
            from factoryflow.audit.service import record_audit
            from factoryflow.services import document_review_service as review
            from factoryflow.services.locked_access import require_current

            person = confirmed_delegator(context, key, payload)
            if not person:
                raise PermissionDenied("仅限本人已确认的数字化工单步骤。")
            if payload["action"] == "create":
                wh, owner = payload["warehouse_id"], payload["owner_id"]
                review._scope(scope, wh, owner)
            else:
                order = review._document(session, scope, "production", payload["order_id"])
                wh, owner = order.warehouse_id, order.owner_id
            review._lock(session, wh)
            rights = execution.PERMISSIONS if key == "CAP-PROD-005" else ("production.write",)
            require_current(session, context, set(rights), wh, owner)
            result = service_method(session, scope, person, payload)
            record_audit(session, action="production.delegated", actor_type="user", actor_id=person,
                         entity_type="production_order", entity_id=payload.get("order_id") or result["id"],
                         metadata={"agent": context.principal.principal_id, "action": payload["action"],
                                   "delegation_id": context.delegation.delegation_id, "capability": key,
                                   "version": result["version"], "warehouse_id": wh, "owner_id": owner})
            return result
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由生产物料经办人登录后操作。")
        return service_method(session, scope, context.principal.principal_id, payload)

    def settle(db, selected, actor, body):
        return settlement.dispose(db, selected, actor, body, apply=True)

    return {"CAP-PROD-009": lambda body: settlement.dispose(session, scope, None, body, apply=False),
            "CAP-PROD-010": lambda body: change(body, settle),
            "CAP-PROD-007": lambda body: change(body, notice.create),
            "CAP-PROD-008": lambda body: notice.view(session, scope, body),
            "CAP-PROD-005": lambda body: change(body, execution.apply, key="CAP-PROD-005"),
            "CAP-PROD-006": lambda body: execution.view(session, scope, body),
            "CAP-PROD-004": lambda body: change(body, production_reservation.apply),
            "CAP-PROD-003": lambda body: material_coverage.analyse(session, scope, body),
            "CAP-PROD-001": lambda body: service.page(session, scope, body),
            "CAP-PROD-002": lambda body: change(body, key="CAP-PROD-002")}
