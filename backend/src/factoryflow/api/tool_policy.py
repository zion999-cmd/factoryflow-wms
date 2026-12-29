"""D0031. Explicit surface for models. Discovery does not confer execution rights."""

from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import HTTPException

# Only reviewed contracts. Mixed read/write contracts cannot be exposed as queries.
QUERIES = frozenset(
    "CAP-" + key
    for key in (
        "KB-001 OPEN-003 IE-006 VAS-001 KIT-001 XD-001 CFG-001 CFG-003 CNT-012 CNT-013 DSN-001 DSN-007 HU-007 IN-005 IN-009 IN-015 "
        "INC-001 INV-001 INV-008 INV-011 INV-014 INV-017 MD-001 OUT-009 OUT-015 PA-006 "
        "PROD-001 PROD-003 PROD-006 PROD-008 RES-009 RES-013 RET-006 RET-007 "
        "ANA-001 TASK-002 TASK-012 WEB-001 WEB-002 WEB-003 WEB-004 WEB-006 WEB-007 WEB-008 WEB-009 "
        "ALR-001 AUD-003 AUD-004 CFG-004 CFG-005 CNT-008 DOC-001 DOC-007 DOC-008 DOC-010 "
        "DSN-002 IN-013 OPS-003 OUT-017 OUT-020 OUT-022 PROD-009 WEB-005"
    ).split()
) | frozenset(f"CAP-RPT-{i:03}" for i in range(1, 25)) | {"CAP-RPT-026"}
PROPOSALS = {
    "CAP-MD-012",
    "CAP-MD-013",
    "CAP-IN-006",
    "CAP-OUT-001",
    "CAP-OUT-002",
    "CAP-WEB-014",
    "CAP-CNT-001",
} | {
    "CAP-" + k
    for k in (
        "CNT-014 MV-003 OUT-016 PA-004 RET-001 TASK-008 WEB-010 WEB-012 "
        "WEB-013 WEB-015 WEB-017"
    ).split()
}
# Mixed contracts stay at proposal level, even for a read-like subaction.
ACTIONS = {
    "CAP-" + key: frozenset(verbs.split())
    for key, verbs in {
        "RPT-024": "library",
        "RPT-025": "save",
        "RPT-026": "partners rules batches detail",
        "MD-012": "create",
        "MD-013": "create",
        "MD-009": "create",
        "MD-010": "create",
        "MD-011": "create_lot",
        "HU-008": "create",
        "HU-009": "register",
        "CFG-007": "create",
        "RES-008": "create_aisle create_rack create_workstation",
        "WEB-016": "create",
        "DOC-002": "submit withdraw remind",
        "DOC-003": "submit withdraw remind",
        "DOC-009": "submit withdraw remind",
        "IE-001": "evaluate create_task",
        "IN-014": "create revise cancel",
        "OUT-014": "create add_orders remove_order preview",
        "PROD-002": "create revise release",
        "PROD-005": "prepare",
        "RES-011": "plan create_removal_task",
        "RES-013": "recommend get_config route stations",
        "ANA-001": "list class_of",
    }.items()
}
PROPOSALS |= ACTIONS.keys() - QUERIES

# Only non-physical, independently approved operations may be executed by delegation.
APPROVED = {"CAP-RET-004", "CAP-IN-012"}
# Only bound while calling the gateway for a locked, confirmed step. No HTTP flag or header.
_plan = ContextVar("assistant_authorized_step", default=None)


@contextmanager
def authorized_step(context, step):
    token = _plan.set((context, step))
    try:
        yield
    finally:
        _plan.reset(token)


def allowed_action(key, data):
    if key in ACTIONS and data.get("action") not in ACTIONS[key]:
        return False
    if key == "CAP-RPT-025":
        return (data.get("shared") is False and data.get("archived") is False
                and data.get("version") == 0)
    return key != "CAP-RET-004" or data.get("post") is False


def mode(contract):
    key = contract.capability_id
    if (
        key in QUERIES
        and contract.side_effect_level == "read"
        and not contract.approval_scope_fields
    ):
        return "query"
    if key in APPROVED and contract.approval_scope_fields:
        return "approval"
    if key in PROPOSALS and not contract.approval_scope_fields:
        return "proposal"
    return "human"


def is_agent(context):
    return context.principal.principal_type.value == "agent"


def eligible(contract, context):
    if context.principal.principal_type.value == "service" and "schedule.run" in context.permissions:
        return contract.capability_id in {"CAP-SCH-003", "CAP-SCH-004"}
    if not is_agent(context):
        return True
    if not context.delegation:
        return False
    if mode(contract) in {"query", "approval"}:
        return True
    permit = _plan.get()
    return bool(
        permit
        and permit[0] is context
        and permit[1]["key"] == contract.capability_id
        and mode(contract) == "proposal"
        and permit[1].get("confirmed")
    )


def confirmed_delegator(context, key, payload):
    """Only a worker-bound, reviewed digital step can name its responsible person."""
    bound = _plan.get()
    if not (is_agent(context) and context.delegation and bound and bound[0] is context):
        return None
    step = bound[1]
    if (key in PROPOSALS and step.get("confirmed") and step["key"] == key
            and step["payload"] == payload and allowed_action(key, payload)):
        return context.delegation.delegator_id
    return None


def enforce_agent(contract, context, body):
    if not is_agent(context):
        return
    policy = mode(contract)
    if allowed_action(contract.capability_id, body.payload):
        if policy == "query":
            return
        if policy == "approval" and body.command_ref and body.approval_token:
            return
        if policy == "proposal" and eligible(contract, context):
            step = _plan.get()[1]
            if body.command_ref == step["ref"] and body.payload == step["payload"]:
                return
    raise HTTPException(403, "代理须取得绑定本步的授权，不得确认实物或直接过账。")


def model_schema(contract):
    """Advertise only the model actions, without altering the original HTTP contract."""
    from copy import deepcopy

    schema = deepcopy(contract.input_schema)
    allowed = ACTIONS.get(contract.capability_id)
    if allowed:
        if "oneOf" in schema:
            schema["oneOf"] = [
                item
                for item in schema["oneOf"]
                if item["properties"]["action"]["const"] in allowed
            ]
        else:
            schema["properties"]["action"]["enum"] = sorted(allowed)
    if contract.capability_id == "CAP-RPT-025":
        for item in schema["oneOf"]:
            for k,v in (("version",0),("shared",False),("archived",False)):
                item["properties"][k]={"const":v}
    if contract.capability_id == "CAP-RET-004":
        schema["properties"]["post"] = {"const": False}
        schema["required"] = sorted(set(schema.get("required", ())) | {"post"})
    return schema
