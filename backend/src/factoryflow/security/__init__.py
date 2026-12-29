"""Trusted identity, authorization context and controlled invocation (RP-01 W2).

The distinction this module enforces (W1 contract §二之二):

  * :class:`TrustedPrincipal` and :class:`AuthorizationContext` are data objects.
  * Only an instance produced by a :class:`CredentialVerifier` — i.e. sealed here —
    counts as a *verified execution context*. A dataclass, a boolean flag or a
    caller-supplied field is never proof of authentication.

`AuthorizationContext.__post_init__` refuses to build without the module-private
seal, so "construct your own context" is a programming error, not a bypass path.

Scope of the guarantee (W1-F01 / W2-F02): this is a **misuse barrier inside
trusted application code**, not a sandbox. The seal is a module-level object, so
any code running *in this process* can reach it — including a hostile Python
plugin. What the barrier guarantees is that accidentally passing a dict, a
namespace or a look-alike object never becomes authority; what it cannot
guarantee is protection against arbitrary code executing in the same interpreter.
Identity is never taken from HTTP payloads, headers or client declarations, and
the HTTP adapter is the only place a request becomes a context.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from factoryflow.audit.service import record_audit
from factoryflow.errors import AppError


class PrincipalType(str, Enum):
    USER = "user"
    SERVICE = "service"
    DEVICE = "device"
    AGENT = "agent"


class SecurityError(AppError):
    """Base class for authorization refusals (never leaks sensitive values).

    W3-D: the public channel is a **fixed, generic** message; the detailed reason
    (which scope, which id, which policy) stays on the internal channel for logs.
    `expose_message` must stay False - these messages name objects and policies.
    """

    code = "SECURITY_ERROR"
    http_status = 403
    default_message = "access denied"
    expose_message = False


class Unauthenticated(SecurityError):
    code = "UNAUTHENTICATED"
    http_status = 401
    default_message = "unauthenticated"


class PermissionDenied(SecurityError):
    code = "PERMISSION_DENIED"
    http_status = 403
    default_message = "forbidden"


class ScopeViolation(SecurityError):
    code = "SCOPE_VIOLATION"
    http_status = 404  # out of scope and absent are indistinguishable on purpose
    default_message = "not found"


class CapabilityNotAdmitted(SecurityError):
    """The capability has no verified admission decision yet (RP-01 W4-0)."""

    code = "CAPABILITY_NOT_ADMITTED"
    http_status = 403
    default_message = "forbidden"


def build_authorization_context(
    *,
    principal: "TrustedPrincipal",
    permissions: frozenset[str] | set[str],
    warehouse_ids: frozenset[int] | set[int],
    owner_ids: frozenset[int] | set[int],
    session_id: str,
    correlation_id: str | None = None,
    delegation: "Delegation | None" = None,
    global_scope: bool = False,
) -> "AuthorizationContext":
    """Seal a context for a *credential verifier* (P0005.1).

    The only sanctioned constructor outside this module: verifiers have already read
    the durable facts (session row, principal, roles, scopes). It is deliberately not
    a public "make me a context" API - passing it data you did not authenticate is
    still a programming error.
    """
    return AuthorizationContext(
        principal=principal,
        permissions=frozenset(permissions),
        warehouse_ids=frozenset(warehouse_ids),
        owner_ids=frozenset(owner_ids),
        session_id=session_id,
        correlation_id=correlation_id,
        delegation=delegation,
        global_scope=global_scope,
        _seal=_SEAL,
    )


class DelegationRefused(SecurityError):
    """No trusted delegation source: refuse rather than trust a declared id."""

    code = "DELEGATION_REFUSED"
    http_status = 403
    default_message = "delegation refused"


#: Module-private seal. Only `_seal()` (used by verifiers) can produce it.
_SEAL = object()


@dataclass(frozen=True, slots=True)
class Delegation:
    """Who is acting on whose behalf. Effective rights only ever shrink."""

    agent_id: str
    delegator_id: str
    #: The persisted delegation row this context acts under (P0005.1 third review §1 B).
    delegation_id: int | None = None

    def intersect(self, agent: "AuthorizationContext", delegator: "AuthorizationContext") -> "Delegation":
        return Delegation(agent_id=agent.principal.principal_id, delegator_id=delegator.principal.principal_id)


@dataclass(frozen=True, slots=True)
class TrustedPrincipal:
    principal_id: str
    principal_type: PrincipalType
    display_name: str = ""
    issuer: str = ""
    authenticated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuthorizationContext:
    """A verified execution context. Constructing one without the seal fails."""

    principal: TrustedPrincipal
    permissions: frozenset[str]
    warehouse_ids: frozenset[int]
    owner_ids: frozenset[int]
    session_id: str
    correlation_id: str | None = None
    delegation: Delegation | None = None
    #: Explicit global grant (`*.global`); empty scope never implies global.
    global_scope: bool = False
    _seal: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise PermissionError(
                "AuthorizationContext must be produced by a CredentialVerifier; "
                "a hand-built context is not proof of authentication"
            )

    # -- helpers -------------------------------------------------------
    def require_permissions(self, needed: set[str]) -> None:
        missing = needed - set(self.permissions)
        if missing:
            raise PermissionDenied(f"missing permissions {sorted(missing)}")

    def narrow_warehouses(self, requested: set[int] | None) -> frozenset[int]:
        return self._narrow(self.warehouse_ids, requested, "warehouse")

    def narrow_owners(self, requested: set[int] | None) -> frozenset[int]:
        return self._narrow(self.owner_ids, requested, "owner")

    def effective_warehouses(self) -> frozenset[int]:
        """The warehouses this context actually covers (empty means "all" only globally)."""
        return self.warehouse_ids

    def _narrow(self, allowed: frozenset[int], requested: set[int] | None, label: str) -> frozenset[int]:
        if requested is None:
            return allowed
        if not requested:
            raise ScopeViolation(f"empty {label} scope is a refusal, not 'unrestricted'")
        if self.global_scope:
            # A `*.global` principal is authorised for every warehouse/owner: narrowing to a
            # concrete one is a filter on the request, not an escalation.
            return frozenset(requested)
        if not allowed:
            raise ScopeViolation(f"principal has no {label} scope")
        extra = set(requested) - set(allowed)
        if extra:
            raise ScopeViolation(f"{label} scope {sorted(extra)} exceeds the authorised scope")
        return frozenset(requested)


def is_verified_context(candidate: object) -> bool:
    """True only for a context produced by a verifier in this process.

    `type(...) is AuthorizationContext` (not `isinstance`) rejects subclasses and
    look-alikes; the seal check rejects a same-class object built by circumventing
    `__post_init__` via `object.__new__`.
    """
    return type(candidate) is AuthorizationContext and getattr(candidate, "_seal", None) is _SEAL


def _seal(
    *,
    principal: TrustedPrincipal,
    permissions: Iterable_str,
    warehouse_ids: frozenset[int],
    owner_ids: frozenset[int],
    session_id: str,
    delegation: Delegation | None = None,
    correlation_id: str | None = None,
) -> AuthorizationContext:
    """Create a verified context. Only verifiers may call this."""
    perms = frozenset(permissions)
    return AuthorizationContext(
        principal=principal,
        permissions=perms,
        warehouse_ids=warehouse_ids,
        owner_ids=owner_ids,
        session_id=session_id,
        correlation_id=correlation_id,
        delegation=delegation,
        global_scope="*.global" in perms,
        _seal=_SEAL,
    )


Iterable_str = frozenset[str] | set[str] | tuple[str, ...]


@runtime_checkable
class CredentialVerifier(Protocol):
    """Resolves a bearer credential into a verified context."""

    def verify(self, credential: str | None) -> AuthorizationContext: ...


@dataclass(frozen=True, slots=True)
class _StaticAccount:
    token_sha256: str
    principal: TrustedPrincipal
    permissions: frozenset[str]
    warehouse_ids: frozenset[int]
    owner_ids: frozenset[int]
    delegated_by: str | None = None


@dataclass(frozen=True, slots=True)
class _DelegatorGrant:
    """Server-side delegation record (not an audit line, not a claimed id)."""

    permissions: frozenset[str]
    warehouse_ids: frozenset[int]
    owner_ids: frozenset[int]


class StaticTokenVerifier:
    """Reference verifier for tests and controlled deployments.

    Tokens are configured out-of-band (never in code); comparison is constant
    time against a SHA-256 digest, and nothing about the token is logged.
    """

    def __init__(
        self,
        accounts: dict[str, dict[str, Any]],
        *,
        delegations: dict[str, dict[str, Any]] | None = None,
    ):
        """`delegations` is the trusted record of who may delegate what.

        A delegation is only honoured when the delegator has a record here; effective
        authority is the **intersection** of agent and delegator, so a delegated
        principal can never exceed the person they act for.
        """
        self._delegations: dict[str, _DelegatorGrant] = {
            principal_id: _DelegatorGrant(
                permissions=frozenset(spec.get("permissions", ())),
                warehouse_ids=frozenset(int(x) for x in spec.get("warehouse_ids", ())),
                owner_ids=frozenset(int(x) for x in spec.get("owner_ids", ())),
            )
            for principal_id, spec in (delegations or {}).items()
        }
        self._accounts: list[_StaticAccount] = []
        for token, spec in accounts.items():
            if not token:
                raise ValueError("empty token is not a valid credential")
            self._accounts.append(
                _StaticAccount(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal=TrustedPrincipal(
                        principal_id=spec["principal_id"],
                        principal_type=PrincipalType(spec.get("principal_type", "user")),
                        display_name=spec.get("display_name", ""),
                        issuer="static-token",
                        authenticated_at=datetime.now(timezone.utc),
                    ),
                    permissions=frozenset(spec.get("permissions", ())),
                    warehouse_ids=frozenset(int(x) for x in spec.get("warehouse_ids", ())),
                    owner_ids=frozenset(int(x) for x in spec.get("owner_ids", ())),
                    delegated_by=spec.get("delegated_by"),
                )
            )

    def verify(self, credential: str | None) -> AuthorizationContext:
        if not credential:
            raise Unauthenticated("missing credential")
        digest = hashlib.sha256(credential.encode()).hexdigest()
        for account in self._accounts:
            if hmac.compare_digest(digest, account.token_sha256):
                if account.delegated_by:
                    return self._delegated(account)
                return _seal(
                    principal=account.principal,
                    permissions=account.permissions,
                    warehouse_ids=account.warehouse_ids,
                    owner_ids=account.owner_ids,
                    session_id=f"sess-{account.principal.principal_id}",
                )
        raise Unauthenticated("unknown credential")

    def _delegated(self, account: _StaticAccount) -> AuthorizationContext:
        """Effective authority = agent ∩ delegator, and only with a trusted record."""
        grant = self._delegations.get(account.delegated_by or "")
        if grant is None:
            # A declared `delegated_by` string is not proof of delegation.
            raise DelegationRefused(
                "delegation has no trusted authorisation record; refusing to issue a context"
            )
        permissions = account.permissions & grant.permissions
        warehouses = account.warehouse_ids & grant.warehouse_ids
        owners = account.owner_ids & grant.owner_ids
        if not permissions:
            raise DelegationRefused(
                "delegated principal shares no permission with its delegator"
            )
        if account.warehouse_ids and not warehouses:
            raise ScopeViolation("delegation shares no warehouse scope with its delegator")
        if account.owner_ids and not owners:
            raise ScopeViolation("delegation shares no owner scope with its delegator")
        return _seal(
            principal=account.principal,
            permissions=permissions,
            warehouse_ids=warehouses,
            owner_ids=owners,
            session_id=f"sess-{account.principal.principal_id}",
            delegation=Delegation(
                agent_id=account.principal.principal_id,
                delegator_id=account.delegated_by or "",
            ),
        )


class RejectingVerifier:
    """Default in production: no verifier configured means nothing is trusted."""

    def verify(self, credential: str | None) -> AuthorizationContext:
        raise Unauthenticated("no credential verifier is configured")


def audit_refusal_separately(
    *,
    principal_id: str,
    principal_type: str | None,
    action: str,
    entity: str,
    reason: str,
    correlation_id: str | None = None,
) -> None:
    """Persist a refusal in its own short transaction.

    Business work must never be committed (or rolled back) by an authorisation
    refusal, so the evidence is written on a separate session. Failure to write
    leaves a diagnostic signal rather than silence.
    """
    from sqlalchemy.orm import sessionmaker

    from factoryflow.db import get_engine
    from factoryflow.observability.logging import get_logger
    from factoryflow.audit.service import record_audit

    try:
        factory = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)
        with factory() as audit_session:
            record_audit(
                audit_session,
                action=action,
                entity_type=entity,
                entity_id="denied",
                actor_type="service",
                actor_id=principal_id[:64],
                outcome="failure",
                reason_code=reason,
                correlation_id=correlation_id,
                metadata={"principal_type": principal_type},
            )
            audit_session.commit()
    except Exception as exc:  # pragma: no cover - infrastructure failure
        get_logger("security").warning(
            "refusal_audit_failed", error_type=type(exc).__name__, action=action
        )


#: Capabilities admitted on the trusted (production) invocation path.
#:
#: Admission is **not** an authorisation decision: an admitted capability still runs
#: its own object authorisation and approval checks. Everything not listed here is
#: refused before any handler runs, because no W4 batch has passed its
#: normal/refusal acceptance for it yet. Adding an entry requires that acceptance
#: and an independent review; clients, payloads and callers cannot extend it.
ADMITTED_CAPABILITIES: frozenset[str] = frozenset(
    {
        # Warehouse Designer product surface (P0006.2). These are implementation-tool
        # contracts, not standard business capabilities: they are counted separately from the
        # 75-item denominator and carry their own permissions (designer.read/write).
        "CAP-DSN-001",
        "CAP-DSN-002",
        "CAP-DSN-003",
        "CAP-DSN-004",
        "CAP-DSN-005",
        "CAP-DSN-006",
        "CAP-DSN-007",
        "CAP-DSN-008",
        "CAP-DSN-009",
        # Web console product query surfaces (P0006.3). Read-only console reads over the same
        # authoritative facts; counted separately from the 75 business capabilities and from
        # the Designer's own denominator.
        "CAP-WEB-001",
        "CAP-WEB-002",
        "CAP-WEB-003",
        "CAP-WEB-004",
        "CAP-WEB-005",
        "CAP-WEB-006",
        "CAP-WEB-007",
        "CAP-WEB-008",
        "CAP-WEB-009",
        "CAP-WEB-010",
        "CAP-WEB-011",
        "CAP-WEB-012",
        "CAP-WEB-013",
        "CAP-WEB-014",
        "CAP-WEB-015",
        "CAP-WEB-016",
        "CAP-WEB-017",
        # P0007 foundation configuration surface. Its own denominator: definitions, master-data
        # query, impact preview, onboarding templates, partners and master-data import.
        "CAP-CFG-001",
        "CAP-CFG-002",
        "CAP-CFG-003",
        "CAP-CFG-004",
        "CAP-CFG-005",
        "CAP-CFG-006",
        "CAP-CFG-007",
        "CAP-CFG-008",
        "CAP-CFG-009",
        # P0007 D0019. Business review never confers a high-risk grant.
        "CAP-DOC-001", "CAP-DOC-002", "CAP-DOC-003", "CAP-DOC-004",
        "CAP-DOC-005", "CAP-DOC-006", "CAP-DOC-007", "CAP-DOC-008",
        "CAP-DOC-009", "CAP-DOC-010", "CAP-PROD-001", "CAP-PROD-002", "CAP-PROD-003", "CAP-PROD-004", "CAP-PROD-005", "CAP-PROD-006",
        "CAP-INC-001", "CAP-INC-002", "CAP-INC-003", "CAP-INC-004",
        "CAP-PROD-007", "CAP-PROD-008", "CAP-PROD-009", "CAP-PROD-010",
        # W3 wired and reviewed
        "CAP-MD-001",
        "CAP-INV-017",
        "CAP-INV-014",
        "CAP-HU-007",
        "CAP-IN-006",
        "CAP-IN-007",
        "CAP-IN-008",
        "CAP-PA-004",
        "CAP-PA-005",
        "CAP-MV-001",
        "CAP-MV-003",
        "CAP-OUT-001",
        "CAP-OUT-002",
        "CAP-OUT-005",
        # W4-1A read batch, admitted after independent review PASS (W4-1A-ADMIT)
        "CAP-IN-005",
        "CAP-IN-009",
        "CAP-OUT-009",
        "CAP-PA-006",
        "CAP-IGW-001", "CAP-IGW-002", "CAP-IGW-003", "CAP-IGW-004",
        "CAP-ALR-001", "CAP-ALR-002", "CAP-ALR-003", "CAP-ALR-004",
        "CAP-OPS-001", "CAP-OPS-002", "CAP-OPS-003",
        "CAP-RET-006", "CAP-RET-007", "CAP-RET-008", "CAP-RET-009", "CAP-RET-010",
        "CAP-TASK-012",
        # W4-2A basic writes, admitted after independent review PASS (W4-2A-ADMIT)
        "CAP-MD-008",
        "CAP-IN-010",
        "CAP-RET-001",
        # W4-2B task lifecycle, admitted after independent review (W4-2B-ADMIT)
        "CAP-TASK-008",
        "CAP-TASK-009",
        "CAP-TASK-010",
        "CAP-TASK-004",
        # W4-3 outbound/movement batch, admitted after review (W4-3-ADMIT)
        "CAP-OUT-003",
        "CAP-OUT-004",
        "CAP-OUT-008",
        "CAP-TASK-011",
        # W4-4 counting and reverse batch, admitted after review (W4-4-ADMIT)
        "CAP-CNT-001",
        "CAP-CNT-002",
        "CAP-CNT-003",
        "CAP-CNT-008",
        "CAP-CNT-009",
        "CAP-CNT-010",
        "CAP-CNT-011",
        # P0007 counting closure (§5.12): blind worklist, progress/accuracy, assign, claim.
        "CAP-CNT-012",
        "CAP-CNT-013",
        "CAP-CNT-014",
        "CAP-CNT-015",
        "CAP-RET-003",
        "CAP-RET-005",
        # W4-5 first batch, admitted after independent review (W4-5-ADMIT-1)
        "CAP-IN-011",
        "CAP-IN-012",
        "CAP-IN-013",
        "CAP-IN-014",
        "CAP-IN-015",
        "CAP-MV-002",
        # W4-5 second batch, admitted after independent review (W4-5-ADMIT-2)
        "CAP-RET-002",
        "CAP-RET-004",
        # W4-5 third batch, admitted after independent review (W4-5-ADMIT-3)
        "CAP-INV-015",
        "CAP-INV-016",
        # P0005.2 first module: HU types and carrier lifecycle (with their contracts)
        "CAP-HU-008",
        "CAP-HU-009",
        # P0005.2 second module: master data and packaging conversion
        "CAP-MD-009",
        "CAP-MD-010",
        "CAP-MD-011",
        # P0005.2 third module: packing units and repacking
        "CAP-OUT-012",
        # P0005.2 fourth module: warehouse structure and product master data
        "CAP-MD-012",
        "CAP-MD-013",
        # P0005.3 warehouse resources and physical storage
        "CAP-RES-008",
        "CAP-RES-009",
        "CAP-RES-010",
        "CAP-RES-011",
        # P0005.4 space, analysis and explainable recommendations
        "CAP-RES-012",
        "CAP-ANA-001",
        "CAP-RES-013",
        "CAP-RES-015",
        "CAP-ANA-002",
        "CAP-VAS-001", "CAP-VAS-002", "CAP-VAS-003", "CAP-VAS-004",
        "CAP-SCH-001", "CAP-SCH-002", "CAP-SCH-003", "CAP-SCH-004", "CAP-SCH-005",
        "CAP-KB-001", "CAP-KB-002", "CAP-KB-003",
        "CAP-AIM-001", "CAP-AIM-002", "CAP-AIM-003", "CAP-AIM-004",
        "CAP-OPEN-001", "CAP-OPEN-002", "CAP-OPEN-003",
        "CAP-KIT-001", "CAP-KIT-002",
        "CAP-XD-001", "CAP-XD-002", "CAP-XD-003",
        # P0005.4 replenishment, waves and layout optimisation
        "CAP-IE-001", "CAP-IE-006", "CAP-IE-007",
        "CAP-OUT-014", "CAP-OUT-022",
        "CAP-OUT-015",
        "CAP-OUT-016",
        "CAP-OUT-017",
        "CAP-OUT-018",
        "CAP-OUT-019",
        "CAP-OUT-020",
        "CAP-OUT-021",
        "CAP-RES-014",
        # P0005.5 freeze, quality, serial, trace and reconciliation
        "CAP-IE-002",
        "CAP-IE-003",
        "CAP-MD-006",
        "CAP-INV-001",
        "CAP-INV-012",
        # P0005.5 checkpoint B: business history and command/compensation trace
        "CAP-AUD-003",
        "CAP-AUD-004",
        # P0005.5 checkpoint C: cross-warehouse arrival, in-transit, lifecycle, loss
        "CAP-IE-005",
        "CAP-INV-008",
        "CAP-INV-011",
        "CAP-TASK-002",
        "CAP-TASK-005",
        # P0006.1: the console's read-only operations overview
        "CAP-RPT-005", "CAP-RPT-006", "CAP-RPT-007", "CAP-RPT-008", "CAP-RPT-009",
        "CAP-RPT-016", "CAP-RPT-017", "CAP-RPT-018", "CAP-RPT-019",
        "CAP-RPT-020", "CAP-RPT-021", "CAP-RPT-022", "CAP-RPT-023", "CAP-RPT-024", "CAP-RPT-025",
        "CAP-RPT-026", "CAP-RPT-027", "CAP-RPT-028",
        "CAP-RPT-010", "CAP-RPT-011", "CAP-RPT-012", "CAP-RPT-013", "CAP-RPT-014", "CAP-RPT-015",
        "CAP-RPT-001", "CAP-RPT-002", "CAP-RPT-003", "CAP-RPT-004",
    }
)


def require_admission(capability_id: str) -> None:
    """Refuse a capability that has not passed a W4 batch admission.

    This is the **production** rule and it reads the formal allowlist only
    (RP-01 W4-1A.1 removed the process-global test override). A test that needs to
    exercise a not-yet-admitted capability uses the dedicated test client subclass in
    `factoryflow.testing`, which overrides the check on that instance alone.
    """
    if capability_id not in ADMITTED_CAPABILITIES:
        raise CapabilityNotAdmitted(
            f"{capability_id} has no admitted authorisation decision yet"
        )


def record_denial(
    session,
    *,
    context: AuthorizationContext | None,
    action: str,
    entity: str,
    reason: str,
) -> None:
    """Audit a refusal. Never records tokens, credentials or stock quantities."""
    record_audit(
        session,
        action=action,
        entity_type=entity,
        entity_id="denied",
        actor_type="service",
        actor_id=(context.principal.principal_id if context else "anonymous")[:64],
        outcome="failure",
        reason_code=reason,
        metadata={
            "principal_type": str(context.principal.principal_type) if context else None,
            "delegation": (context.delegation.agent_id if context and context.delegation else None),
        },
    )
