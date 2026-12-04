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
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context
from factoryflow.audit.security import audit_business, audit_refusal
from factoryflow.approvals import (
    ApiCommand,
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
from factoryflow.security import (
    ADMITTED_CAPABILITIES,
    AuthorizationContext,
    CapabilityNotAdmitted,
    require_admission,
)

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

    reserved = RESERVED & set(body.payload)
    if reserved:
        raise HTTPException(
            status_code=422,
            detail=f"reserved fields cannot be supplied: {sorted(reserved)}",
        )

    replay: ApiCommand | None = None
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

    client = CapabilityClient(
        db,
        context=context,
        registry=_registry(),
        approval_verifier=DatabaseApprovalVerifier(db),
    )
    token = (
        ApprovalToken(token=body.approval_token, signature="")
        if body.approval_token
        else None
    )
    try:
        result = client.invoke(capability_id, dict(body.payload), approval=token)
        # Consume inside the business transaction: approval consumption, business facts
        # and audit commit together or not at all (decision 3 closes the old window).
        client.finalise_approval()
        record = None
        if body.command_ref:
            record, _ = record_command(
                db,
                command_ref=body.command_ref,
                capability_id=capability_id,
                principal_id=context.principal.principal_id,
                payload=body.payload,
            )
            record.result = result
        audit_business(db, action="capability.invoked", entity="capability",
                       entity_id=capability_id, actor=context.principal.principal_id,
                       metadata={"command_ref": body.command_ref or "",
                                 "approval_used": bool(token)})
        db.commit()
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
    return contract


def _describe(contract) -> dict:
    return {
        "capability_id": contract.capability_id,
        "name": contract.name,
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
    scope: dict[str, Any]
    warehouse_id: int | None = None
    owner_id: int | None = None
    request_id: str | None = None


class ApprovalDecisionIn(BaseModel):
    approve: bool
    note: str | None = None


ADMIN_PERMISSION = "admin.identity"


def _require_admin(context: AuthorizationContext) -> None:
    """Management is a *different* authority from business execution (task §5)."""
    if ADMIN_PERMISSION not in set(context.permissions):
        from factoryflow.security import PermissionDenied

        raise PermissionDenied("management requires the platform admin permission")


@router.post("/v1/admin/principals")
def admin_create_principal(
    body: PrincipalRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    principal = create_principal(
        db, code=body.code, kind=body.kind, display_name=body.display_name,
        password=body.password, delegator_code=body.delegator_code,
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
    principal = set_status(db, code=code, status=body.status)
    db.commit()
    return {"code": principal.code, "status": principal.status}


@router.post("/v1/admin/roles")
def admin_create_role(
    body: RoleRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    role = create_role(db, code=body.code, name=body.name,
                       permissions=set(body.permissions), is_admin=body.is_admin)
    db.commit()
    return {"code": role.code, "permissions": body.permissions}


@router.post("/v1/admin/principals/{code}/roles")
def admin_grant_role(
    code: str,
    body: RoleGrantRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    grant_role(db, code=code, role_code=body.role_code)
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
    revoke_role(db, code=code, role_code=role_code)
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
    set_scopes(db, code=code,
               warehouse_ids=None if body.warehouse_ids is None else set(body.warehouse_ids),
               owner_ids=None if body.owner_ids is None else set(body.owner_ids))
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
    warehouses, owners = principal_scopes(db, principal)
    return {
        "code": principal.code,
        "kind": principal.kind,
        "status": principal.status,
        "permissions": sorted(principal_permissions(db, principal)),
        "warehouse_ids": sorted(warehouses),
        "owner_ids": sorted(owners),
    }


# ----------------------------------------------------------------- approval REST
@router.post("/v1/approvals")
def create_approval(
    body: ApprovalRequestIn,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    row = request_approval(
        db,
        capability_id=body.capability_id,
        scope=body.scope,
        requested_by=context.principal.principal_id,
        warehouse_id=body.warehouse_id,
        owner_id=body.owner_id,
        request_id=body.request_id,
    )
    db.commit()
    return {"approval_id": row.approval_id, "status": row.status,
            "scope_digest": row.scope_digest}


@router.post("/v1/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    body: ApprovalDecisionIn,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    row = approval_decide(
        db, approval_id=approval_id, approver=context.principal.principal_id,
        approve=body.approve, note=body.note,
        approver_warehouse_ids=context.warehouse_ids,
        approver_owner_ids=context.owner_ids,
    )
    db.commit()
    return {"approval_id": row.approval_id, "status": row.status}


@router.post("/v1/approvals/{approval_id}/revoke")
def revoke_approval(
    approval_id: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    row = approval_revoke(db, approval_id=approval_id,
                          actor=context.principal.principal_id)
    db.commit()
    return {"approval_id": row.approval_id, "status": row.status}


@router.get("/v1/approvals/{approval_id}")
def get_approval(
    approval_id: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    return approval_describe(db, approval_id)


# ------------------------------------------------------- confirmed result lookup
@router.get("/v1/commands/{command_ref}")
def get_command(
    command_ref: str,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    record = lookup_command(db, command_ref)
    if record is None or record.principal_id != context.principal.principal_id:
        raise HTTPException(status_code=404, detail="not found")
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
    from sqlalchemy import select

    from factoryflow.identity import AppPrincipal

    rows = db.scalars(select(AppPrincipal).order_by(AppPrincipal.id)).all()
    return {
        "count": len(rows),
        "principals": [
            {"code": row.code, "kind": row.kind, "status": row.status,
             "display_name": row.display_name}
            for row in rows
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
    set_password(db, code=code, password=body.password)
    db.commit()
    return {"code": code, "password_reset": True}


@router.post("/v1/admin/service-principals")
def admin_create_service_principal(
    body: PrincipalRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    """Creates a service/device principal and returns its secret exactly once."""
    _require_admin(context)
    kind = body.kind if body.kind in ("service", "device") else "service"
    secret = secrets.token_urlsafe(32)
    principal = create_principal(db, code=body.code, kind=kind,
                                 display_name=body.display_name, password=secret)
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
    secret = rotate_service_credential(db, code=code)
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
    revoked = revoke_session(db, session_id=session_id,
                             actor=context.principal.principal_id)
    db.commit()
    return {"session_id": session_id, "revoked": revoked}


@router.post("/v1/admin/delegations")
def admin_create_delegation(
    body: DelegationRequest,
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    _require_admin(context)
    row = create_delegation(db, agent_code=body.agent_code,
                            delegator_code=body.delegator_code,
                            purpose=body.purpose, valid_until=body.valid_until)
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
    revoked = revoke_delegation(db, agent_code=agent_code,
                                delegator_code=delegator_code)
    db.commit()
    return {"agent_code": agent_code, "delegator_code": delegator_code,
            "revoked": revoked}
