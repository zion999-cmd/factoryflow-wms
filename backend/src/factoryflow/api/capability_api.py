"""The unified standard API (P0005.1 §7, decision D0010 "capability as API").

One entry point for every capability: `POST /v1/capabilities/{capability_id}`.
Web, PDA, the AI copilot and external systems all call this; there is no per-channel
business path. Identity, permissions, data scope and approvals are injected by the
server from verified facts - never from the request body.

Every domain/security exception is mapped to a status code with a *fixed* public
message here, so no internal detail (SQL, ids, scope contents) leaks.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from factoryflow.api.deps import get_context
from factoryflow.approvals import (
    ApiCommand,
    DatabaseApprovalVerifier,
    lookup_command,
    payload_digest,
    record_command,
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
        raise
    # The session row must survive the request.
    db.commit()
    return result


@router.post("/v1/auth/logout")
def logout(
    context: AuthorizationContext = Depends(get_context),
    db: Session = Depends(get_session),
) -> dict:
    revoked = identity_logout(db, session_id=context.session_id)
    db.commit()
    return {"revoked": revoked}


@router.get("/v1/capabilities")
def discover(context: AuthorizationContext = Depends(get_context)) -> dict:
    """Capabilities this principal can actually reach (permission + admission)."""
    items = []
    for contract in _registry().all():
        if contract.capability_id not in ADMITTED_CAPABILITIES:
            continue
        if not set(contract.permissions) <= set(context.permissions):
            continue
        items.append(_describe(contract))
    return {"count": len(items), "capabilities": items}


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
                raise HTTPException(
                    status_code=409,
                    detail="command_ref already used for a different request",
                )
            replay = existing
    if replay is not None:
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
        db.commit()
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
