"""Persistent approval platform (P0005.1 §6).

Replaces the process-local `InMemoryApprovalRegistry` on the production path. The
database is the authority: a request is a row, a decision is a row change, and the
execution grant is consumed by a conditional UPDATE inside the *business* transaction,
so "consumed" and "posted" commit or roll back together (decision 3).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, func, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from factoryflow.capabilities.approval import ApprovalError, ApprovalGrant, ApprovalToken
from factoryflow.db import Base
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.audit.security import audit_business
from factoryflow.security import PermissionDenied

STATUSES = ("requested", "approved", "rejected", "revoked", "expired", "consumed")
DEFAULT_TTL = timedelta(hours=8)


class ApprovalRequest(Base):
    __tablename__ = "approval_request"

    id: Mapped[int] = mapped_column(primary_key=True)
    approval_id: Mapped[str] = mapped_column(String(36), unique=True)
    capability_id: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="requested", index=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    scope: Mapped[dict] = mapped_column(JSON)
    scope_digest: Mapped[str] = mapped_column(String(64))
    warehouse_id: Mapped[int | None] = mapped_column(Integer)
    owner_id: Mapped[int | None] = mapped_column(Integer)
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(String(200))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_by: Mapped[str | None] = mapped_column(String(64))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_id: Mapped[str | None] = mapped_column(String(64))
    #: The principal the grant was issued *to*; another principal cannot present it.
    approved_for: Mapped[str | None] = mapped_column(String(64))


class ApiCommand(Base):
    """Request-level evidence for the unified API (never a second ledger)."""

    __tablename__ = "api_command"

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(96), unique=True)
    capability_id: Mapped[str] = mapped_column(String(32))
    principal_id: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="succeeded")
    #: Authority snapshot for re-authorising a replay without re-executing it.
    required_permissions: Mapped[list | None] = mapped_column(JSON)
    warehouse_id: Mapped[int | None] = mapped_column(Integer)
    owner_id: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def digest_scope(scope: dict[str, Any]) -> str:
    payload = json.dumps(scope, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


# ------------------------------------------------------------------ lifecycle
def request_approval(
    session: Session,
    *,
    capability_id: str,
    scope: dict[str, Any] | None = None,
    requested_by: str,
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    request_id: str | None = None,
    ttl: timedelta | None = None,
    payload: dict[str, Any] | None = None,
    approved_for: str | None = None,
) -> ApprovalRequest:
    """Record an approval request.

    New callers pass the *business payload* and let the server resolve the subject; the
    pre-resolved `scope` form is kept for the service-level helpers that already have the
    facts in hand. `approved_for` binds the grant to the principal that may execute it.
    """
    if not capability_id.startswith("CAP-"):
        raise ValidationError(f"unknown capability id {capability_id!r}")
    if payload is not None:
        from factoryflow.approvals.subject import (
            resolve_approval_scope,
            scope_warehouse_owner,
        )

        scope = resolve_approval_scope(
            session, capability_id=capability_id, payload=payload
        )
        resolved_warehouse, resolved_owner = scope_warehouse_owner(
            session, capability_id=capability_id, scope=scope
        )
        warehouse_id = warehouse_id if warehouse_id is not None else resolved_warehouse
        owner_id = owner_id if owner_id is not None else resolved_owner
    if not scope:
        raise ValidationError("an approval request must bind the business subject")
    row = ApprovalRequest(
        approval_id=str(uuid.uuid4()),
        capability_id=capability_id,
        status="requested",
        requested_by=requested_by,
        scope=scope,
        scope_digest=digest_scope(scope),
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        expires_at=_now() + (ttl or DEFAULT_TTL),
        request_id=request_id,
        approved_for=approved_for,
    )
    session.add(row)
    session.flush()
    audit_business(session, action="approval.requested", entity="approval_request",
                   entity_id=row.approval_id, actor=requested_by,
                   metadata={"capability_id": capability_id,
                             "scope_digest": row.scope_digest})
    return row


def decide(
    session: Session,
    *,
    approval_id: str,
    approver: str,
    approve: bool,
    note: str | None = None,
    approver_warehouse_ids: frozenset[int] | set[int] | None = None,
    approver_owner_ids: frozenset[int] | set[int] | None = None,
    approved_for: str | None = None,
) -> ApprovalRequest:
    """Approve or reject. Approval authority is the approver's *own* scope.

    Separation of duties: the requester may not approve its own request, and an
    approver whose persisted scope does not cover the business scope cannot approve
    merely because it holds the permission.
    """
    row = _row(session, approval_id, lock=True)
    if row.status != "requested":
        raise ConflictError(f"approval {approval_id} is {row.status}")
    if row.expires_at is not None and row.expires_at <= _now():
        row.status = "expired"
        session.flush()
        raise ConflictError(f"approval {approval_id} expired")
    if approver == row.requested_by:
        raise PermissionDenied("the requester cannot approve its own request")
    if approve:
        if approver_warehouse_ids is not None and row.warehouse_id is not None:
            if int(row.warehouse_id) not in {int(x) for x in approver_warehouse_ids}:
                raise PermissionDenied("approver scope does not cover this warehouse")
        if approver_owner_ids is not None and row.owner_id is not None:
            if int(row.owner_id) not in {int(x) for x in approver_owner_ids}:
                raise PermissionDenied("approver scope does not cover this owner")
    row.status = "approved" if approve else "rejected"
    row.approved_for = approved_for if approve else None
    row.decided_by = approver
    row.decided_at = _now()
    row.decision_note = note
    session.flush()
    audit_business(session, action="approval.approved" if approve else "approval.rejected",
                   entity="approval_request", entity_id=row.approval_id,
                   actor=approver, metadata={"capability_id": row.capability_id})
    return row


def revoke(session: Session, *, approval_id: str, actor: str) -> ApprovalRequest:
    row = _row(session, approval_id, lock=True)
    if row.status == "consumed":
        raise ConflictError(f"approval {approval_id} was already consumed")
    if row.status not in ("requested", "approved"):
        raise ConflictError(f"approval {approval_id} is {row.status}")
    row.status = "revoked"
    row.revoked_at = _now()
    audit_business(session, action="approval.revoked", entity="approval_request",
                   entity_id=row.approval_id, actor=actor,
                   metadata={"capability_id": row.capability_id})
    row.decision_note = (row.decision_note or "")[:150] + f" | revoked by {actor}"[:49]
    session.flush()
    return row


def _row(session: Session, approval_id: str, *, lock: bool = False) -> ApprovalRequest:
    stmt = select(ApprovalRequest).where(ApprovalRequest.approval_id == approval_id)
    if lock:
        stmt = stmt.with_for_update()
    row = session.scalar(stmt)
    if row is None:
        raise ValidationError(f"unknown approval {approval_id}")
    return row


def describe(session: Session, approval_id: str) -> dict[str, Any]:
    row = _row(session, approval_id)
    return {
        "approval_id": row.approval_id,
        "capability_id": row.capability_id,
        "status": row.status,
        "requested_by": row.requested_by,
        "decided_by": row.decided_by,
        "scope_digest": row.scope_digest,
        "expires_at": None if row.expires_at is None else row.expires_at.isoformat(),
        "consumed_at": None if row.consumed_at is None else row.consumed_at.isoformat(),
        "consumed_by": row.consumed_by,
    }


# ------------------------------------------------------------------ grant bridge
class DatabaseApprovalVerifier:
    """`ApprovalVerifier` backed by the database and bound to one transaction.

    `verify()` reads the approved row and returns the same `ApprovalGrant` the rest of
    the system already understands. `consume()` is a conditional UPDATE: exactly one
    execution can win, and because it runs in the business transaction, a failed
    execution rolls the consumption back with it.
    """

    def __init__(self, session: Session):
        self._session = session

    def verify(self, token: ApprovalToken | str | None,
               executor: str | None = None) -> ApprovalGrant:
        approval_id = (
            token.token if isinstance(token, ApprovalToken) else str(token or "")
        )
        if not approval_id:
            raise ApprovalError("an approval token is required")
        row = _row(self._session, approval_id)
        if row.status == "consumed":
            raise ApprovalError("approval was already consumed")
        if row.status != "approved":
            raise ApprovalError(f"approval is {row.status}, not approved")
        if row.approved_for is not None and executor is not None \
                and row.approved_for != executor:
            # The grant belongs to the principal it was issued to.
            raise ApprovalError("approval was issued to another principal")
        if row.expires_at is not None and row.expires_at <= _now():
            row.status = "expired"
            self._session.flush()
            raise ApprovalError("approval expired")
        return ApprovalGrant(
            grant_id=row.approval_id,
            capability_id=row.capability_id,
            approver=row.decided_by or "",
            scope=dict(row.scope),
            expires_at=row.expires_at,
        )

    def consume(self, grant: ApprovalGrant, executor: str | None = None) -> None:
        result = self._session.execute(
            update(ApprovalRequest)
            .where(
                ApprovalRequest.approval_id == grant.grant_id,
                ApprovalRequest.status == "approved",
                ApprovalRequest.consumed_at.is_(None),
            )
            .values(status="consumed", consumed_at=_now(),
                    consumed_by=executor or grant.approver)
        )
        if result.rowcount != 1:
            raise ApprovalError(
                f"approval {grant.grant_id} could not be consumed "
                "(already used, revoked or not approved)"
            )
        audit_business(self._session, action="approval.consumed",
                       entity="approval_request", entity_id=grant.grant_id,
                       actor=grant.approver,
                       metadata={"capability_id": grant.capability_id})
        self._session.flush()


# --------------------------------------------------------------- command journal
def payload_digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def lookup_command(session: Session, command_ref: str) -> ApiCommand | None:
    return session.scalar(select(ApiCommand).where(ApiCommand.command_ref == command_ref))


def claim_command(
    session: Session,
    *,
    command_ref: str,
    capability_id: str,
    principal_id: str,
    payload: dict[str, Any],
    required_permissions: list[str],
    warehouse_id: int | None,
    owner_id: int | None,
) -> tuple[ApiCommand, bool]:
    """Insert the command row *before* executing (P0005.1 rework §2).

    The unique index on `command_ref` is what makes "one business effect" true: two
    concurrent callers cannot both insert, so the loser is answered as a replay/conflict
    instead of executing the write a second time.
    """
    existing = lookup_command(session, command_ref)
    digest = payload_digest(payload)
    if existing is not None:
        if existing.payload_hash != digest or existing.capability_id != capability_id:
            raise ConflictError(
                f"command_ref {command_ref!r} was already used for a different request"
            )
        return existing, True
    row = ApiCommand(
        command_ref=command_ref, capability_id=capability_id, principal_id=principal_id,
        payload_hash=digest, status="succeeded",
        required_permissions=list(required_permissions),
        warehouse_id=warehouse_id, owner_id=owner_id,
    )
    session.add(row)
    session.flush()
    return row, False


def record_command(
    session: Session,
    *,
    command_ref: str,
    capability_id: str,
    principal_id: str,
    payload: dict[str, Any],
) -> tuple[ApiCommand, bool]:
    """Idempotency: same ref + same payload replays; same ref + other payload conflicts."""
    existing = lookup_command(session, command_ref)
    digest = payload_digest(payload)
    if existing is not None:
        if existing.payload_hash != digest or existing.capability_id != capability_id:
            raise ConflictError(
                f"command_ref {command_ref!r} was already used for a different request"
            )
        return existing, True
    record = ApiCommand(
        command_ref=command_ref,
        capability_id=capability_id,
        principal_id=principal_id,
        payload_hash=digest,
        status="succeeded",
    )
    session.add(record)
    session.flush()
    return record, False
