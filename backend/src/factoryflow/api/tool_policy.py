"""D0031. Explicit surface for models. Discovery does not confer execution rights."""
from fastapi import HTTPException

# Only reviewed contracts. Mixed read/write contracts cannot be exposed as queries.
QUERIES = frozenset("CAP-" + key for key in (
    "CFG-001 CFG-003 CNT-012 CNT-013 DSN-001 DSN-007 HU-007 IN-005 IN-009 IN-015 "
    "INC-001 INV-001 INV-008 INV-011 INV-014 INV-017 MD-001 OUT-009 OUT-015 PA-006 "
    "PROD-001 PROD-003 PROD-006 PROD-008 RES-009 RES-013 RET-006 RET-007 "
    "TASK-002 TASK-012 WEB-001 WEB-002 WEB-003 WEB-004 WEB-006 WEB-007 WEB-008 WEB-009 "
    "ALR-001"
).split()) | frozenset(f"CAP-RPT-{i:03}" for i in range(1, 23))
PROPOSALS = {"CAP-MD-012", "CAP-MD-013", "CAP-IN-006", "CAP-OUT-001", "CAP-OUT-002",
             "CAP-WEB-014", "CAP-CNT-001"}
# Only non-physical, independently approved operations may be executed by delegation.
APPROVED = {"CAP-RET-004"}


def mode(contract):
    key = contract.capability_id
    if key in QUERIES and contract.side_effect_level == "read" and not contract.approval_scope_fields:
        return "query"
    if key in APPROVED and contract.approval_scope_fields:
        return "approval"
    if key in PROPOSALS and not contract.approval_scope_fields:
        return "proposal"
    return "human"


def is_agent(context):
    return context.principal.principal_type.value == "agent"


def eligible(contract, context):
    return not is_agent(context) or (context.delegation is not None
                                     and mode(contract) in {"query", "approval"})


def enforce_agent(contract, context, body):
    if not is_agent(context):
        return
    if mode(contract) == "query":
        return
    if (mode(contract) != "approval" or not body.command_ref or not body.approval_token
            or body.payload.get("post") is not False):
        raise HTTPException(403, "代理只能提交经独立许可的申请，不得确认实物或直接过账。")
