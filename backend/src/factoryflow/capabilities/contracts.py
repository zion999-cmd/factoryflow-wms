"""Concrete capability contracts for the P0004.1 capability surface.

Only capabilities that are really implemented in this phase are declared here
(P0004.1 §6.4: "为本阶段已经实现的主数据及库存查询/受控操作提供实际契约").
Declaring a contract for something unimplemented would be exactly the kind of
false completion signal the proposal forbids (§八).

Help documents live under `docs/help/` and are linked by `documentation_ref`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from factoryflow.capabilities import (
    CapabilityContract,
    CapabilityRegistry,
    Completion,
    SideEffect,
)
from factoryflow.domain.masterdata import ZONE_KINDS
from factoryflow.services import hu_service, inventory_service, masterdata_service

# ------------------------------------------------------------------ schemas
_LOCATION_ID = {"type": "integer", "minimum": 1}
_IDENTITY_ID = {"type": "integer", "minimum": 1}
_QTY = {"type": "string", "pattern": r"^-?\d+(\.\d+)?$"}


def _product_stock_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["product_id"],
        "additionalProperties": False,
        "properties": {"product_id": _IDENTITY_ID, "owner_id": _IDENTITY_ID},
    }


def _stock_rows_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "required": ["rows"],
        "properties": {"rows": {"type": "array"}},
    }


# ------------------------------------------------------------------ registry
def build_registry(session_factory=None) -> CapabilityRegistry:
    """Build the registry of contracts that exist in this phase."""
    registry = CapabilityRegistry()

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-001",
            name="Query product stock",
            description=(
                "Return the on-hand/reserved/held quantities of one product, split by "
                "location and inventory identity. Read-only; never mutates stock."
            ),
            input_schema=_product_stock_schema(),
            output_schema=_stock_rows_schema(),
            preconditions=("product exists",),
            permissions=("stock.read",),
            effects=("read:stock",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-md-001-query-product-stock.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-014",
            name="Query available quantity",
            description=(
                "Compute allocatable quantity for one (location, identity) pair using "
                "the quality gate, the zone gate and the raw-availability subtraction. "
                "Returns the reason when a gate zeroes the result."
            ),
            input_schema={
                "type": "object",
                "required": ["location_id", "identity_id"],
                "additionalProperties": False,
                "properties": {
                    "location_id": _LOCATION_ID,
                    "identity_id": _IDENTITY_ID,
                    "protected_free": _QTY,
                },
            },
            output_schema={
                "type": "object",
                "required": ["on_hand", "reserved", "held", "allocatable"],
                "properties": {
                    "on_hand": _QTY,
                    "reserved": _QTY,
                    "held": _QTY,
                    "protected_free": _QTY,
                    "allocatable": _QTY,
                    "reason": {"type": "string"},
                },
            },
            preconditions=("balance row exists or returns zero",),
            permissions=("stock.read",),
            effects=("read:stock",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("DATA_INTEGRITY_ERROR", "VALIDATION_ERROR"),
            audit_events=(),
            documentation_ref="help/capabilities/cap-inv-014-query-available.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-HU-007",
            name="Query HU contents",
            description=(
                "Return what a handling unit currently carries, derived from the stock "
                "ledger. Optionally includes nested HUs. Read-only."
            ),
            input_schema={
                "type": "object",
                "required": ["hu_code"],
                "additionalProperties": False,
                "properties": {
                    "hu_code": {"type": "string"},
                    "include_nested": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["items"],
                "properties": {"items": {"type": "array"}},
            },
            preconditions=("HU exists",),
            permissions=("stock.read",),
            effects=("read:stock",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-hu-007-query-hu-contents.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-008",
            name="Create inventory zone",
            description=(
                "Create a zone inside a warehouse. The zone kind determines whether its "
                "stock may be promised to orders. Writes master data only; no stock effect."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id", "code", "name", "kind"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": _LOCATION_ID,
                    "code": {"type": "string"},
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": list(ZONE_KINDS)},
                },
            },
            output_schema={
                "type": "object",
                "required": ["zone_id", "promisable"],
                "properties": {
                    "zone_id": {"type": "integer"},
                    "promisable": {"type": "boolean"},
                },
            },
            preconditions=("warehouse exists", "zone code unique within warehouse"),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.DRAFT,
            idempotency="rejected on duplicate (code, warehouse)",
            completion_semantics=Completion.SYNC,
            error_codes=("CONFLICT", "VALIDATION_ERROR"),
            audit_events=("masterdata.zone_created",),
            documentation_ref="help/capabilities/cap-md-008-create-zone.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-015",
            name="Rebuild reserved (dry run)",
            description=(
                "Recompute reserved quantities from open reservations and report every "
                "difference. Dry run only: it never writes balances, so it is safe for "
                "agents to call before requesting an authorised apply."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {"warehouse_id": _LOCATION_ID, "threshold": {"type": "integer"}},
            },
            output_schema={
                "type": "object",
                "required": ["mode", "mismatch_count", "outcome"],
                "properties": {
                    "run_id": {"type": "string"},
                    "mode": {"type": "string", "enum": ["dry_run"]},
                    "keys_checked": {"type": "integer"},
                    "mismatch_count": {"type": "integer"},
                    "outcome": {"type": "string"},
                    "snapshot_digest": {"type": "string"},
                },
            },
            preconditions=("reservation records are consistent",),
            permissions=("stock.read", "stock.reconcile"),
            effects=("write:rebuild_run",),
            side_effect_level=SideEffect.DRAFT,
            idempotency="idempotent (same snapshot → same report)",
            completion_semantics=Completion.SYNC,
            error_codes=("DATA_INTEGRITY_ERROR", "VALIDATION_ERROR"),
            audit_events=("stock.reservation_rebuild",),
            documentation_ref="help/capabilities/cap-inv-015-rebuild-reserved-dry-run.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-016",
            name="Rebuild reserved (authorised apply)",
            description=(
                "Apply the reserved recomputation. Requires an approver, a reason and an "
                "approval count that matches the observed mismatch count from the dry run. "
                "High risk: only an authorised human/service principal may call it."
            ),
            input_schema={
                "type": "object",
                "required": [
                    "approved_run_id",
                    "approved_digest",
                    "approved_mismatch_count",
                    "reason",
                ],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": _LOCATION_ID,
                    "threshold": {"type": "integer"},
                    "reason": {"type": "string"},
                    # Bound to the reviewed dry run (P0004.1.1 §二).
                    "approved_run_id": {"type": "string", "minLength": 8},
                    "approved_digest": {"type": "string", "minLength": 32},
                    "approved_mismatch_count": {"type": "integer", "minimum": 0},
                    # Filled server-side from the verified approval grant; a
                    # caller-supplied value is ignored (never trusted).
                    "authorized_by": {"type": "string"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["mode", "keys_changed", "outcome"],
                "properties": {
                    "run_id": {"type": "string"},
                    "mode": {"type": "string", "enum": ["apply"]},
                    "keys_changed": {"type": "integer"},
                    "outcome": {"type": "string"},
                },
            },
            preconditions=("a dry run with the same snapshot has been reviewed",),
            permissions=("stock.reconcile", "stock.reconcile.apply"),
            effects=("write:stock_reserved",),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="idempotent (per-key absolute assignment)",
            completion_semantics=Completion.SYNC,
            error_codes=("DATA_INTEGRITY_ERROR", "VALIDATION_ERROR"),
            audit_events=("stock.reservation_rebuild",),
            documentation_ref="help/capabilities/cap-inv-016-rebuild-reserved-apply.md",
        )
    )

    return registry


# ------------------------------------------------------------------ handlers
def make_handlers(session: Session) -> dict[str, callable]:
    """Deterministic handlers used by the test client (no LLM involved)."""

    def query_product_stock(payload: dict) -> dict:
        return {"rows": inventory_service.stock_by_product(session, product_id=payload["product_id"])}

    def query_available(payload: dict) -> dict:
        result = inventory_service.available(
            session,
            location_id=payload["location_id"],
            identity_id=payload["identity_id"],
            protected_free=(
                Decimal(payload["protected_free"]) if payload.get("protected_free") else None
            ),
        )
        return {
            "on_hand": str(result.on_hand),
            "reserved": str(result.reserved),
            "held": str(result.held),
            "protected_free": str(result.protected_free),
            "allocatable": str(result.allocatable),
            **({"reason": result.reason} if result.reason else {}),
        }

    def query_hu_contents(payload: dict) -> dict:
        from sqlalchemy import select

        from factoryflow.domain.hu import HandlingUnit

        hu = session.execute(
            select(HandlingUnit).where(HandlingUnit.code == payload["hu_code"])
        ).scalar_one_or_none()
        if hu is None:
            raise ValueError(f"unknown HU {payload['hu_code']!r}")
        return {
            "items": hu_service.contents(
                session, hu, include_nested=bool(payload.get("include_nested"))
            )
        }

    def create_zone(payload: dict) -> dict:
        zone = masterdata_service.create_zone(
            session,
            warehouse_id=payload["warehouse_id"],
            code=payload["code"],
            name=payload["name"],
            kind=payload["kind"],
        )
        return {"zone_id": zone.id, "promisable": zone.promisable}

    def rebuild_dry(payload: dict) -> dict:
        from factoryflow.services import reservation_service

        warehouse_id = payload.get("warehouse_id")
        if warehouse_id is None:
            raise ValueError("warehouse_id is required for a rebuild dry run")
        report = reservation_service.rebuild_reserved(
            session, mode="dry_run", warehouse_id=warehouse_id,
            threshold=payload.get("threshold", 0),
        )
        # Persist the run so a later apply can be bound to it (§3).
        reservation_service.record_run(
            session, report, warehouse_id=payload.get("warehouse_id")
        )
        session.flush()
        return report.as_dict()

    def rebuild_apply(payload: dict) -> dict:
        from factoryflow.services import reservation_service

        report = reservation_service.rebuild_reserved(
            session,
            mode="apply",
            warehouse_id=payload.get("warehouse_id"),
            threshold=payload.get("threshold", 0),
            # ``authorized_by`` is injected by CapabilityClient from the verified
            # grant; the payload value (if any) was never trusted.
            authorized_by=payload.get("authorized_by") or "unverified",
            reason=payload["reason"],
            approved_mismatch_count=payload["approved_mismatch_count"],
            approved_run_id=payload["approved_run_id"],
            approved_digest=payload["approved_digest"],
        )
        if report.outcome != "aborted":
            reservation_service.record_run(
                session,
                report,
                warehouse_id=payload.get("warehouse_id"),
                authorized_by=payload.get("authorized_by"),
                approved_mismatch_count=payload["approved_mismatch_count"],
                approved_run_id=payload["approved_run_id"],
            )
        session.flush()
        return report.as_dict()

    return {
        "CAP-MD-001": query_product_stock,
        "CAP-INV-014": query_available,
        "CAP-HU-007": query_hu_contents,
        "CAP-MD-008": create_zone,
        "CAP-INV-015": rebuild_dry,
        "CAP-INV-016": rebuild_apply,
    }
