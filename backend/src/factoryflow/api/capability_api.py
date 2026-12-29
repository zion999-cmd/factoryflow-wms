"""The unified standard API (P0005.1 §7, decision D0010 "capability as API").

One entry point for every capability: `POST /v1/capabilities/{capability_id}`.
Web, PDA, the AI copilot and external systems all call this; there is no per-channel
business path. Identity, permissions, data scope and approvals are injected by the
server from verified facts - never from the request body.

Every domain/security exception is mapped to a status code with a *fixed* public
message here, so no internal detail (SQL, ids, scope contents) leaks.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context
from factoryflow.api import identity_review as iam, receipt_access
from factoryflow.audit.security import audit_business, audit_refusal
from factoryflow.audit.service import record_audit
from factoryflow.approvals import (
    ApiCommand,
    claim_command,
    ApprovalRequest as ApprovalRequestRow,
    DatabaseApprovalVerifier,
    decide as approval_decide,
    describe as approval_describe,
    lookup_command,
    payload_digest,
    record_command,
    request_approval,
    revoke as approval_revoke,
)
from factoryflow.identity import (
    AuthError as IdentityError,
    create_delegation,
    create_principal,
    list_delegations,
    list_sessions,
    revoke_delegation,
    revoke_session,
    rotate_service_credential,
    set_password,
    create_principal as _create_principal,
    create_role,
    grant_role,
    principal_permissions,
    principal_scopes,
    revoke_role,
    set_scopes,
    set_status,
)
from factoryflow.capabilities import ContractError
from factoryflow.capabilities.approval import ApprovalError, ApprovalToken
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.db import get_session
from factoryflow.identity import AuthorizationContext as _Ctx  # noqa: F401  (doc anchor)
from factoryflow.identity import login as identity_login
from factoryflow.identity import logout as identity_logout
from factoryflow.security.authorization import DataScope
from factoryflow.security import (
    ADMITTED_CAPABILITIES,
    AuthorizationContext,
    CapabilityNotAdmitted,
    require_admission,
)

from factoryflow.api.tool_policy import eligible, enforce_agent, is_agent, mode

router = APIRouter()

RESERVED = frozenset(
    {
        "actor_id", "actor", "permissions", "authorized_by", "principal_id",
        "warehouse_ids", "owner_ids", "_approval_grant", "approval_grant",
    }
)


class LoginRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class CapabilityRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    approval_token: str | None = None
    command_ref: str | None = Field(default=None, max_length=96)
    request_id: str | None = Field(default=None, max_length=64)


def _registry():
    from factoryflow.main import get_app_registry

    return get_app_registry()


@router.post("/v1/auth/login")
def login(body: LoginRequest, db: Session = Depends(get_session)) -> dict:
    from factoryflow.security import Unauthenticated

    try:
        result = identity_login(db, code=body.code, password=body.password)
    except Unauthenticated:
        # Persist the failure counter/lock even though the request is refused: a
        # rolled-back counter would make the lockout meaningless.
        db.commit()
        audit_refusal(action="auth.login_failed", entity="app_principal",
                      entity_id=body.code, actor=body.code, reason_code="LOGIN_FAILED",
                      metadata={"note": "credentials refused or principal locked"})
        raise
    # The session row must survive the request.
    db.commit()
    audit_refusal(action="auth.login_succeeded", entity="user_session",
                  entity_id=result["session_id"], actor=result["principal"],
                  reason_code="LOGIN_OK")
    return result


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)



@router.get("/v1/auth/me")
def whoami(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """The verified principal behind this session, with the scope it really holds.

    The web console must never guess its authority from a local role name: it renders the
    permissions and scope the server just verified. Warehouse and owner names come from the
    same rows the authorisation uses, filtered by that scope - a global principal sees all.
    """
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import Warehouse

    # New personnel can authenticate and rotate credentials before the first
    # warehouse exists. This response conveys no business DataScope.
    if (not context.delegation and context.principal.principal_type.value == "user"
            and (context.permissions == {iam.REVIEW} or
                 (not context.global_scope and not context.warehouse_ids and not context.owner_ids))):
        return {"principal_id": context.principal.principal_id, "principal_type": "user",
                "session_id": context.session_id, "permissions": sorted(context.permissions),
                "global_scope": False, "warehouse_ids": [], "owner_ids": [],
                "warehouses": [], "owners": [], "delegated_by": None}

    scope = DataScope.from_context(context)
    if scope.is_global:
        warehouses = db.scalars(select(Warehouse).order_by(Warehouse.code)).all()
        owners = db.scalars(select(Owner).order_by(Owner.code)).all()
    else:
        warehouses = (db.scalars(select(Warehouse).where(
            Warehouse.id.in_(scope.warehouse_ids)).order_by(Warehouse.code)).all()
            if scope.warehouse_ids else [])
        owners = (db.scalars(select(Owner).where(
            Owner.id.in_(scope.owner_ids)).order_by(Owner.code)).all()
            if scope.owner_ids else [])
    return {
        "principal_id": context.principal.principal_id,
        "principal_type": context.principal.principal_type.value,
        "session_id": context.session_id,
        "permissions": sorted(context.permissions),
        "global_scope": scope.is_global,
        "warehouse_ids": sorted(scope.warehouse_ids),
        "owner_ids": sorted(scope.owner_ids),
        "warehouses": [{"id": row.id, "code": row.code, "name": row.name}
                       for row in warehouses],
        "owners": [{"id": row.id, "code": row.code, "name": row.name}
                   for row in owners],
        "delegated_by": (None if context.delegation is None
                         else context.delegation.delegator_id),
    }


@router.post("/v1/auth/password")
def change_own_password(
    body: PasswordChangeRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    from factoryflow.identity import change_password
    from factoryflow.security import Unauthenticated

    try:
        change_password(db, code=context.principal.principal_id,
                        current_password=body.current_password,
                        new_password=body.new_password)
    except Unauthenticated:
        db.commit()          # keep the refusal audit
        raise
    db.commit()
    return {"changed": True, "sessions_revoked": True}


@router.post("/v1/auth/logout")
def logout(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    revoked = identity_logout(db, session_id=context.session_id)
    db.commit()
    audit_refusal(action="auth.logout", entity="user_session",
                  entity_id=context.session_id, actor=context.principal.principal_id,
                  reason_code="LOGOUT")
    return {"revoked": revoked}


@router.get("/v1/capabilities")
def discover(
    context: AuthorizationContext = Depends(get_context),
    limit: int = Query(default=200, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> dict:
    """Capabilities this principal can actually reach (permission + admission).

    Bounded pagination: `limit` is capped at 200 so a caller cannot ask the server to
    build an unbounded response, and `offset` is bounded too.
    """
    items = []
    for contract in _registry().all():
        if contract.capability_id not in ADMITTED_CAPABILITIES:
            continue
        if not set(contract.permissions) <= set(context.permissions):
            continue
        if eligible(contract, context):
            items.append(_describe(contract))
    total = len(items)
    page = items[offset:offset + limit]
    return {"count": len(page), "total": total, "limit": limit, "offset": offset,
            "capabilities": page}


@router.get("/v1/capabilities/{capability_id}")
def describe_capability(
    capability_id: str, context: AuthorizationContext = Depends(get_context)
) -> dict:
    contract = _contract(capability_id, context)
    return _describe(contract)


@router.post("/v1/capabilities/{capability_id}")
def invoke_capability(
    capability_id: str,
    body: CapabilityRequest,
    request: Request,
    response: Response,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    contract = _contract(capability_id, context)
    require_admission(capability_id)
    enforce_agent(contract, context, body)
    if capability_id in {"CAP-SCH-002", "CAP-SCH-004","CAP-SCH-005"} and not (body.command_ref or "").strip():
        raise HTTPException(status_code=422, detail="排程操作必须提供命令号。")

    if capability_id == "CAP-CFG-002" and body.payload.get("action") == "set_requirement" and not (body.command_ref or "").strip():
        raise HTTPException(422, "切换原因要求必须提供命令号。")

    if "business_reason" in body.payload and not (body.command_ref or "").strip():
        raise HTTPException(status_code=422, detail="引用企业原因分类时必须提供命令号。")

    reserved = RESERVED & set(body.payload)
    if reserved:
        raise HTTPException(
            status_code=422,
            detail=f"reserved fields cannot be supplied: {sorted(reserved)}",
        )

    if capability_id in {"CAP-KB-003", "CAP-AIM-002", "CAP-AIM-003"} and not (body.command_ref or "").strip():
        raise HTTPException(status_code=422, detail="模型检测和发布操作必须提供命令号。")
    if capability_id in {"CAP-VAS-002", "CAP-VAS-003", "CAP-VAS-004", "CAP-OPEN-002", "CAP-KIT-002", "CAP-XD-002", "CAP-XD-003"} and not (body.command_ref or "").strip():
        raise HTTPException(status_code=422, detail="期初、增值作业、越库和组拆套必须提供命令号。")
    if capability_id in {"CAP-RES-015", "CAP-ANA-002"} and not (body.command_ref or "").strip():
        raise HTTPException(status_code=422, detail="修改仓储策略必须提供命令号。")

    replay: ApiCommand | None = None
    claimed: ApiCommand | None = None
    if body.command_ref:
        existing = lookup_command(db, body.command_ref)
        if existing is not None:
            if (existing.payload_hash != payload_digest(body.payload)
                    or existing.capability_id != capability_id):
                audit_refusal(action="capability.idempotency_conflict",
                              entity="api_command", entity_id=body.command_ref,
                              actor=context.principal.principal_id,
                              reason_code="IDEMPOTENCY_CONFLICT",
                              metadata={"capability_id": capability_id})
                raise HTTPException(
                    status_code=409,
                    detail="command_ref already used for a different request",
                )
            _authorize_stored_command(db, existing, context, capability_id, contract)
            replay = existing
    if replay is not None:
        audit_refusal(action="capability.idempotent_replay", entity="api_command",
                      entity_id=replay.command_ref,
                      actor=context.principal.principal_id,
                      reason_code="IDEMPOTENT_REPLAY",
                      metadata={"capability_id": capability_id})
        response.status_code = 200
        return {
            "capability_id": capability_id,
            "status": replay.status,
            "result": replay.result,
            "command_ref": replay.command_ref,
            "replayed": True,
        }

    _command_scope = _resolve_command_scope(db, body.payload)
    if capability_id in {"CAP-PROD-002", "CAP-PROD-005"}:
        from factoryflow.domain.production import ProductionOrder
        order_id = _payload_ref(body.payload, "order_id")
        if order_id and (order := db.get(ProductionOrder, order_id)):
            _command_scope = order.warehouse_id, order.owner_id
    if body.command_ref and replay is None:
        # Claim the reference *before* executing: the unique index decides who runs.
        try:
            claimed, already = claim_command(
                db,
                command_ref=body.command_ref,
                capability_id=capability_id,
                principal_id=context.principal.principal_id,
                payload=body.payload,
                required_permissions=sorted(contract.permissions),
                warehouse_id=_command_scope[0],
                owner_id=_command_scope[1],
                warehouse_ids=sorted(context.warehouse_ids),
                owner_ids=sorted(context.owner_ids),
                global_scope=bool(context.global_scope),
                principal_type=str(context.principal.principal_type.value),
                delegated_by=getattr(context.delegation, "delegator_id", None),
                delegation_id=getattr(context.delegation, "delegation_id", None)
                if context.delegation is not None else None,
            )
            if already:
                # Someone else won the reference (or this is a retry): authorise the
                # *stored* command and answer it - never call the handler again.
                _authorize_stored_command(db, claimed, context, capability_id, contract)
                audit_refusal(action="capability.idempotent_replay",
                              entity="api_command", entity_id=claimed.command_ref,
                              actor=context.principal.principal_id,
                              reason_code="IDEMPOTENT_REPLAY",
                              metadata={"capability_id": capability_id})
                return {
                    "capability_id": capability_id,
                    "status": claimed.status,
                    "result": claimed.result,
                    "command_ref": claimed.command_ref,
                    "replayed": True,
                }
            db.flush()
        except IntegrityError:
            # Another caller won the reference between our lookup and our insert. Re-read
            # it: an identical request is a replay (authorised), anything else conflicts.
            db.rollback()
            existing = lookup_command(db, body.command_ref)
            if existing is None:
                raise HTTPException(status_code=409, detail="conflict") from None
            if (existing.payload_hash != payload_digest(body.payload)
                    or existing.capability_id != capability_id):
                raise HTTPException(status_code=409, detail="conflict") from None
            _authorize_stored_command(db, existing, context, capability_id, contract)
            audit_refusal(action="capability.idempotent_replay", entity="api_command",
                          entity_id=existing.command_ref,
                          actor=context.principal.principal_id,
                          reason_code="IDEMPOTENT_REPLAY",
                          metadata={"capability_id": capability_id})
            return {"capability_id": capability_id, "status": existing.status,
                    "result": existing.result, "command_ref": existing.command_ref,
                    "replayed": True}

    client = CapabilityClient(
        db,
        context=context,
        registry=_registry(),
        approval_verifier=DatabaseApprovalVerifier(db),
    )
    if body.approval_token:
        approval_row = approval_request_row(db, body.approval_token)
        if approval_row.approved_for is None:
            # A grant with no proven executor is not usable on the production path.
            raise HTTPException(status_code=400, detail="approval is not bound to an executor")
        if approval_row.approved_for != context.principal.principal_id:
            raise HTTPException(status_code=404, detail="not found")
    token = (
        ApprovalToken(token=body.approval_token, signature="")
        if body.approval_token
        else None
    )
    try:
        payload = dict(body.payload)
        if (capability_id == "CAP-IE-003" and payload.get("action") == "convert"
                and not payload.get("command_ref") and body.command_ref):
            # Keep the original envelope digest. Only adapt the internal posting key.
            from hashlib import sha256
            ref = body.command_ref
            payload["command_ref"] = ref if len(ref) <= 64 else sha256(ref.encode()).hexdigest()
        from factoryflow.services.event_origin import capture

        with capture(db, claimed, payload, context, capability_id):
            result = client.invoke(capability_id, payload, approval=token)
        # Consume inside the business transaction: approval consumption, business facts
        # and audit commit together or not at all (decision 3 closes the old window).
        client.finalise_approval()
        record = claimed
        if record is not None:
            record.result = result
            receipt_access.authorize(db, record, context, contract, payload=body.payload)
            if capability_id.startswith("CAP-IGW-"):
                from factoryflow.services.integration_gateway import required
                record.required_permissions = sorted(set(contract.permissions) | required(body.payload))
            if capability_id in {"CAP-IE-001", "CAP-IE-007"}:
                from factoryflow.services.replenishment_guard import rights, subject
                data = dict(body.payload, action=result["action"])
                record.required_permissions = sorted(rights(data["action"], legacy=capability_id=="CAP-IE-001"))
                if data["action"] != "list_rules":
                    record.warehouse_id, record.owner_id = subject(db, data)
            if capability_id == "CAP-OUT-014":
                from factoryflow.services.wave_access import required
                record.required_permissions = sorted(required(body.payload["action"]))
            if capability_id.startswith("CAP-ALR-"):
                from factoryflow.services.alert_service import required
                record.required_permissions = sorted(set(contract.permissions) | required(body.payload))
            if capability_id == "CAP-RET-004":
                from factoryflow.services.incident_service import PREFIX, WRITE
                if body.payload["doc_no"].startswith(PREFIX):
                    # 原案核销还要求异常经办权限，命令查询和幂等重放同样校验。
                    record.required_permissions = sorted(set(contract.permissions).union(WRITE))
        source = getattr(request.state, "verified_origin", None)
        if source is None:
            channel = request.headers.get("X-FFWMS-Client")
            source = channel if channel in {"cli", "mcp", "pda", "web"} else "api"
        audit_business(db, action="capability.invoked", entity="capability",
                       entity_id=capability_id, actor=context.principal.principal_id,
                       metadata={"command_ref": body.command_ref or "",
                                 "approval_used": bool(token), "client": source,
                                 "principal_type": context.principal.principal_type.value,
                                 "delegated_by": context.delegation.delegator_id if context.delegation else None,
                                 "input_digest": payload_digest(body.payload),
                                 "call_id": body.request_id or "", "result": "succeeded"})
        db.commit()
        _fault_after_commit()
    except IntegrityError:
        # Two callers raced on the same natural key (document number, command ref):
        # the database is the last word, and the answer is a defined conflict, not a 500.
        db.rollback()
        client.abandon_approval()
        audit_refusal(action="capability.unique_conflict", entity="capability",
                      entity_id=capability_id, actor=context.principal.principal_id,
                      reason_code="CONFLICT")
        raise HTTPException(status_code=409, detail="conflict") from None
    except BaseException:
        db.rollback()
        client.abandon_approval()
        raise
    return {
        "capability_id": capability_id,
        "status": "succeeded",
        "result": result,
        "command_ref": None if record is None else record.command_ref,
        "request_id": body.request_id or getattr(request.state, "request_id", None),
        "approval_consumed": token is not None,
        "contract": contract.capability_id,
    }


def _contract(capability_id: str, context: AuthorizationContext):
    try:
        contract = _registry().get(capability_id)
    except ContractError as exc:
        raise HTTPException(status_code=404, detail="not found") from exc
    if capability_id not in ADMITTED_CAPABILITIES:
        # Not admitted and not permitted look identical on purpose.
        raise HTTPException(status_code=404, detail="not found")
    if not set(contract.permissions) <= set(context.permissions):
        raise HTTPException(status_code=404, detail="not found")
    if not eligible(contract, context):
        raise HTTPException(status_code=404, detail="not found")
    return contract


def _describe(contract) -> dict:
    return {
        "capability_id": contract.capability_id,
        "name": contract.name,
        "contract_version": contract.contract_version,
        "model_policy": mode(contract),
        "description": contract.description,
        "side_effect_level": str(contract.side_effect_level),
        "permissions": list(contract.permissions),
        "approval_required": bool(contract.approval_scope_fields),
        "approval_scope_fields": list(contract.approval_scope_fields),
        "completion_semantics": str(contract.completion_semantics),
        "idempotency": contract.idempotency,
        "input_schema": contract.input_schema,
        "output_schema": contract.output_schema,
        "error_codes": list(contract.error_codes),
    }


# ------------------------------------------------------------------ platform admin
class PrincipalRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    kind: str = Field(default="user")
    display_name: str = ""
    password: str | None = None
    delegator_code: str | None = None


class RoleRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = ""
    permissions: list[str] = Field(default_factory=list)
    is_admin: bool = False


class RoleGrantRequest(BaseModel):
    role_code: str


class ScopeRequest(BaseModel):
    warehouse_ids: list[int] | None = None
    owner_ids: list[int] | None = None


class StatusRequest(BaseModel):
    status: str


class ApprovalRequestIn(BaseModel):
    capability_id: str
    #: The business request being approved. The subject is resolved from this by the
    #: server; a caller-supplied `scope` is accepted for compatibility but never trusted.
    payload: dict[str, Any] | None = None
    scope: dict[str, Any] | None = None
    request_id: str | None = None


class ApprovalDecisionIn(BaseModel):
    approve: bool
    note: str | None = None
    flow_version: int | None = Field(None, strict=True, ge=1)
    send_back: bool = Field(False, strict=True)
    seat_index: int | None = Field(None, strict=True, ge=0, le=7)

    def flow_options(self):
        return dict(flow_version=self.flow_version, send_back=self.send_back, seat_index=self.seat_index)


ADMIN_PERMISSION = "admin.identity"


def _require_admin(context: AuthorizationContext) -> None:
    """Management is a *different* authority from business execution (task §5)."""
    if context.principal.principal_type.value != "user" or context.delegation or ADMIN_PERMISSION not in set(context.permissions):
        from factoryflow.security import PermissionDenied

        raise PermissionDenied("management requires the platform admin permission")


@router.get("/v1/admin/access-reviews")
def access_reviews(context: AuthorizationContext = Depends(get_context),
                   db: Session = Depends(get_session), offset: int = Query(0, ge=0),
                   limit: int = Query(30, ge=1, le=100)) -> dict:
    from factoryflow.services.flow_runtime import describe as flow_detail
    actor = iam.locked_person(db, context, (iam.REVIEW, iam.ADMIN))
    stmt = select(ApprovalRequestRow).where(ApprovalRequestRow.capability_id == iam.IDENTITY_REVIEW)
    if set(context.permissions) != {iam.REVIEW}:
        stmt = stmt.where(ApprovalRequestRow.requested_by == actor)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.models import Warehouse

    rows = db.scalars(stmt.order_by(ApprovalRequestRow.id.desc()).limit(limit).offset(offset)).all()
    def names(key, model):
        ids = {value for r in rows for subject in [*r.scope["people"], r.scope["change"]]
               for value in subject.get(key, [])}
        return {m.id: f"{m.code} · {m.name}" for m in db.scalars(select(model).where(model.id.in_(ids)))}

    warehouses, owners = names("warehouses", Warehouse), names("owners", Owner)
    now = datetime.now(timezone.utc)
    return {"total": total, "items": [
        {"id": r.approval_id, "status": ("expired" if r.status == "requested" and r.expires_at <= now
                                         else _approval_status(r, now)), "requested_by": r.requested_by,
         "decided_by": r.decided_by, "note": r.decision_note, "expires_at": r.expires_at,
         "warehouse_names": warehouses, "owner_names": owners, "flow": flow_detail(db,r),
         "change": r.scope["change"], "role": r.scope["role"], "people": r.scope["people"]}
        for r in rows]}


@router.post("/v1/admin/access-reviews/{approval_id}/decide")
def decide_access_review(approval_id: str, body: ApprovalDecisionIn,
                         context: AuthorizationContext = Depends(get_context),
                         db: Session = Depends(get_session)) -> dict:
    return iam.decide(db, context, approval_id, body.approve, body.note, **body.flow_options())


@router.post("/v1/admin/principals")
def admin_create_principal(
    body: PrincipalRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    principal = create_principal(
        db, code=body.code, kind=body.kind, display_name=body.display_name,
        password=body.password, delegator_code=body.delegator_code,
        actor=actor,
    )
    db.commit()
    return {"code": principal.code, "kind": principal.kind, "status": principal.status}


@router.post("/v1/admin/principals/{code}/status")
def admin_set_status(
    code: str,
    body: StatusRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)

    # Disabling a principal changes the set of usable administrators: it takes the same lock and
    # the same check as a role edit (P0007 review §2).
    if body.status == "active" and iam.principal(db, code).status != "active":
        iam.protect(db, actor, code, "activate")
    if body.status != "active":
        if iam.REVIEW in principal_permissions(db, iam.principal(db, code)):
            iam.last_reviewer(db, code=code)
        _guard_last_admin_principal(db, code=code, disabling=True)
    principal = set_status(db, code=code, status=body.status,
                           actor=actor)
    record_audit(db, action=f"principal.{body.status}", entity_type="app_principal",
                 entity_id=principal.code, actor_id=actor,
                 metadata={"status": body.status})
    db.commit()
    return {"code": principal.code, "status": principal.status}


@router.post("/v1/admin/roles")
def admin_create_role(
    body: RoleRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Create a role. Permissions are validated against the product's own catalog.

    Two boundaries the design requires (rules §2.1): a permission no admitted contract declares
    is refused rather than stored, and an administrator cannot grant a permission it does not
    hold itself — role editing must not become a way to widen one's own reach.
    """
    from sqlalchemy import select as _select

    from factoryflow.errors import ConflictError
    from factoryflow.identity import AppRole
    from factoryflow.identity.permissions import assert_can_grant, assert_known

    _require_admin(context)
    actor = iam.locked_person(db, context)
    from factoryflow.identity.catalog import validate_role_fields
    validate_role_fields(body.code, body.name)

    existing = db.scalar(_select(AppRole).where(AppRole.code == body.code))
    if existing is not None:
        raise ConflictError(f"role {body.code!r} already exists")
    assert_known(set(body.permissions))
    assert_can_grant(set(context.permissions), set(body.permissions))
    if iam.REVIEW in body.permissions:
        raise HTTPException(403, "使用标准授权复核岗位")
    role = create_role(db, code=body.code, name=body.name,
                       permissions=set(body.permissions), is_admin=body.is_admin)
    record_audit(db, action="role.created", entity_type="app_role", entity_id=role.code,
                 actor_id=actor,
                 actor_type="user", metadata={"permissions": sorted(set(body.permissions)), "name": role.name, "version": role.version})
    db.commit()
    return {"code": role.code, "name": role.name, "version": role.version,
            "permissions": sorted(body.permissions)}


class RoleUpdateRequest(BaseModel):
    name: str | None = None
    permissions: list[str]
    expected_version: int = Field(ge=1)


class RoleStateRequest(BaseModel):
    active: bool
    expected_version: int = Field(ge=1)


@router.put("/v1/admin/roles/{code}")
def admin_replace_role(
    code: str,
    body: RoleUpdateRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Replace a role's permissions (not merge) under a version guard.

    The last usable platform administrator cannot be stripped: revoking `admin.identity` from
    every role that still grants it would lock the deployment out of its own management.
    """
    from factoryflow.identity import replace_role_permissions, role_permissions
    from factoryflow.identity.permissions import assert_can_grant, assert_known

    _require_admin(context)
    actor = iam.locked_person(db, context)
    from factoryflow.identity.catalog import validate_role_fields
    validate_role_fields(None, body.name)
    assert_known(set(body.permissions))
    assert_can_grant(set(context.permissions), set(body.permissions))
    # Serialise with every other administration change *before* reading the roles that decide
    # whether an administrator would remain (P0007 review §4).

    _guard_last_admin(db, code=code, requested=set(body.permissions))
    iam.exclude_own_role(db, actor, code)
    iam.edit(db, actor, code, body.expected_version, proposed=set(body.permissions))
    role = replace_role_permissions(db, code=code, permissions=set(body.permissions),
                                    expected_version=body.expected_version,
                                    name=body.name,
                                    actor=actor)
    record_audit(db, action="role.permissions_replaced", entity_type="app_role",
                 entity_id=role.code, actor_id=actor,
                 actor_type="user", metadata={"permissions": sorted(role_permissions(db, role)), "name": role.name, "version": role.version})
    db.commit()
    return {"code": role.code, "name": role.name, "version": role.version,
            "permissions": sorted(role_permissions(db, role))}


@router.get("/v1/admin/roles/{code}/impact")
def admin_role_impact(
    code: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """What disabling this role would do, before anyone confirms it.

    The console shows this answer and asks for an explicit confirmation; the count is computed
    from the principals that actually hold the role and the permissions it actually grants, not
    from the role's name. Disabling a role that no usable administrator is left behind by is
    reported as `blocked`, so the operator sees the reason before the button refuses.
    """
    _require_admin(context)
    from factoryflow.errors import AppError, NotFoundError
    from factoryflow.identity import (
        AppPrincipal,
        AppPrincipalRole,
        AppRole,
        role_permissions,
    )

    role = db.scalar(select(AppRole).where(AppRole.code == code))
    if role is None:
        raise NotFoundError("unknown role")
    permissions = set(role_permissions(db, role))
    holders = db.scalars(
        select(AppPrincipal)
        .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
        .where(AppPrincipalRole.role_id == role.id)
        .order_by(AppPrincipal.code)).all()
    active_holders = [row for row in holders if row.status == "active"]
    blocked: str | None = None
    if role.active:
        try:
            _guard_last_admin(db, code=code, requested=permissions - {"admin.identity"})
        except AppError as error:
            blocked = getattr(error, "message", None) or str(error)
    from factoryflow.identity.catalog import history, assigned_scope
    return {"code": role.code, "name": role.name, "version": role.version,
            "active": role.active, "history": history(db, role),
            "assigned": assigned_scope(db, role),
            "principal_count": len(holders),
            "active_principal_count": len(active_holders),
            "principals": [{"code": row.code, "status": row.status} for row in holders],
            "permissions": sorted(permissions),
            "carries_admin": "admin.identity" in permissions,
            "blocked": blocked is not None,
            "reason": blocked}


@router.post("/v1/admin/roles/{code}/state")
def admin_set_role_state(
    code: str,
    body: RoleStateRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Disable or re-enable a role. A disabled role stops granting on the next request."""
    from factoryflow.identity import role_permissions, set_role_active
    from factoryflow.identity.permissions import known_permissions

    _require_admin(context)
    actor = iam.locked_person(db, context)

    from factoryflow.identity.permissions import assert_can_grant, known_permissions

    iam.exclude_own_role(db, actor, code)
    held = _role_permission_codes(db, code)
    if iam.REVIEW in held:
        raise HTTPException(403, "请通过持有人授权管理独立复核岗")
    if body.active:
        # Enabling a role re-activates every permission it carries: the same boundary as
        # granting them one by one must apply, otherwise disabling is a way around it.
        assert_can_grant(set(context.permissions), held & set(known_permissions()))
        iam.edit(db, actor, code, body.expected_version)
    else:
        _guard_last_admin(db, code=code, requested=held - {"admin.identity"})
    role = set_role_active(db, code=code, active=body.active,
                           expected_version=body.expected_version,
                           actor=actor)
    record_audit(db, action=f"role.{'enabled' if body.active else 'disabled'}",
                 entity_type="app_role", entity_id=role.code,
                 actor_id=actor, actor_type="user", metadata={"active": body.active, "version": role.version,
                     "name": role.name, "permissions": sorted(held)})
    db.commit()
    return {"code": role.code, "active": role.active, "version": role.version,
            "known_permissions": len(known_permissions())}


@router.get("/v1/admin/permissions")
def admin_permission_catalog(
    context: AuthorizationContext = Depends(get_context),
) -> dict:
    """The permission catalog the role editor shows: code, area and description."""
    from factoryflow.identity.catalog import directory

    _require_admin(context)
    return directory()


def _role_permission_codes(db: Session, code: str) -> set[str]:
    from factoryflow.identity import AppRole, role_permissions

    role = db.scalar(select(AppRole).where(AppRole.code == code))
    return set(role_permissions(db, role)) if role is not None else set()


def _guard_last_admin_principal(db: Session, *, code: str,
                                disabling: bool = False,
                                revoking_role: str | None = None) -> None:
    """Refuse a change that would leave no usable administrator, for principal-level edits.

    It answers the same question as the role-level guard - "after this change, is there still an
    active principal holding an active role with admin.identity?" - and reads the state with row
    locks, under the administration lock the caller already holds.
    """
    from factoryflow.identity import (
        AppPrincipal,
        AppPrincipalRole,
        AppRole,
        AppRolePermission,
        role_permissions,
    )

    principal = db.scalar(select(AppPrincipal).where(AppPrincipal.code == code)
                          .with_for_update())
    if principal is None:
        raise HTTPException(status_code=404, detail="not found")

    def _admins() -> list[str]:
        roles = db.scalars(select(AppRole).where(AppRole.active.is_(True))
                           .with_for_update()).all()
        admin_roles = [role for role in roles
                       if "admin.identity" in set(role_permissions(db, role))]
        if not admin_roles:
            return []
        holders = db.scalars(
            select(AppPrincipal.code)
            .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
            .where(AppPrincipalRole.role_id.in_([role.id for role in admin_roles]),
                   AppPrincipal.status == "active", AppPrincipal.kind == "user")).all()
        return list(dict.fromkeys(holders))

    before = _admins()
    after = set(before)
    if disabling:
        after.discard(principal.code)
    if revoking_role is not None:
        role = db.scalar(select(AppRole).where(AppRole.code == revoking_role))
        if role is not None and "admin.identity" in set(role_permissions(db, role)):
            other = db.scalar(select(AppRole.id).join(AppPrincipalRole)
                              .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
                              .where(AppPrincipalRole.principal_id == principal.id,
                                     AppRole.active.is_(True), AppRole.id != role.id,
                                     AppRolePermission.permission == "admin.identity"))
            if not other:
                after.discard(principal.code)
    if before and not after:
        from factoryflow.errors import ConflictError

        raise ConflictError("this change would leave no usable platform administrator",
                            details={"rule": "last_admin_protection"})


def _guard_last_admin(db: Session, *, code: str, requested: set[str]) -> None:
    """Refuse a change that would leave no usable platform administrator.

    "Usable" means: an *active* principal, holding an *active* role that carries
    `admin.identity`. The check is made against the state the change would leave behind, so it
    covers role edits, role disabling and (through the same helper) principal disabling.
    """
    from sqlalchemy import select as _select

    from factoryflow.errors import ConflictError
    from factoryflow.identity import (
        AppPrincipal,
        AppPrincipalRole,
        AppRole,
        AppRolePermission,
        role_permissions,
    )

    # Read the rows this decision depends on with a row lock as well: `active`-based queries
    # below are then evaluated against the state the commit will leave behind.
    role = db.scalar(_select(AppRole).where(AppRole.code == code).with_for_update())
    remaining = set(requested) if role is not None else set()
    if role is None or not role.active:
        return
    if "admin.identity" in remaining or "admin.identity" not in role_permissions(db, role):
        return  # this role keeps the capability
    # Does any *other* active role still grant it, and is that role held by an active principal?
    other_roles = db.scalars(
        _select(AppRole).where(AppRole.code != code, AppRole.active.is_(True))
        .with_for_update()).all()
    for other in other_roles:
        if "admin.identity" not in set(role_permissions(db, other)):
            continue
        holders = db.scalars(
            _select(AppPrincipal)
            .join(AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id)
            .where(AppPrincipalRole.role_id == other.id)).all()
        if any(holder.status == "active" and holder.kind == "user" for holder in holders):
            return
    raise ConflictError(
        "this change would leave no usable platform administrator",
        details={"rule": "last_admin_protection"})



@router.get("/v1/admin/roles")
def admin_list_roles(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Roles with the permissions they actually carry (management view, not discovery)."""
    _require_admin(context)
    from collections import defaultdict
    from factoryflow.identity import AppRole, AppRolePermission, AppPrincipalRole

    rows = db.scalars(select(AppRole).order_by(AppRole.code)).all()
    grants = defaultdict(list)
    for role_id, permission in db.execute(
        select(AppRolePermission.role_id, AppRolePermission.permission)
        .order_by(AppRolePermission.permission)
    ):
        grants[role_id].append(permission)
    counts = dict(db.execute(select(AppPrincipalRole.role_id, func.count())
                            .group_by(AppPrincipalRole.role_id)).all())
    out = [
        dict(code=r.code, name=r.name, is_admin=r.is_admin, version=r.version, active=r.active,
             permissions=grants[r.id], principal_count=counts.get(r.id, 0))
        for r in rows
    ]
    return {"count": len(out), "roles": out}


@router.post("/v1/admin/principals/{code}/roles")
def admin_grant_role(
    code: str,
    body: RoleGrantRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    from factoryflow.identity import role_permissions
    from factoryflow.identity.permissions import assert_can_grant

    from factoryflow.identity import AppRole

    role = db.scalar(select(AppRole).where(AppRole.code == body.role_code))
    if role is None:
        raise HTTPException(status_code=404, detail="not found")
    if not role.active:
        # Granting a disabled role would be a silent no-op; make the caller enable it first.
        raise ConflictError(f"role {role.code!r} is disabled")
    # A role grant must not become a way to hand out a reach the granter does not hold.
    assert_can_grant(set(context.permissions), set(role_permissions(db, role)))
    iam.grant(db, actor, code, role)
    grant_role(db, code=code, role_code=body.role_code,
               actor=actor)
    record_audit(db, action="principal.role_granted", entity_type="app_principal",
                 entity_id=code, actor_id=actor,
                 metadata={"role": body.role_code})
    db.commit()
    return {"code": code, "role": body.role_code, "granted": True}


@router.delete("/v1/admin/principals/{code}/roles/{role_code}")
def admin_revoke_role(
    code: str,
    role_code: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)

    # Revoking the last way to administer the platform is refused, exactly like stripping the
    # permission from a role.
    _guard_last_admin_principal(db, code=code, revoking_role=role_code)
    if iam.REVIEW in _role_permission_codes(db, role_code):
        iam.last_reviewer(db, code=code, role=role_code)
    revoke_role(db, code=code, role_code=role_code,
                actor=actor)
    record_audit(db, action="principal.role_revoked", entity_type="app_principal",
                 entity_id=code, actor_id=actor,
                 metadata={"role": role_code})
    db.commit()
    return {"code": code, "role": role_code, "granted": False}


@router.post("/v1/admin/principals/{code}/scopes")
def admin_set_scopes(
    code: str,
    body: ScopeRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    iam.scopes(db, actor, code, body)
    set_scopes(db, code=code,
               warehouse_ids=None if body.warehouse_ids is None else set(body.warehouse_ids),
               owner_ids=None if body.owner_ids is None else set(body.owner_ids),
               actor=actor)
    db.commit()
    return {"code": code, "warehouse_ids": body.warehouse_ids, "owner_ids": body.owner_ids}


@router.get("/v1/admin/principals/{code}")
def admin_describe_principal(
    code: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    from sqlalchemy import select

    from factoryflow.identity import AppPrincipal

    principal = db.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    if principal is None:
        raise HTTPException(status_code=404, detail="not found")
    from factoryflow.identity import AppPrincipalRole, AppRole

    from factoryflow.identity.catalog import inspection
    warehouses, owners = principal_scopes(db, principal)
    roles = db.scalars(select(AppRole.code).join(
        AppPrincipalRole, AppPrincipalRole.role_id == AppRole.id).where(
        AppPrincipalRole.principal_id == principal.id).order_by(AppRole.code)).all()
    return {
        "code": principal.code,
        "kind": principal.kind,
        "status": principal.status,
        "display_name": principal.display_name,
        "roles": list(roles),
        "effective": inspection(db, principal),
        "permissions": sorted(principal_permissions(db, principal)),
        "warehouse_ids": sorted(warehouses),
        "owner_ids": sorted(owners),
        "locked_until": None if principal.locked_until is None
        else principal.locked_until.isoformat(),
        "delegator_code": principal.delegator_code,
    }


# ----------------------------------------------------------------- approval REST
ADMIN_PERMISSION_APPROVAL = "approval.decide"


def _require_approval_authority(context: AuthorizationContext) -> None:
    if is_agent(context) or ADMIN_PERMISSION_APPROVAL not in set(context.permissions):
        from factoryflow.security import PermissionDenied

        raise PermissionDenied("approving requires the approval.decide permission")



@router.get("/v1/approvals")
def list_approvals(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
    status: str | None = Query(default=None, max_length=16),
    capability_id: str | None = Query(default=None, max_length=32),
    view: str = Query(default="all", pattern="^(all|mine|pending)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=10_000),
) -> dict:
    """Approvals the caller may actually see, paginated **after** the authorisation filter.

    The previous version fetched the newest N rows and then dropped what the caller may not see,
    which both under-reported the total and could hide older approvals entirely. The visibility
    rule (`_may_view_approval`: participant or independent reviewer, within scope) is
    now a SQL predicate, so `total` is the real number of visible records and a line-skip in SQL
    can never step over an authorised row.
    """
    principal = context.principal.principal_id
    from factoryflow.approvals.authorization import visible_to

    scope = DataScope.from_context(context)
    stmt = select(ApprovalRequestRow).where(
        ApprovalRequestRow.capability_id != iam.IDENTITY_REVIEW,
        visible_to(ApprovalRequestRow, principal, context.permissions),
    )
    if not scope.is_global:
        # Same scope semantics as the detail endpoint, applied in SQL.
        for field, allowed in ((ApprovalRequestRow.warehouse_ids, scope.warehouse_ids),
                               (ApprovalRequestRow.owner_ids, scope.owner_ids)):
            # 多资源授权的单值列为空。列表与详情都必须覆盖全部真实对象。
            proven = field.cast(JSONB)
            stmt = stmt.where(func.jsonb_typeof(proven) == "array", proven != [],
                              proven.contained_by(sorted(allowed)))
    from factoryflow.approvals.authorization import task_visibility

    stmt = stmt.where(task_visibility(ApprovalRequestRow, scope))
    if view == "mine":
        stmt = stmt.where(ApprovalRequestRow.requested_by == principal)
    elif view == "pending":
        stmt = stmt.where(ApprovalRequestRow.status.in_(("requested", "approved")))
    if capability_id:
        stmt = stmt.where(ApprovalRequestRow.capability_id == capability_id)

    # Status is a *presented* fact: an elapsed approval is not "approved" for the caller. The
    # filter is applied after resolving it so the list and the detail agree.
    now = datetime.now(timezone.utc)
    pending_only = status is None and view == "pending"
    rows = db.scalars(stmt.order_by(ApprovalRequestRow.id.desc())).all()
    visible = []
    for row in rows:
        state = _approval_status(row, now)
        if status is not None and state != status:
            continue
        if pending_only and state in ("expired", "consumed", "revoked", "rejected"):
            continue
        visible.append(row)

    total = len(visible)
    from factoryflow.services.flow_runtime import summaries
    selected = visible[offset:offset + limit]
    page = [_present_approval(db, row, now) for row in selected]
    summaries(db, list(zip(selected, page)))
    return {"count": len(page), "total": total, "limit": limit, "offset": offset,
            "approvals": page}


@router.post("/v1/approvals")
def create_approval(
    body: ApprovalRequestIn,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Ask for approval of a business request, with the subject resolved server-side."""
    row = prepare_approval(body, context, db)
    db.commit()
    return {"approval_id": row.approval_id, "status": row.status,
            "scope_digest": row.scope_digest, "warehouse_id": row.warehouse_id,
            "owner_id": row.owner_id, "approved_for": row.approved_for}


def prepare_approval(body, context, db):
    """Bind a request inside the caller transaction, including an assistant checkpoint."""
    contract = _contract(body.capability_id, context)   # registered, admitted, permitted
    if not contract.approval_scope_fields:
        raise HTTPException(status_code=422,
                            detail="this capability does not take approvals")
    if body.payload is None:
        raise HTTPException(status_code=422,
                            detail="the business payload is required to bind the subject")
    if is_agent(context) and body.payload.get("post") is True:
        raise HTTPException(403, "代理不能申请直接过账。")
    if body.scope is not None and body.scope != {}:
        # Not an authorisation input: the server resolves the subject from facts.
        raise HTTPException(
            status_code=422,
            detail="scope is resolved by the server; send the business payload instead",
        )
    if body.capability_id in {"CAP-KIT-002", "CAP-OPEN-002"}:
        if "observed" in body.payload:
            raise HTTPException(422, "审批申请不接受执行凭据")
        iam.locked_person(db, context, contract.permissions)
    _validate_payload_against_contract(contract, body.payload)
    if body.capability_id == "CAP-RES-015":
        from factoryflow.services.strategy_review import lock_change
        lock_change(db, context, body.payload)
    from factoryflow.services.flow_graph import BY_CAP
    if body.capability_id in BY_CAP:
        from factoryflow.services.locks import acquire_admin_lock
        acquire_admin_lock(db)
        db.expire_all()
    if body.capability_id == "CAP-OPEN-002":
        from factoryflow.services.opening import rights
        if not rights(body.payload).issubset(context.permissions):
            raise HTTPException(403, "请核对预占及冻结所需岗位权限。")
    row = request_approval(
        db,
        capability_id=body.capability_id,
        payload=body.payload,
        requested_by=context.principal.principal_id,
        request_id=body.request_id,
        approved_for=context.principal.principal_id,
        data_scope=DataScope.from_context(context),
        requester_delegator=getattr(context.delegation, "delegator_id", None),
        requester_delegation_id=getattr(context.delegation, "delegation_id", None),
    )
    if body.capability_id in BY_CAP:
        from factoryflow.services.locked_access import require_grants
        required = set(contract.permissions)
        if body.capability_id == "CAP-OPEN-002":
            required.update(rights(body.payload))
        require_grants(db, context, required, set(row.warehouse_ids or []),
                       set(row.owner_ids or []))
    return row


def approval_request_row(db: Session, approval_id: str) -> ApprovalRequestRow:
    row = db.scalar(select(ApprovalRequestRow).where(
        ApprovalRequestRow.approval_id == approval_id, ApprovalRequestRow.capability_id != iam.IDENTITY_REVIEW))
    if row is None:
        raise HTTPException(status_code=404, detail="not found")
    return row


def _validate_payload_against_contract(contract, payload: dict[str, Any]) -> None:
    """The payload must satisfy the capability schema before it can be approved."""
    import jsonschema

    try:
        jsonschema.validate(payload, contract.input_schema)
    except jsonschema.ValidationError as exc:  # noqa: PERF203 - message is public-safe
        raise HTTPException(status_code=422,
                            detail=f"payload does not satisfy the contract: {exc.message}"
                            ) from None


def _assert_separation_of_duties(row, context: AuthorizationContext) -> None:
    """Compare the *responsible humans*, not the usernames.

    A request filed by `alice` is also filed by `alice` when an agent acts for her, and
    approving as `alice-bot-2` does not make it a different person (P0005.1 third review
    §1 B).
    """
    from factoryflow.security import PermissionDenied

    approver_principal = context.principal.principal_id
    approver_human = getattr(context.delegation, "delegator_id", None) or approver_principal
    requester_principal = row.requested_by
    requester_human = row.requester_delegator or requester_principal

    if approver_human == requester_human or approver_principal == requester_principal:
        raise PermissionDenied("the requester cannot approve its own request")
    if row.requester_delegation_id is not None and \
            getattr(context.delegation, "delegation_id", None) == row.requester_delegation_id:
        raise PermissionDenied("the same delegation cannot approve its own request")


def _may_view_approval(db, row, context: AuthorizationContext) -> bool:
    """Platform identity management confers no approval participation."""
    from factoryflow.approvals.authorization import visible_to

    allowed = db.scalar(select(ApprovalRequestRow.id).where(
        ApprovalRequestRow.id == row.id,
        visible_to(ApprovalRequestRow, context.principal.principal_id, context.permissions),
    ))
    return allowed is not None and _scope_covers_row(db, row, context)


def _scope_covers_row(db, row, context: AuthorizationContext) -> bool:
    """The caller's current scope must still cover the approval's proven sets."""
    if context.global_scope:
        return True
    from factoryflow.approvals.authorization import TASK_APPROVALS, task_visibility

    if row.capability_id in TASK_APPROVALS and not db.scalar(
        select(ApprovalRequestRow.id).where(ApprovalRequestRow.id == row.id,
            task_visibility(ApprovalRequestRow, DataScope.from_context(context)))
    ):
        return False
    required_warehouses = {int(x) for x in (row.warehouse_ids or [])}
    required_owners = {int(x) for x in (row.owner_ids or [])}
    if not required_warehouses or not required_owners:
        return False
    return (required_warehouses <= set(context.warehouse_ids)
            and required_owners <= set(context.owner_ids))


@router.post("/v1/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    body: ApprovalDecisionIn,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_approval_authority(context)
    row = approval_describe(db, approval_id)          # 404 for an unknown id
    _ = row
    row = approval_request_row(db, approval_id)
    from factoryflow.services.flow_graph import BY_CAP
    if row.capability_id in BY_CAP:
        from factoryflow.services.locks import acquire_admin_lock
        from factoryflow.services.locked_access import require_grants
        acquire_admin_lock(db)
        db.expire_all()
        if context.delegation or context.principal.principal_type.value != "user":
            from factoryflow.security import PermissionDenied
            raise PermissionDenied("须由独立人员本人处理。")
        if not _scope_covers_row(db, row, context):
            raise HTTPException(status_code=404, detail="not found")
        require_grants(db, context, {ADMIN_PERMISSION_APPROVAL},
                       set(row.warehouse_ids or []), set(row.owner_ids or []))
    _assert_separation_of_duties(row, context)
    if not _scope_covers_row(db, row, context):
        # Deciding *anything* (approve or reject) is an action on the object.
        raise HTTPException(status_code=404, detail="not found")
    # A `*.global` approver holds no explicit warehouse/owner list; passing the empty set
    # would read as "covers nothing". `None` means "not constrained here", and a
    # non-global approver still fails the subset check below.
    global_scope = bool(getattr(context, "global_scope", False))
    decided = approval_decide(
        db, approval_id=approval_id, approver=context.principal.principal_id,
        approve=body.approve, note=body.note,
        approver_warehouse_ids=None if global_scope else context.warehouse_ids,
        approver_owner_ids=None if global_scope else context.owner_ids,
        approved_for=row.approved_for,
        data_scope=DataScope.from_context(context) if body.approve else None,
        **body.flow_options(),
    )
    db.commit()
    return {"approval_id": decided.approval_id, "status": decided.status,
            "approved_for": decided.approved_for}


@router.post("/v1/approvals/{approval_id}/revoke")
def revoke_approval(
    approval_id: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    row = approval_request_row(db, approval_id)
    if not _may_view_approval(db, row, context):
        raise HTTPException(status_code=404, detail="not found")
    if context.principal.principal_id not in (row.requested_by, row.decided_by):
        from factoryflow.security import PermissionDenied

        raise PermissionDenied("only the requester or the approver may revoke")
    revoked = approval_revoke(db, approval_id=approval_id,
                              actor=context.principal.principal_id)
    db.commit()
    return {"approval_id": revoked.approval_id, "status": revoked.status}


def _approval_status(row, now):
    if row.status == "approved" and row.expires_at is not None and row.expires_at <= now:
        return "expired"
    return row.status


def _present_approval(db, row: ApprovalRequestRow, now: datetime) -> dict:
    """The approval as the caller may rely on it: expiry is a state, not a decoration.

    An approval whose window has passed is presented as `expired` and not executable, so a list,
    a detail view and an execution attempt all tell the same story.
    """
    presented = {
        "approval_id": row.approval_id,
        "capability_id": row.capability_id,
        "status": row.status,
        "requested_by": row.requested_by,
        "decided_by": row.decided_by,
        "requested_at": None if row.requested_at is None else row.requested_at.isoformat(),
        "decided_at": None if row.decided_at is None else row.decided_at.isoformat(),
        "expires_at": None if row.expires_at is None else row.expires_at.isoformat(),
        "consumed_at": None if row.consumed_at is None else row.consumed_at.isoformat(),
        "consumed_by": row.consumed_by,
        "warehouse_id": row.warehouse_id,
        "owner_id": row.owner_id,
        "approved_for": row.approved_for,
        "decision_note": row.decision_note,
        "scope_digest": row.scope_digest,
        "subject": row.subject_facts or {},
    }
    from factoryflow.approvals.authorization import TASK_APPROVALS, task_proof_matches

    presented["status"] = _approval_status(row, now)
    presented["executable"] = presented["status"] == "approved"
    if row.capability_id == "CAP-RES-015":
        presented["strategy_impact"] = row.scope["impact"]
    if row.capability_id in TASK_APPROVALS:
        from factoryflow.domain.models import Warehouse

        review = {"quantities": [], "restore_location": None}
        proof = task_proof_matches(db, row, review=review)
        codes = db.scalars(select(Warehouse.code).where(Warehouse.id.in_(row.warehouse_ids or []))
                           .order_by(Warehouse.code)).all()
        presented["task_review"] = {
            "task_no": row.scope.get("task_no"), "action": row.scope.get("action"),
            "warehouses": list(codes), "covered": proof,
            **review, "restore_qty": row.scope.get("restore_qty"),
        }
        presented["executable"] = presented["executable"] and proof
    return presented


@router.get("/v1/approvals/{approval_id}")
def get_approval(
    approval_id: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    row = approval_request_row(db, approval_id)
    if not _may_view_approval(db, row, context):
        raise HTTPException(status_code=404, detail="not found")
    # `_present_approval` already resolves expiry into a state, so the list, this detail and
    # the execution attempt cannot disagree about whether a grant is still usable.
    described = _present_approval(db, row, datetime.now(timezone.utc))
    # 审批依据: the facts the grant binds, so an approver decides on evidence rather than on
    # a label. They are shown only to a caller that may view this approval at all.
    from factoryflow.services.flow_runtime import describe as flow_detail
    described["subject"] = row.subject_facts or {}
    flow = flow_detail(db,row)
    if flow:
        described["flow"] = flow
    described["warehouse_id"] = row.warehouse_id
    described["owner_id"] = row.owner_id
    described["approved_for"] = row.approved_for
    described["decision_note"] = row.decision_note
    described["requested_at"] = None if row.requested_at is None else row.requested_at.isoformat()
    described["decided_at"] = None if row.decided_at is None else row.decided_at.isoformat()
    return described


# ------------------------------------------------------- confirmed result lookup
def _payload_ref(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _resolve_command_scope(db: Session, payload: dict[str, Any]) -> tuple[int | None, int | None]:
    """The warehouse/owner a command really touched, resolved from the business keys.

    Without this the replay authorisation would have nothing to compare against: a caller
    that later loses a warehouse would still be able to read its old result.
    """
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.domain.task import WarehouseTask

    warehouse_id = _payload_ref(payload, "warehouse_id")
    owner_id = _payload_ref(payload, "owner_id")

    wave_id = _payload_ref(payload, "wave_id")
    if wave_id is not None and db is not None:
        from factoryflow.domain.masterdata import Wave
        wave = db.get(Wave, wave_id)
        if wave:
            warehouse_id, owner_id = wave.warehouse_id, wave.owner_id
    location_id = _payload_ref(payload, "location_id")
    if location_id is not None and db is not None:
        location = db.get(Location, location_id)
        if location is not None:
            warehouse_id = warehouse_id or location.warehouse_id
    identity_id = _payload_ref(payload, "identity_id")
    if identity_id is not None and db is not None:
        identity = db.get(InventoryIdentity, identity_id)
        if identity is not None:
            owner_id = owner_id or identity.owner_id
    task_id = _payload_ref(payload, "task_id")
    if task_id is not None and db is not None:
        task = db.get(WarehouseTask, task_id)
        if task is not None:
            warehouse_id = warehouse_id or task.warehouse_id
    return warehouse_id, owner_id


def _authorize_stored_command(
    db: Session, record: ApiCommand, context: AuthorizationContext, capability_id: str, contract
) -> None:
    """Re-authorise a stored command *without* re-running the business write.

    Conservative: the caller must still hold the capability permission, still be inside
    the warehouse/owner the command operated on, and (for a replay) still be the
    principal that ran it. Anything unprovable is refused.
    """
    from factoryflow.security import PermissionDenied, ScopeViolation

    if record.principal_id != context.principal.principal_id:
        # A command reference is not a shared handle: it belongs to the principal
        # that ran it (P0005.1 rework §2).
        raise HTTPException(status_code=404, detail="not found")
    delegated_by = getattr(context.delegation, "delegator_id", None)
    delegation_id = getattr(context.delegation, "delegation_id", None) \
        if context.delegation is not None else None
    if (record.delegated_by or None) != (delegated_by or None):
        raise PermissionDenied("the delegation this command ran under is no longer valid")
    if (record.delegation_id or None) != (delegation_id or None):
        # A re-issued delegation is a different authority, even for the same human.
        raise PermissionDenied("this command ran under a different delegation")
    receipt_access.authorize(db, record, context, contract)
    if not set(record.required_permissions or []) <= set(context.permissions):
        raise PermissionDenied("capability permission was revoked")
    if capability_id in {"CAP-KB-002", "CAP-KB-003", "CAP-AIM-001", "CAP-AIM-002", "CAP-AIM-003"}:
        from factoryflow.copilot.publication import admin
        admin(context)
    if capability_id in {"CAP-IE-001", "CAP-IE-007"}:
        from factoryflow.services.replenishment_guard import rights
        action = (record.result or {}).get("action")
        if not action:
            raise ScopeViolation("补货回执缺少动作。")
        context.require_permissions(rights(action, legacy=capability_id=="CAP-IE-001"))
        if action != "list_rules":
            if record.warehouse_id is None or record.owner_id is None:
                raise ScopeViolation("原补货回执缺少范围证明，请核实原任务。")
            scope = DataScope.from_context(context)
            scope.assert_warehouse(record.warehouse_id)
            scope.assert_owner(record.owner_id)
    if capability_id == "CAP-OUT-014":
        from factoryflow.services.wave_access import required
        action = (record.result or {}).get("action")
        if not action or record.warehouse_id is None or record.owner_id is None:
            raise ScopeViolation("原波次回执缺少范围证明，请按波次号核实。")
        context.require_permissions(required(action))
        scope = DataScope.from_context(context)
        scope.assert_warehouse(record.warehouse_id)
        scope.assert_owner(record.owner_id)
    if capability_id == "CAP-IGW-001":
        from factoryflow.services.integration_gateway import authorize_replay
        authorize_replay(db, context, record)
    if record.global_scope is True:
        if not context.global_scope:
            raise ScopeViolation("command was executed with a global scope")
        return
    if record.warehouse_ids is None or record.owner_ids is None:
        # No trustworthy snapshot: refuse rather than guess (explicit security trade-off).
        raise ScopeViolation("the command has no verifiable authorisation snapshot")
    if not set(int(x) for x in record.warehouse_ids) <= set(context.warehouse_ids):
        raise ScopeViolation("the current warehouse scope no longer covers this command")
    if not set(int(x) for x in record.owner_ids) <= set(context.owner_ids):
        raise ScopeViolation("the current owner scope no longer covers this command")


@router.get("/v1/commands/{command_ref}")
def get_command(
    command_ref: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    record = lookup_command(db, command_ref)
    if record is None or record.principal_id != context.principal.principal_id:
        raise HTTPException(status_code=404, detail="not found")
    contract = _contract(record.capability_id, context)
    _authorize_stored_command(db, record, context, record.capability_id, contract)
    return {
        "command_ref": record.command_ref,
        "capability_id": record.capability_id,
        "status": record.status,
        "result": record.result,
        "created_at": record.created_at.isoformat(),
    }


# --------------------------------------------------- principals: full lifecycle
class PasswordRequest(BaseModel):
    password: str = Field(min_length=8, max_length=256)


class DelegationRequest(BaseModel):
    agent_code: str
    delegator_code: str
    purpose: str = ""
    valid_until: datetime | None = None


@router.get("/v1/admin/principals")
def admin_list_principals(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    from collections import defaultdict
    from factoryflow.identity import (
        AppPrincipal, AppPrincipalRole, AppRole, AppWarehouseScope, AppOwnerScope,
    )

    def grouped(statement):
        result = defaultdict(list)
        for person, value in db.execute(statement):
            result[person].append(value)
        return result

    rows = db.scalars(select(AppPrincipal).order_by(AppPrincipal.id)).all()
    warehouses = grouped(select(AppWarehouseScope.principal_id, AppWarehouseScope.warehouse_id)
                         .order_by(AppWarehouseScope.warehouse_id))
    owners = grouped(select(AppOwnerScope.principal_id, AppOwnerScope.owner_id)
                     .order_by(AppOwnerScope.owner_id))
    roles = grouped(select(AppPrincipalRole.principal_id, AppRole.code)
                    .join(AppRole, AppPrincipalRole.role_id == AppRole.id).order_by(AppRole.code))
    return {
        "count": len(rows),
        "principals": [
            dict(code=r.code, kind=r.kind, status=r.status, display_name=r.display_name,
                 warehouse_ids=warehouses[r.id], owner_ids=owners[r.id], roles=roles[r.id])
            for r in rows
        ],
    }


@router.post("/v1/admin/principals/{code}/password")
def admin_reset_password(
    code: str,
    body: PasswordRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    iam.protect(db, actor, code, "reset")
    principal = set_password(db, code=code, password=body.password,
                             actor=actor)
    audit_business(db, action="identity.password_reset_by_admin", entity="app_principal",
                   entity_id=principal.code, actor=actor)
    db.commit()
    return {"code": code, "password_reset": True, "sessions_revoked": True}


@router.post("/v1/admin/service-principals")
def admin_create_service_principal(
    body: PrincipalRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Creates a service/device principal and returns its secret exactly once."""
    _require_admin(context)
    actor = iam.locked_person(db, context)
    kind = body.kind if body.kind in ("service", "device") else "service"
    secret = secrets.token_urlsafe(32)
    principal = create_principal(db, code=body.code, kind=kind,
                                 display_name=body.display_name, password=secret,
                                 actor=actor)
    db.commit()
    return {"code": principal.code, "kind": principal.kind, "secret": secret,
            "note": "the secret is shown once and never again"}


@router.post("/v1/admin/principals/{code}/rotate")
def admin_rotate_credential(
    code: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    iam.protect(db, actor, code, "rotate")
    secret = rotate_service_credential(db, code=code)
    audit_business(db, action="identity.credential_rotated", entity="app_principal",
                   entity_id=code, actor=actor)
    db.commit()
    return {"code": code, "secret": secret, "note": "the previous secret is invalid now"}


@router.get("/v1/admin/sessions")
def admin_list_sessions(
    code: str | None = None,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    rows = list_sessions(db, code=code)
    return {"count": len(rows), "sessions": rows}


@router.delete("/v1/admin/sessions/{session_id}")
def admin_revoke_session(
    session_id: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    revoked = revoke_session(db, session_id=session_id,
                             actor=actor)
    db.commit()
    return {"session_id": session_id, "revoked": revoked}


@router.post("/v1/admin/delegations")
def admin_create_delegation(
    body: DelegationRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    agent = iam.principal(db, body.agent_code)
    delegator = iam.principal(db, body.delegator_code)
    if iam.sensitive(principal_permissions(db, agent) & principal_permissions(db, delegator)):
        iam.require(db, actor, "delegate", body.agent_code, delegator=body.delegator_code,
                    purpose=body.purpose, until=body.valid_until.isoformat() if body.valid_until else None)
    row = create_delegation(db, agent_code=body.agent_code,
                            delegator_code=body.delegator_code,
                            purpose=body.purpose, valid_until=body.valid_until,
                            actor=actor)
    db.commit()
    return {"agent_code": row.agent_code, "delegator_code": row.delegator_code,
            "status": row.status}


@router.get("/v1/admin/delegations")
def admin_list_delegations(
    agent_code: str | None = None,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    rows = list_delegations(db, agent_code=agent_code)
    return {"count": len(rows), "delegations": rows}


@router.delete("/v1/admin/delegations")
def admin_revoke_delegation(
    agent_code: str,
    delegator_code: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    actor = iam.locked_person(db, context)
    revoked = revoke_delegation(db, agent_code=agent_code, actor=actor,
                                delegator_code=delegator_code)
    db.commit()
    return {"agent_code": agent_code, "delegator_code": delegator_code,
            "revoked": revoked}


def _fault_after_commit() -> None:
    """Deterministic fault injection for recovery tests (P0005.1 §5.3).

    `FFWMS_FAULT_AFTER_COMMIT=sleep:<seconds>` commits the business fact and *then* stalls
    before the response, so a test can lose the response without guessing at timing. No
    effect unless the variable is set, and it never rolls anything back.
    """
    import os
    import time

    spec = os.environ.get("FFWMS_FAULT_AFTER_COMMIT", "")
    if not spec.startswith("sleep:"):
        return
    try:
        time.sleep(float(spec.split(":", 1)[1]))
    except (ValueError, OSError):
        return
