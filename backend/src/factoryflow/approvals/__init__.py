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
IDENTITY_REVIEW = "IAM-REVIEW"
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
    #: Proven authorisation sets - never a single scalar, never None-as-unrestricted.
    warehouse_ids: Mapped[list | None] = mapped_column(JSON)
    owner_ids: Mapped[list | None] = mapped_column(JSON)
    #: Responsibility chain: the human behind a requesting agent, and the delegation row.
    requester_delegator: Mapped[str | None] = mapped_column(String(64))
    requester_delegation_id: Mapped[int | None] = mapped_column(Integer)
    #: The raw business facts the narrow digest was computed from, for re-verification.
    subject_facts: Mapped[dict | None] = mapped_column(JSON)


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
    # Server-derived inputs needed to verify conditional rights, never the request.
    receipt_basis: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    warehouse_id: Mapped[int | None] = mapped_column(Integer)
    owner_id: Mapped[int | None] = mapped_column(Integer)
    principal_type: Mapped[str | None] = mapped_column(String(16))
    delegated_by: Mapped[str | None] = mapped_column(String(64))
    delegation_id: Mapped[int | None] = mapped_column(Integer)
    warehouse_ids: Mapped[list | None] = mapped_column(JSON)
    owner_ids: Mapped[list | None] = mapped_column(JSON)
    global_scope: Mapped[bool | None] = mapped_column(default=None)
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
    data_scope=None,
    authorised_warehouse_ids: set[int] | None = None,
    authorised_owner_ids: set[int] | None = None,
    requester_delegator: str | None = None,
    requester_delegation_id: int | None = None,
) -> ApprovalRequest:
    """Record an approval request.

    New callers pass the *business payload* and let the server resolve the subject; the
    pre-resolved `scope` form is kept for the service-level helpers that already have the
    facts in hand. `approved_for` binds the grant to the principal that may execute it.
    """
    if not capability_id.startswith("CAP-") and capability_id != IDENTITY_REVIEW:
        raise ValidationError(f"unknown capability id {capability_id!r}")
    warehouse_ids: list[int] | None = (
        sorted({int(x) for x in authorised_warehouse_ids})
        if authorised_warehouse_ids else None
    )
    owner_ids: list[int] | None = (
        sorted({int(x) for x in authorised_owner_ids})
        if authorised_owner_ids else None
    )
    subject_facts: dict | None = None
    if payload is not None:
        from factoryflow.approvals.authorization import approval_objects
        from factoryflow.approvals.subject import authoritative_scope

        # The raw payload is kept so an approver can re-derive the subject later even
        # when the stored scope is a narrow digest (P0005.1 third review §1 D).
        subject_facts = {key: value for key, value in payload.items()
                         if key not in ("command_ref", "request_id")}
        if capability_id != "CAP-IN-012":
            scope = authoritative_scope(session, capability_id=capability_id, payload=payload)
        if data_scope is None:
            raise ValidationError(
                "an approval request needs the requester's verified data scope"
            )
        warehouses, owners = approval_objects(
            session, capability_id=capability_id, payload=payload, scope=data_scope
        )
        if capability_id == "CAP-IN-012":
            scope = authoritative_scope(session, capability_id=capability_id, payload=payload)
            subject_facts = dict(scope)
        if not warehouses or not owners:
            # Unprovable subject: refuse rather than approve "nothing in particular".
            raise ValidationError(
                "the approval subject could not be fully authorised "
                "(empty warehouse or owner set)"
            )
        warehouse_ids = sorted(warehouses)
        owner_ids = sorted(owners)
        warehouse_id = warehouse_ids[0] if len(warehouse_ids) == 1 else None
        owner_id = owner_ids[0] if len(owner_ids) == 1 else None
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
        warehouse_ids=warehouse_ids,
        owner_ids=owner_ids,
        requester_delegator=requester_delegator,
        requester_delegation_id=requester_delegation_id,
        subject_facts=subject_facts,
    )
    session.add(row)
    session.flush()
    from factoryflow.services.flow_runtime import bind
    bind(session, row)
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
    data_scope=None,
    flow_version=None, send_back=False, seat_index=None,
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
        required_warehouses = {int(x) for x in (row.warehouse_ids or [])}
        required_owners = {int(x) for x in (row.owner_ids or [])}
        if not required_warehouses or not required_owners:
            # A subject without proven sets is not approvable.
            raise PermissionDenied(
                "approval subject has no proven warehouse/owner scope"
            )
        if approver_warehouse_ids is not None:
            if not required_warehouses <= {int(x) for x in approver_warehouse_ids}:
                raise PermissionDenied("approver scope does not cover this warehouse set")
        if approver_owner_ids is not None:
            if not required_owners <= {int(x) for x in approver_owner_ids}:
                raise PermissionDenied("approver scope does not cover this owner set")
    if approve and data_scope is not None and row.scope:
        # The facts must still describe what was requested: re-prove the subject when
        # the stored subject carries enough business keys to do so. A narrow subject
        # (e.g. a document number and its hash) is re-proved by the executor under its
        # own lock, which is where the document is re-derived.
        from factoryflow.approvals.authorization import approval_objects

        recheck_payload = dict(row.subject_facts or {}) or _payload_from_scope(row.scope)
        if not recheck_payload:
            # No preserved facts and no resolvable payload: refuse rather than approve a
            # subject nobody can re-validate.
            raise ConflictError(
                "the approval subject cannot be re-validated from preserved facts"
            )
        if recheck_payload.get("lines") or recheck_payload.get("variance_id") \
                or recheck_payload.get("task_id") or recheck_payload.get("warehouse_id") \
                or recheck_payload.get("doc_no") or row.capability_id == "CAP-IN-012":
            warehouses, owners = approval_objects(
                session, capability_id=row.capability_id,
                payload=recheck_payload, scope=data_scope,
            )
            if sorted(warehouses) != sorted(int(x) for x in (row.warehouse_ids or [])) \
                    or sorted(owners) != sorted(int(x) for x in (row.owner_ids or [])):
                raise ConflictError(
                    "the business facts changed since the approval was requested"
                )
            if row.capability_id == "CAP-TASK-005":
                from factoryflow.approvals.authorization import task_proof_matches

                if not task_proof_matches(session, row):
                    raise ConflictError("申请所依据的在途实绩已改变，请重新申请。")
            if row.capability_id == "CAP-RES-015":
                from factoryflow.services.strategy_review import subject
                from factoryflow.services.locks import acquire_scope_lock
                acquire_scope_lock(session, row.warehouse_id)
                if subject(session, recheck_payload) != row.scope:
                    raise ConflictError("审批所依据的策略已变更，请重新申请。")
            if row.capability_id == "CAP-IN-012":
                from factoryflow.services.inbound_service import lock_receipt
                from factoryflow.services.receipt_settlement import authorize, subject

                receipt, _ = authorize(session, recheck_payload["receipt_id"], data_scope)
                lock_receipt(session, receipt, data_scope)
                if subject(session, recheck_payload) != row.scope:
                    raise ConflictError("收货事实已变化，请重新核实。")
    return record_decision(session, row, approver, approve, note, approved_for,
                           flow_version=flow_version, send_back=send_back, seat_index=seat_index)


def record_decision(session, row, approver, approve, note, approved_for, *,
                    flow_version=None, send_back=False, seat_index=None):
    """Only after locking and verifying the relevant business or identity subject."""
    from factoryflow.services.flow_runtime import participate
    if not participate(session, row, approver, approve, note, version=flow_version,
                       send_back=send_back, seat_index=seat_index):
        return row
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
    from factoryflow.services.flow_runtime import finish
    finish(session, row, actor, revoked=True)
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
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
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
        from factoryflow.approvals.authorization import task_proof_matches

        if not task_proof_matches(self._session, row):
            raise ApprovalError("审批未覆盖任务的全部仓库或最新在途实绩，请撤销后重新申请。")
        return ApprovalGrant(
            grant_id=row.approval_id,
            capability_id=row.capability_id,
            approver=row.decided_by or "",
            scope=dict(row.scope),
            expires_at=row.expires_at,
        )

    def consume(self, grant: ApprovalGrant, executor: str | None = None) -> None:
        if not executor:
            # The executor is part of the consumption condition: an unbound consumption
            # could not be attributed to anyone (P0005.1 third review §1 C).
            raise ApprovalError("consuming an approval requires the executing principal")
        now = _now()
        result = self._session.execute(
            update(ApprovalRequest)
            .where(
                ApprovalRequest.approval_id == grant.grant_id,
                ApprovalRequest.status == "approved",
                ApprovalRequest.consumed_at.is_(None),
                ApprovalRequest.approved_for.isnot(None),
                ApprovalRequest.approved_for == executor,
                (ApprovalRequest.expires_at.is_(None))
                | (ApprovalRequest.expires_at > now),
            )
            .values(status="consumed", consumed_at=now, consumed_by=executor)
        )
        if result.rowcount != 1:
            raise ApprovalError(
                f"approval {grant.grant_id} could not be consumed "
                "(already used, revoked or not approved)"
            )
        from factoryflow.services.flow_graph import BY_CAP
        if grant.capability_id in BY_CAP:
            from factoryflow.services.flow_runtime import finish
            finish(self._session, _row(self._session, grant.grant_id), executor)
        audit_business(self._session, action="approval.consumed",
                       entity="approval_request", entity_id=grant.grant_id,
                       actor=executor,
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
    warehouse_id: int | None = None,
    owner_id: int | None = None,
    warehouse_ids: list[int] | None = None,
    owner_ids: list[int] | None = None,
    global_scope: bool = False,
    principal_type: str | None = None,
    delegated_by: str | None = None,
    delegation_id: int | None = None,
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
        warehouse_ids=None if warehouse_ids is None else sorted(int(x) for x in warehouse_ids),
        owner_ids=None if owner_ids is None else sorted(int(x) for x in owner_ids),
        global_scope=bool(global_scope),
        principal_type=principal_type, delegated_by=delegated_by,
        delegation_id=delegation_id,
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


def _payload_from_scope(scope: dict[str, Any]) -> dict[str, Any]:
    """The subset of a stored scope that the authorisation helpers need as payload."""
    payload = {key: value for key, value in scope.items()
               if key in ("warehouse_id", "receipt_id", "variance_id", "task_id",
                          "lines", "doc_no", "reason", "identity_id", "location_id")}
    if "lines" not in payload and "identity_id" in scope:
        payload["lines"] = []
    return payload


def grant_binds(grant, capability_id: str, facts: dict[str, Any]) -> bool:
    """Does this grant *bind* these facts?

    `ApprovalGrant.covers()` asks "is the grant inside the request". A service that
    re-derives only a subset of the facts (and whose subject hash already covers the
    rest) needs the opposite direction: every fact it derived must be present in the
    grant. Both directions are strict; neither lets a grant authorise a different
    subject.
    """
    if grant is None or grant.capability_id != capability_id:
        return False
    for key, value in facts.items():
        if grant.scope.get(key) != value:
            return False
    return True
