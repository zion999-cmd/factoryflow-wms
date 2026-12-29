"""Deterministic capability client — the acceptance path for §6.4 / §四.

    discover → validate input → authorise → (approve if high risk) → invoke
             → validate output → audit

Safety rules (P0004.1.1 §四):

* **HIGH_RISK capabilities require a server-side approval grant.** A payload
  field naming an approver is *not* accepted as proof. With no verifier
  configured the high-risk surface is simply unreachable.
* Every invocation carries a `CallContext` (real user, service principal, session)
  which is what the audit trail records — not a caller-supplied string.
* Inputs and outputs are validated with `jsonschema`.
* Declared permissions / effects / audit events must match what the handler
  actually does; that is asserted by `verify_handler_consistency()`.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from sqlalchemy.orm import Session

from factoryflow.capabilities import (
    CapabilityContract,
    CapabilityRegistry,
    Completion,
    ContractError,
    SideEffect,
    authorise,
    validate_input,
    validate_output,
)
from factoryflow.capabilities.approval import (
    ApprovalError,
    ApprovalToken,
    ApprovalVerifier,
    RejectingVerifier,
)
from factoryflow.capabilities.contracts import build_registry, make_handlers
from factoryflow.security import SecurityError


@dataclass(frozen=True, slots=True)
class CallContext:
    """Who is calling. Recorded in audit; never taken from the payload."""

    user_id: str
    service_id: str
    session_id: str

    def as_dict(self) -> dict[str, str]:
        return {
            "user_id": self.user_id,
            "service_id": self.service_id,
            "session_id": self.session_id,
        }


#: Effects a handler is allowed to have, per capability. Declared next to the
#: contract and checked so the manifest cannot drift from the implementation.
HANDLER_EFFECTS: dict[str, tuple[str, ...]] = {
    "CAP-DOC-001": ("read:document_review",),
    "CAP-DOC-002": ("write:document_review",),
    "CAP-DOC-003": ("write:document_review",),
    "CAP-DOC-004": ("write:document_review",),
    "CAP-DOC-005": ("read:document_review",),
    "CAP-DOC-006": ("write:configuration",),
    "CAP-DOC-007": ("read:document_review",),
    "CAP-DOC-008": ("read:document_review",),
    "CAP-DOC-009": ("write:document_review",),
    "CAP-DOC-010": ("read:document_review",),
    "CAP-INC-001": ("read:incident",),
    "CAP-INC-002": ("write:incident", "write:hold"),
    "CAP-INC-004": ("write:incident", "write:hold", "write:stock"),
    "CAP-INC-003": ("write:incident",),
    "CAP-PROD-001": ("read:production",),
    "CAP-PROD-002": ("write:production",),
    "CAP-PROD-003": ("read:production",),
    "CAP-PROD-009": ("read:production",),
    "CAP-PROD-010": ("write:production", "write:reservation"),
    "CAP-PROD-007": ("write:production", "write:inbound_order"),
    "CAP-PROD-008": ("read:production",),
    "CAP-PROD-005": ("write:stock", "write:task_execution", "write:production"),
    "CAP-PROD-006": ("read:production",),
    "CAP-PROD-004": ("write:reservation",),
    "CAP-MD-001": ("read:stock",),
    "CAP-INV-017": ("read:stock",),
    "CAP-INV-014": ("read:stock",),
    "CAP-HU-007": ("read:stock",),
    "CAP-HU-008": ("write:masterdata",),
    "CAP-MD-009": ("write:masterdata",),
    "CAP-MD-010": ("write:masterdata",),
    "CAP-MD-011": ("write:masterdata",),
    "CAP-RES-008": ("write:masterdata",),
    "CAP-RES-009": (),
    "CAP-RES-010": ("write:masterdata",),
    "CAP-RES-011": ("write:task",),
    "CAP-RES-012": ("write:masterdata",),
    "CAP-ANA-001": (),
    "CAP-ANA-002": ("write:masterdata",),
    "CAP-VAS-001": ("read:task",),
    "CAP-VAS-002": ("write:task",),
    "CAP-VAS-003": ("write:task",),
    "CAP-VAS-004": ("write:task", "write:stock", "write:handling_unit"),
    "CAP-SCH-001": ("read:duty_schedule",),
    "CAP-SCH-002": ("write:duty_schedule",),
    "CAP-SCH-003": ("read:duty_ticket",),
    "CAP-SCH-005": ("write:count_plan","write:stock_held","write:duty_record"),
    "CAP-SCH-004": ("write:duty_record",),
    "CAP-KB-001": ("read:product_manual",),
    "CAP-KB-002": ("read:manual_preview",),
    "CAP-KB-003": ("write:manual_release",),
    "CAP-AIM-001": ("read:models",),
    "CAP-AIM-002": ("write:model_probe",),
    "CAP-AIM-003": ("write:model_release",),
    "CAP-AIM-004": ("read:model_notice",),
    "CAP-OPEN-001": ("read:stock",),
    "CAP-OPEN-002": ("write:stock", "write:hold", "write:reservation"),
    "CAP-OPEN-003": ("read:stock",),
    "CAP-KIT-001": ("read:stock",),
    "CAP-KIT-002": ("write:stock",),
    "CAP-XD-001": ("read:outbound",),
    "CAP-XD-002": ("write:outbound_allocation", "write:stock_reserved", "write:putaway_demand"),
    "CAP-XD-003": ("write:outbound_allocation", "write:stock_reserved", "write:putaway_demand"),
    "CAP-RES-015": ("write:masterdata",),
    "CAP-RES-013": (),
    "CAP-IE-001": ("write:task","write:stock"),
    "CAP-IE-006": ("read:task","read:stock"),
    "CAP-IE-007": ("write:task","write:stock"),
    "CAP-OUT-014": ("write:outbound", "write:task", "write:reservation"),
    "CAP-OUT-015": ("read:outbound",),
    "CAP-OUT-016": ("write:outbound",),
    "CAP-OUT-017": ("read:outbound",),
    "CAP-OUT-022": ("read:outbound", "read:task"),
    "CAP-OUT-020": ("read:outbound",),
    "CAP-OUT-021": ("write:stock", "write:outbound_order", "write:putaway_demand"),
    "CAP-OUT-019": ("write:outbound",),
    "CAP-OUT-018": ("write:stock", "write:outbound_order", "write:putaway_demand"),
    "CAP-RES-014": ("write:task",),
    "CAP-IE-002": ("write:hold",),
    "CAP-IE-003": ("write:stock",),
    "CAP-MD-006": ("write:masterdata",),
    "CAP-INV-001": (),
    "CAP-INV-012": ("write:reconcile",),
    "CAP-IE-005": ("write:task_execution", "write:stock"),
    "CAP-INV-008": (),
    "CAP-INV-011": (),
    "CAP-TASK-002": (),
    "CAP-TASK-005": ("write:stock", "write:task_execution"),
    # Warehouse Designer (P0006.2): reads are side-effect free; apply/drafts/excel write the
    # same master-data facts the resource services write.
    "CAP-DSN-001": (),
    "CAP-DSN-002": (),
    "CAP-DSN-003": ("write:masterdata",),
    "CAP-DSN-004": (),
    "CAP-DSN-005": ("write:masterdata",),
    "CAP-DSN-006": (),
    # P0006.3 product query surfaces: paged console reads, no side effect at all.
    "CAP-WEB-001": ("read:console",),
    "CAP-WEB-002": ("read:console",),
    "CAP-WEB-003": ("read:console",),
    "CAP-WEB-004": ("read:console",),
    "CAP-WEB-005": ("read:console",),
    "CAP-WEB-006": ("read:console",),
    "CAP-WEB-007": ("read:console",),
    "CAP-WEB-008": ("read:console",),
    "CAP-WEB-009": ("read:console",),
    # The three closing writes the console needs (shipment creation, short close, order close).
    "CAP-WEB-010": ("write:staging_binding",),
    "CAP-WEB-011": ("write:inbound",),
    "CAP-WEB-012": ("write:outbound",),
    "CAP-WEB-013": ("write:inbound",),
    "CAP-WEB-014": ("write:task",),
    "CAP-WEB-015": ("write:task",),
    "CAP-WEB-016": ("write:stock",),
    "CAP-WEB-017": ("write:masterdata",),
    # P0007 foundation configuration surface. Reads are side-effect free; writes touch the
    # definition catalog, partner links, warehouse structure and the initialisation template.
    "CAP-CFG-001": ("read:configuration",),
    "CAP-CFG-002": ("write:configuration",),
    "CAP-CFG-003": ("read:configuration",),
    "CAP-CFG-004": ("read:configuration",),
    "CAP-CFG-005": ("read:configuration",),
    "CAP-CFG-006": ("write:masterdata",),
    "CAP-CFG-007": ("write:masterdata",),
    "CAP-CFG-008": ("read:configuration",),
    "CAP-CFG-009": ("write:masterdata",),
    "CAP-DSN-007": (),
    "CAP-DSN-008": (),
    "CAP-DSN-009": ("write:masterdata",),
    "CAP-RPT-001": (),
    "CAP-RPT-002": ("read:stock_history",),
    "CAP-RPT-003": ("read:production_consumption",),
    "CAP-RPT-005": ("read:metric_report",),
    "CAP-RPT-006": ("read:metric_report",),
    "CAP-RPT-007": ("read:metric_report",),
    "CAP-RPT-008": ("read:metric_report",),
    "CAP-RPT-009": ("read:metric_report",),
    "CAP-RPT-010": ("read:metric_report",),
    "CAP-RPT-011": ("read:metric_report",),
    "CAP-RPT-012": ("read:metric_report",),
    "CAP-RPT-013": ("read:metric_report",),
    "CAP-RPT-014": ("read:metric_report",),
    "CAP-RPT-016": ("read:metric_report",),
    "CAP-RPT-017": ("read:metric_report",),
    "CAP-RPT-018": ("read:metric_report",),
    "CAP-RPT-020": ("read:metric_report",),
    "CAP-RPT-021": ("read:metric_report",),
    "CAP-RPT-019": ("read:metric_report",),
    "CAP-RPT-015": ("read:stock_health",),
    "CAP-RPT-024": ("read:report_library",),
    "CAP-RPT-026": ("read:statement",),
    "CAP-RPT-027": ("write:statement",),
    "CAP-RPT-028": ("write:statement",),
    "CAP-RPT-025": ("write:report_library",),
    "CAP-RPT-023": ("read:report_design",),
    "CAP-RPT-022": ("read:material_profile",),
    "CAP-RPT-004": ("read:supply_projection",),
    "CAP-AUD-003": (),
    "CAP-AUD-004": (),

    "CAP-MD-012": ("write:masterdata",),
    "CAP-MD-013": ("write:masterdata",),
    "CAP-OUT-012": ("write:outbound",),
    "CAP-HU-009": ("write:masterdata",),
    "CAP-MD-008": ("write:masterdata",),
    "CAP-INV-015": ("write:rebuild_run",),
    "CAP-INV-016": ("write:stock_reserved",),
    # P0004.2-A inbound surface.
    "CAP-IN-005": ("read:inbound",),
    "CAP-IN-006": ("write:inbound_order",),
    "CAP-IN-007": ("write:receipt",),
    "CAP-IN-008": ("write:stock", "write:receipt"),
    "CAP-IN-009": ("read:inbound",),
    "CAP-IN-012": ("write:inbound", "write:receipt_variance"),
    "CAP-IN-013": ("read:inbound",),
    "CAP-IN-014": ("write:arrival_notice", "write:receipt"),
    "CAP-IN-015": ("read:inbound",),
    "CAP-IN-010": ("write:receipt_variance",),
    "CAP-IN-011": ("write:receipt_variance", "write:stock"),
    # P0004.2-B putaway/task surface.
    "CAP-PA-004": ("write:warehouse_task",),
    "CAP-PA-005": ("write:stock", "write:warehouse_task"),
    "CAP-PA-006": ("read:task",),
    "CAP-TASK-008": ("write:warehouse_task",),
    "CAP-TASK-009": ("write:warehouse_task",),
    "CAP-TASK-010": ("write:task_execution",),
    # P0004.2-C movement / transit surface.
    "CAP-MV-001": ("write:stock", "write:warehouse_task"),
    "CAP-MV-002": ("write:stock", "write:warehouse_task"),
    "CAP-MV-003": ("write:warehouse_task",),
    "CAP-TASK-004": ("write:task_execution",),
    "CAP-TASK-012": ("read:task",),
    "CAP-TASK-011": ("write:task_transit",),
    # P0004.2-D outbound surface.
    "CAP-OUT-001": ("write:outbound_order",),
    "CAP-OUT-002": ("write:outbound_allocation",),
    "CAP-OUT-003": ("write:stock_reserved",),
    "CAP-OUT-004": ("write:stock", "write:staging_binding", "write:warehouse_task", "write:putaway_demand"),
    "CAP-OUT-005": ("write:stock", "write:staging_binding"),
    "CAP-OUT-008": ("write:stock", "write:outbound_order", "write:putaway_demand"),
    "CAP-OUT-009": ("read:outbound",),
    # P0004.2-E counting surface.
    "CAP-CNT-001": ("write:count_plan", "write:stock_held"),
    "CAP-CNT-002": ("write:count_result",),
    "CAP-CNT-003": ("write:count_variance",),
    "CAP-CNT-009": ("write:count_adjustment",),
    "CAP-CNT-010": ("write:stock", "write:count_adjustment"),
    "CAP-CNT-011": ("write:count_plan", "write:stock_held"),
    "CAP-CNT-008": ("read:count",),
    "CAP-CNT-012": ("read:count",),
    "CAP-CNT-013": ("read:count",),
    "CAP-CNT-014": ("write:count_plan",),
    "CAP-CNT-015": ("write:count_plan",),
    # P0004.2-F reverse-logistics surface.
    "CAP-RET-001": ("write:return_order",),
    "CAP-RET-002": ("write:stock", "write:reverse_document"),
    "CAP-RET-003": ("write:stock", "write:return_receipt"),
    "CAP-RET-004": ("write:stock", "write:reverse_document"),
    "CAP-RET-005": ("write:stock",),
    "CAP-RET-006": ("read:return",),
    "CAP-IGW-001": ("write:integration",),
    "CAP-IGW-002": ("read:integration",),
    "CAP-IGW-003": ("write:integration",),
    "CAP-IGW-004": ("write:integration", "write:production", "write:arrival_notice"),
    "CAP-ALR-001": ("read:alert",),
    "CAP-ALR-002": ("write:alert",),
    "CAP-ALR-003": ("write:alert",),
    "CAP-ALR-004": ("write:alert",),
    "CAP-OPS-001": ("read:print_source",),
    "CAP-OPS-002": ("write:print_request",),
    "CAP-OPS-003": ("read:task_executor",),
    "CAP-RET-007": ("read:return",),
    "CAP-RET-008": ("write:return",),
    "CAP-RET-009": ("write:return", "write:reservation", "write:stock"),
    "CAP-RET-010": ("write:return", "write:stock"),
}


def verify_handler_consistency(registry: CapabilityRegistry, handlers: dict[str, Any]) -> list[str]:
    """Contracts must not promise effects their handler does not implement."""
    problems: list[str] = []
    for contract in registry.all():
        declared = set(contract.effects)
        actual = set(HANDLER_EFFECTS.get(contract.capability_id, ()))
        if declared != actual:
            problems.append(
                f"{contract.capability_id}: declared effects {sorted(declared)} != "
                f"handler effects {sorted(actual)}"
            )
        if contract.capability_id not in handlers:
            problems.append(f"{contract.capability_id}: no handler wired")
    for capability_id in handlers:
        if capability_id not in {c.capability_id for c in registry.all()}:
            problems.append(f"{capability_id}: handler without contract")
    return problems


@contextmanager
def _read_boundary(session: Session):
    """Isolate the handler from the gateway's own command and audit bookkeeping."""
    from sqlalchemy import event

    # Earlier operations on this transaction do not belong to the handler.
    session.flush()
    connection = session.connection()

    def guard(conn, clauseelement, multiparams, params, execution_options):
        if getattr(clauseelement, "is_dml", False) or getattr(clauseelement, "is_ddl", False):
            table = getattr(clauseelement, "table", None)
            if getattr(clauseelement, "is_insert", False) and getattr(table, "name", "") == "audit_event":
                return
            raise ContractError("只读能力不得修改业务数据或配置。")

    event.listen(connection, "before_execute", guard)
    try:
        yield
        # Catch pending ORM changes even when the handler never flushes.
        session.flush()
    finally:
        event.remove(connection, "before_execute", guard)


class CapabilityClient:
    """Invoke registered capabilities under explicit permissions and approvals."""

    def __init__(
        self,
        session: Session,
        *,
        granted: set[str] | None = None,
        context=None,
        caller: CallContext | None = None,
        registry: CapabilityRegistry | None = None,
        approval_verifier: ApprovalVerifier | None = None,
    ):
        from factoryflow.security import is_verified_context

        self.session = session
        if context is not None and granted is not None:
            # Mixing a verified context with a caller-supplied permission set makes
            # authority ambiguous: refuse instead of silently merging.
            raise PermissionError(
                "pass either a verified AuthorizationContext or granted=..., not both"
            )
        if context is not None:
            if not is_verified_context(context):
                raise PermissionError(
                    f"{type(context).__name__} is not a verified AuthorizationContext; "
                    "objects with a `permissions` attribute are not authority"
                )
            self.context = context
            # Verified path: authority comes from the trusted context only.
            self.granted = set(context.permissions)
            if caller is not None and caller.user_id != context.principal.principal_id:
                raise PermissionError(
                    "caller identity conflicts with the verified principal; "
                    "the verified principal is authoritative"
                )
        else:
            from factoryflow.config import Environment, settings

            if settings.environment is Environment.PRODUCTION:
                raise PermissionError(
                    "CapabilityClient(granted=...) is not a production authority; "
                    "pass a verified AuthorizationContext"
                )
            self.context = None
            self.granted = set(granted or ())
        self.registry = registry or build_registry()
        if self.context is not None:
            from factoryflow.security.authorization import DataScope

            data_scope = DataScope.from_context(self.context)
        else:
            data_scope = None
        self.handlers = make_handlers(
            session, scope=data_scope, context=self.context,
            principal=(self.context.principal.principal_id
                       if self.context is not None else None),
            permissions=(self.context.permissions if self.context is not None else None),
        )
        self.caller = caller or CallContext(
            user_id="anonymous", service_id="capability-client", session_id="local"
        )
        if self.context is not None:
            # Audit identity always derives from the verified context; a caller
            # record can never re-label who the request belongs to.
            self.caller = CallContext(
                user_id=self.context.principal.principal_id,
                service_id=str(self.context.principal.principal_type),
                session_id=self.context.session_id,
            )
        # No verifier configured → high-risk capabilities are not callable.
        self.approval_verifier = approval_verifier or RejectingVerifier()
        self.audit_trail: list[dict[str, Any]] = []
        #: Approval granted for the last high-risk call, consumed on commit.
        self._pending_approval = None

    def check_admission(self, capability_id: str) -> None:
        """Admission decision for this client instance.

        Production always uses the formal allowlist. The test assembly in
        `factoryflow.testing` subclasses this to widen the decision for a single
        instance; no constructor flag can do it.
        """
        from factoryflow.security import require_admission

        require_admission(capability_id)

    def _audit_refusal(self, capability_id: str, refusal: Exception) -> None:
        from factoryflow.security import audit_refusal_separately

        principal_id = (
            self.context.principal.principal_id if self.context else self.caller.user_id
        )
        principal_type = (
            str(self.context.principal.principal_type) if self.context else None
        )
        audit_refusal_separately(
            principal_id=principal_id,
            principal_type=principal_type,
            action=f"{capability_id}.refused",
            entity="capability",
            reason=getattr(refusal, "code", type(refusal).__name__),
            correlation_id=self.context.correlation_id if self.context else None,
        )

    def _audit_subject(self) -> dict[str, Any]:
        """One subject wording for refusals, errors and successes alike.

        The identified subject is the verified principal whenever a context is
        present. The legacy path keeps its historical three-key shape (with no
        "verified" marker) so existing audit consumers are not rewritten; the
        marker appears exactly when a verified context backs the call.
        """
        subject: dict[str, Any] = self.caller.as_dict()
        if self.context is not None:
            subject["verified"] = True
            subject["delegation"] = (
                {
                    "agent_id": self.context.delegation.agent_id,
                    "delegator_id": self.context.delegation.delegator_id,
                }
                if self.context.delegation
                else None
            )
        return subject

    def _check_scope(self, payload: dict[str, Any]) -> None:
        """W2 pre-check: the request may only *narrow* the verified scope.

        This is a pre-handler guard, not object authorisation: W3 adds per-object
        ownership, result filtering and cross-object rules.
        """
        if self.context is None:
            return
        warehouse = payload.get("warehouse_id")
        if warehouse is not None:
            self.context.narrow_warehouses({int(warehouse)})
        owner = payload.get("owner_id")
        if owner is not None:
            self.context.narrow_owners({int(owner)})

    # -- discovery ---------------------------------------------------------
    def discover(self, *, side_effect: SideEffect | None = None) -> list[dict[str, Any]]:
        items = (
            self.registry.by_side_effect(side_effect)
            if side_effect is not None
            else self.registry.all()
        )
        return [c.to_manifest() for c in items]

    def describe(self, capability_id: str) -> dict[str, Any]:
        return self.registry.get(capability_id).to_manifest()

    # -- invocation --------------------------------------------------------
    def invoke(
        self,
        capability_id: str,
        payload: dict[str, Any],
        *,
        approval: ApprovalToken | None = None,
    ) -> dict[str, Any]:
        contract = self.registry.get(capability_id)
        if self.context is not None:
            # Trusted path: a capability without an admission decision is refused
            # before validation, approval or any handler side effect (W4-0). The
            # legacy path keeps the pre-existing behaviour for internal regression.
            from factoryflow.security import CapabilityNotAdmitted

            try:
                self.check_admission(capability_id)
            except CapabilityNotAdmitted as refusal:
                self._audit_refusal(capability_id, refusal)
                raise
        validate_input(contract, payload)
        authorise(contract, self.granted)
        try:
            self._check_scope(payload)
        except SecurityError as refusal:
            self._audit_refusal(capability_id, refusal)
            raise

        grant = None
        if capability_id == "CAP-RES-015":
            from factoryflow.services.strategy_review import require_approval
            if require_approval(self.session, self.context, payload, approval):
                grant = self._require_approval(contract, payload, approval)
        elif contract.side_effect_level == SideEffect.HIGH_RISK:
            # A payload asking to be "authorized_by" someone is only a claim.
            grant = self._require_approval(contract, payload, approval)

        handler = self.handlers.get(capability_id)
        if handler is None:
            raise ContractError(
                f"{capability_id}: contract declared but no implementation is wired"
            )

        call_payload = dict(payload)
        if grant is not None:
            # The handler receives the *verified object*, not a claim. Handlers
            # that need real authority (e.g. accepting an over-receipt) check
            # `covers()` on it; a payload string is never treated as proof.
            call_payload["_approval_grant"] = grant
            # The verified approver replaces whatever the caller claimed.
            call_payload["authorized_by"] = grant.approver
            call_payload.setdefault("approved_run_id", grant.scope.get("run_id"))
            call_payload.setdefault("approved_digest", grant.scope.get("digest"))
            call_payload["approved_mismatch_count"] = grant.scope.get("mismatch_count")

        try:
            from factoryflow.capabilities.business_reasons import resolve

            reason = resolve(self.session, self.context, contract, call_payload)
            if reason is not None:
                del call_payload["business_reason"]
            if contract.side_effect_level == SideEffect.READ and self.context is not None:
                with _read_boundary(self.session):
                    result = handler(call_payload)
            else:
                result = handler(call_payload)
            if reason is not None:
                result = {**result, "business_reason": reason}
            validate_output(contract, result)
        except SecurityError as refusal:
            # Object authorisation refused inside the handler: same evidence.
            self._audit_refusal(capability_id, refusal)
            raise
        except Exception:
            # Record the attempt so an approval is never consumed invisibly.
            self.audit_trail.append(
                {
                    "capability_id": capability_id,
                    "side_effect_level": str(contract.side_effect_level),
                    "caller": self._audit_subject(),
                    "approval_grant": grant.grant_id if grant else None,
                    "approver": grant.approver if grant else None,
                    "outcome": "error",
                    "audit_events": list(contract.audit_events),
                }
            )
            raise

        failed_business_outcome = str(result.get("outcome", "ok")) != "ok"
        # The approval is NOT consumed here: consumption must follow the actual
        # database COMMIT (§4). The caller calls `finalise_approval()` after a
        # successful commit; a rollback or a failed commit leaves the grant
        # usable and, crucially, leaves no "consumed but not applied" state.
        if grant is not None and not failed_business_outcome:
            self._pending_approval = grant

        self.audit_trail.append(
            {
                "capability_id": capability_id,
                "side_effect_level": str(contract.side_effect_level),
                "caller": self._audit_subject(),
                "approval_grant": grant.grant_id if grant else None,
                "approver": grant.approver if grant else None,
                "outcome": "aborted" if failed_business_outcome else "ok",
                "audit_events": list(contract.audit_events),
            }
        )
        return result

    def _require_approval(
        self, contract: CapabilityContract, payload: dict[str, Any], approval: ApprovalToken | None
    ):
        if approval is None:
            raise ApprovalError(
                f"{contract.capability_id} is high risk: a server-side approval token is required"
            )
        grant = self._verify_approval(approval)
        if contract.capability_id == "CAP-IN-012" and self.context is not None:
            from factoryflow.security.authorization import DataScope
            from factoryflow.services.receipt_settlement import authorize

            authorize(self.session, payload["receipt_id"], DataScope.from_context(self.context))
        # The request's scope is whatever the caller actually asked for: every
        # payload field, plus the historical rebuild aliases so an existing
        # grant keeps working. A grant may only constrain fields that appear
        # here, so an approval for one variance cannot authorise another.
        from factoryflow.approvals.subject import resolve_approval_scope

        # The subject is resolved from the payload *and the persisted business facts*
        # by one shared resolver, used here and by the approval API (P0005.1 rework).
        scope = resolve_approval_scope(
            self.session, capability_id=contract.capability_id, payload=dict(payload)
        )
        # A high-risk capability must bind the subject of its approval: a grant
        # with an empty (or partial) scope would authorise "some" call rather
        # than this one, so it is refused outright.
        for field in contract.approval_scope_fields:
            wanted = scope.get(field)
            if wanted is None:
                raise ApprovalError(
                    f"{contract.capability_id}: approval must bind {field!r}, "
                    "but the request does not carry it"
                )
            if grant.scope.get(field) != wanted:
                raise ApprovalError(
                    f"{contract.capability_id}: approval must bind {field}={wanted!r}; "
                    f"grant binds {grant.scope.get(field)!r}"
                )

        # The grant must cover this exact capability and these exact facts.
        expected_scope = {k: v for k, v in grant.scope.items() if v is not None}
        if expected_scope:
            for key, expected in expected_scope.items():
                if scope.get(key) != expected:
                    raise ApprovalError(
                        f"approval does not cover {key}: granted {expected!r}, "
                        f"request {scope.get(key)!r}"
                    )
        if not grant.covers(contract.capability_id, expected_scope):
            raise ApprovalError("approval grant does not cover this capability")
        # Consumption happens *after* the handler commits (see invoke), so a
        # failed execution does not burn the approval without a trace.
        return grant

    def _verify_approval(self, approval):
        """Verify the token as *this* caller: a grant issued to another principal fails."""
        executor = self.context.principal.principal_id if self.context else None
        verifier = self.approval_verifier
        try:
            return verifier.verify(approval, executor=executor)
        except TypeError:
            # Verifiers that predate executor binding (test doubles) keep working.
            return verifier.verify(approval)

    def finalise_approval(self) -> str | None:
        """Consume the pending high-risk approval — call this AFTER `commit()`.

        Returns the consumed grant id, or None when there was nothing pending.
        If the transaction was rolled back or the commit raised, call this
        without committing and the approval stays usable.
        """
        grant = self._pending_approval
        if grant is None:
            return None
        if hasattr(self.approval_verifier, "consume"):
            executor = self.context.principal.principal_id if self.context else None
            try:
                self.approval_verifier.consume(grant, executor=executor)
            except TypeError:
                self.approval_verifier.consume(grant)
        self._pending_approval = None
        return grant.grant_id

    def abandon_approval(self) -> None:
        """Drop the pending approval without consuming it (rollback path)."""
        self._pending_approval = None

    def invoke_read_only(self, capability_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Refuse anything above READ — the default surface for an AI caller."""
        contract = self.registry.get(capability_id)
        if contract.side_effect_level != SideEffect.READ:
            raise ContractError(
                f"{capability_id}: {contract.side_effect_level} capability refused on the "
                "read-only surface"
            )
        return self.invoke(capability_id, payload)

    def requires_confirmation(self, capability_id: str) -> bool:
        return self.registry.get(capability_id).side_effect_level == SideEffect.HIGH_RISK

    def completion_of(self, capability_id: str) -> Completion:
        return self.registry.get(capability_id).completion_semantics


@contextmanager
def capability_client(
    session: Session,
    *,
    granted: set[str],
    caller: CallContext | None = None,
    approval_verifier: ApprovalVerifier | None = None,
) -> Iterator[CapabilityClient]:
    yield CapabilityClient(
        session, granted=granted, caller=caller, approval_verifier=approval_verifier
    )
