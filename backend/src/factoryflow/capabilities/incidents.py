"""库存异常读取、经办和判定。核销仍用强制审批。"""
from factoryflow.capabilities import business_reasons
from factoryflow.capabilities import CapabilityContract, Completion, SideEffect
from factoryflow.security import PermissionDenied
from factoryflow.services import incident_service as service

ID = {"type": "integer", "minimum": 1}
CODE = {"type": "string", "minLength": 1, "maxLength": 64}
CATEGORY = {"enum": ["damage", "contamination", "deterioration", "expiry", "packaging", "loss", "quality"]}
STAGE = {"enum": ["receiving", "storage", "picking", "transfer", "production", "return", "counting"]}
EVIDENCE = {"note": {**CODE, "maxLength": 240}, "evidence": {**CODE, "maxLength": 120}}
KEY = {"incident_id": ID, "version": ID, **EVIDENCE}


def schema(props, required=None):
    return {"type": "object", "properties": props, "required": list(props) if required is None else required,
            "additionalProperties": False}


QUERY = schema({"warehouse_id": ID, "owner_id": ID, "incident_id": ID, "category": CATEGORY,
                "search": {"type": "string", "maxLength": 64}, "state": {"enum": list(service.NEXT)},
                "limit": {**ID, "maximum": 100}, "offset": {"type": "integer", "minimum": 0}}, [])
REPORT = schema({"action": {"const": "report"}, "warehouse_id": ID, "owner_id": ID, "reference": CODE,
                 "stage": STAGE, "category": CATEGORY, "identity_id": ID, "location_id": ID,
                 "qty": {"type": "string", "pattern": r"^[0-9]{1,16}([.][0-9]{1,4})?$"}, **EVIDENCE})
REPORT["properties"].update(demand_id=ID, flow_version=ID)
REPORT["if"] = {"anyOf": [{"required": ["demand_id"]}, {"required": ["flow_version"]}]}
REPORT["then"] = {"required": ["demand_id", "flow_version"], "properties": {"stage": {"const": "receiving"}}}
WORK = ["take", "investigate", "recover", "dispose", "close"]
DECIDE = ["restore", "scrap", "reject", "repack"]
PACK = schema({**KEY, "target_id": ID, "target": CODE, "source": CODE,
               "serial": {**CODE, "maxLength": 128}, "location": CODE},
              [*KEY, "target_id", "target", "location"])


#: Refusals a capability documents beyond the two common ones: repacking checks container and
#: location limits through the equipment rules, so that outcome is part of its contract.
EXTRA_ERRORS = {"CAP-INC-004": ("EQUIPMENT_RULE_VIOLATION",)}


def register(registry):
    for cid, name, permissions, inputs, effects, actions in (
        ("CAP-INC-001", "查询库存异常与处置历史", service.READ, QUERY, ("read:incident",), []),
        ("CAP-INC-002", "登记隔离、调查、恢复、实物处置与结案", service.WRITE,
         {"type": "object", "oneOf": [REPORT, schema({"action": {"enum": WORK}, **KEY})]},
         ("write:incident", "write:hold"), ["report", *WORK]),
        ("CAP-INC-004", "按异常判定实际装入或更换容器", service.REPACK,
         PACK, ("write:incident", "write:hold", "write:stock"), ["package"]),
        ("CAP-INC-003", "独立判定异常恢复、换装、报废或退回重查", service.DECIDE,
         schema({"action": {"enum": DECIDE}, **KEY}), ("write:incident",), DECIDE),
    ):
        business_reasons.register(registry, CapabilityContract(
            capability_id=cid, name=name, description=name + "。判定与核销分开，核销后须确认实物去向。",
            input_schema=inputs, output_schema={"type": "object",
                "required": ["id", "version", "state", "reference"] if actions else ["rows", "total"],
                "properties": {"rows": {"type": "array"}, "total": {"type": "integer"},
                               "id": ID, "version": ID, "state": CODE, "reference": CODE}},
            permissions=permissions, effects=effects, completion_semantics=Completion.SYNC,
            side_effect_level=SideEffect.WRITE if actions else SideEffect.READ,
            preconditions=("按实物仓库和货主授权，按原案版本和经办职责处理",),
            idempotency="命令信封、仓库货主发现单号、版本" if actions else "只读",
            error_codes=("VALIDATION_ERROR", "CONFLICT", *EXTRA_ERRORS.get(cid, ())),
            audit_events=tuple("incident." + a for a in actions),
            documentation_ref="help/capabilities/incidents.md"))


def handlers(session, scope, context):
    def change(payload):
        if not context or context.delegation or context.principal.principal_type.value != "user":
            raise PermissionDenied("请由异常经办人本人登录。")
        return service.change(session, scope, context.principal.principal_id, payload)
    def package(payload):
        # The execution contract names its own action; the state machine keeps one entry point.
        return change({**payload, "action": "package"})

    return {"CAP-INC-001": lambda data: service.page(session, scope, data, context),
            "CAP-INC-002": change, "CAP-INC-003": change, "CAP-INC-004": package}
