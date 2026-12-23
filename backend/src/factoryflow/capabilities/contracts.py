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

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.capabilities import (
    CapabilityContract,
    CapabilityRegistry,
    Completion,
    SideEffect,
)
from factoryflow.domain.masterdata import ZONE_KINDS
from factoryflow.errors import ValidationError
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


_RECEIPT_ID = {"type": "integer", "minimum": 1}
_QTY_STR = {"type": "string", "pattern": r"^\d+(\.\d+)?$"}


def _inbound_order_lines_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "items": {
            "type": "object",
            "required": ["product_id", "expected_qty"],
            "additionalProperties": False,
            "properties": {
                "product_id": _IDENTITY_ID,
                "expected_qty": _QTY_STR,
                "uom": {"type": "string", "minLength": 1, "maxLength": 16},
                "min_remaining_days": {"type": "integer", "minimum": 0, "maximum": 36500},
                "lot_code": {"type": "string", "maxLength": 64},
                "line_no": {"type": "integer", "minimum": 1},
            },
        },
    }


def _receipt_query_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "receipt_id": _RECEIPT_ID,
            "inbound_order_id": _RECEIPT_ID,
            "warehouse_id": _LOCATION_ID,
        },
    }


def _variance_query_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {"receipt_id": _RECEIPT_ID, "variance_id": _RECEIPT_ID},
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
            capability_id="CAP-HU-008",
            name="Maintain HU types",
            description=(
                "Create, list, enable and disable handling-unit types: capacity, allowed "
                "nesting, allowed carrier types and the exclusive mixing policy."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create", "list", "update", "disable", "enable"]},
                    "code": {"type": "string", "maxLength": 32},
                    "name": {"type": "string", "maxLength": 120},
                    "mixing_policy": {"type": "string",
                                      "enum": ["SINGLE_IDENTITY", "SINGLE_PRODUCT",
                                               "MIXED_PRODUCT"]},
                    "max_weight_kg": {"type": "string"},
                    "capacity_l": {"type": "string"},
                    "can_hold": {"type": "array", "items": {"type": "string"}},
                    # Digest of the caller's impact preview (P0007 review §1).
                    "impact_digest": {"type": "string", "maxLength": 128},
                    "allowed_carrier_types": {"type": "array",
                                              "items": {"type": "string"}},
                    "tare_weight_kg": {"type": "string"},
                    "max_bearing_weight_kg": {"type": "string"},
                    "length_cm": {"type": "string"},
                    "width_cm": {"type": "string"},
                    "height_cm": {"type": "string"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "hu_type": {"type": "object"},
                               "hu_types": {"type": "array"}},
            },
            preconditions=("the caller holds hu.write",),
            permissions=("hu.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by type code (create is unique)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("hu_type.created", "hu_type.status_changed"),
            documentation_ref="help/capabilities/cap-hu-008-hu-types.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-HU-009",
            name="Carrier lifecycle",
            description=(
                "Register a physical carrier, bind or unbind it to a handling unit, retire "
                "it, and list carriers. One carrier carries one HU at a time and becomes "
                "reusable once released."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["register", "bind", "unbind", "retire", "recover",
                                        "list", "update"]},
                    "carrier_code": {"type": "string", "maxLength": 64},
                    "carrier_type": {"type": "string", "maxLength": 16},
                    "owner_id": {"type": "integer"},
                    "model": {"type": "string", "maxLength": 64},
                    "tare_weight_kg": {"type": "string"},
                    "max_weight_kg": {"type": "string"},
                    "max_capacity_l": {"type": "string"},
                    "max_bearing_weight_kg": {"type": "string"},
                    "hu_code": {"type": "string", "maxLength": 64},
                    "reason": {"type": "string", "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "carrier": {"type": "object"},
                               "carriers": {"type": "array"}},
            },
            preconditions=("the HU and carrier are inside the caller's scope",),
            permissions=("carrier.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by carrier code (register is unique)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("carrier.registered", "carrier.bound", "carrier.unbound",
                          "carrier.retired", "carrier.recovered"),
            documentation_ref="help/capabilities/cap-hu-009-carrier.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-009",
            name="Packaging specs and package conversion",
            description=(
                "Maintain packaging specs (1 code = N units) and convert a package count "
                "into the product's base unit. Stock still posts in the base unit."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create", "list", "retire", "enable", "convert"]},
                    "product_id": {"type": "integer"},
                    "code": {"type": "string", "maxLength": 32},
                    "qty_per": {"type": "string"},
                    "uom": {"type": "string", "maxLength": 16},
                    "packages": {"type": "string"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "spec": {"type": "object"},
                               "specs": {"type": "array"},
                               "amount": {"type": "string"},
                               "uom": {"type": "string"}},
            },
            preconditions=("the packaging spec converts exactly into the base unit",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (product, code)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("packaging_spec.created", "packaging_spec.retired",
                          "packaging_spec.converted"),
            documentation_ref="help/capabilities/cap-md-009-packaging.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-010",
            name="UoM conversion maintenance",
            description=(
                "Maintain exact unit-of-measure conversions. Approximate conversions are "
                "refused because stock may never be posted with a rounded quantity."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string", "enum": ["create", "list"]},
                    "from_uom": {"type": "string", "maxLength": 16},
                    "to_uom": {"type": "string", "maxLength": 16},
                    "factor": {"type": "string"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "conversion": {"type": "object"},
                               "conversions": {"type": "array"}},
            },
            preconditions=("the factor is positive and exact",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (from_uom, to_uom)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("uom_conversion.created",),
            documentation_ref="help/capabilities/cap-md-010-uom-conversion.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-011",
            name="Batch and serial master data",
            description=(
                "Register lots (batch-tracked products) and serial numbers "
                "(serial-controlled products), and list lots. Historical references stay "
                "resolvable; nothing is deleted."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create_lot", "create_serial", "list_lots"]},
                    "product_id": {"type": "integer"},
                    "code": {"type": "string", "maxLength": 64},
                    "serial_no": {"type": "string", "maxLength": 64},
                    "expiry_date": {"type": "string"},
                    "manufactured_on": {"type": "string"},
                    "supplier_lot": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "lot": {"type": "object"},
                               "serial": {"type": "object"},
                               "lots": {"type": "array"}},
            },
            preconditions=("the product is batch or serial tracked as required",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (product, code) / (product, serial)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("lot.created", "serial.created"),
            documentation_ref="help/capabilities/cap-md-011-lot-serial.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-012",
            name="Packing unit lifecycle",
            description=(
                "Pack into an HU, seal, reopen, unpack, repack into another container, "
                "link to a shipment and cancel before shipment. Stock moves only through "
                "the existing HU posting, so quantities are conserved."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "if": {"properties": {"action": {"enum": ["pack_staged", "unpack_staged"]}}},
                "then": {"required": ["code", "order_id", "binding_id", "qty", "command_ref"]},
                "properties": {
                    "order_id": {"type": "integer", "minimum": 1},
                    "binding_id": {"type": "integer", "minimum": 1},
                    "qty": {"type": "string", "pattern": "^[0-9]{1,16}([.][0-9]{1,4})?$"},
                    "action": {"type": "string",
                               "enum": ["open", "seal", "reopen", "unpack", "repack",
                                        "pack_staged", "unpack_staged",
                                        "create_repack_task", "confirm_repack_task",
                                        "cancel_repack_task",
                                        "link_shipment", "cancel", "describe"]},
                    "code": {"type": "string", "maxLength": 64},
                    "hu_id": {"type": "integer"},
                    "target_hu_id": {"type": "integer"},
                    "new_code": {"type": "string", "maxLength": 64},
                    "hu_type": {"type": "string", "maxLength": 16},
                    "shipment_id": {"type": "integer"},
                    "packaging_spec_id": {"type": "integer"},
                    "packages": {"type": "string"},
                    "reason": {"type": "string", "maxLength": 500},
                    "command_ref": {"type": "string", "maxLength": 64},
                    "task_id": {"type": "integer"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "unit": {"type": "object"},
                               "content": {"type": "string"},
                               "moved": {"type": "string"},
                               "replacement": {"type": "object"}},
            },
            preconditions=("the packing unit is bound to an HU in the caller's scope",),
            permissions=("outbound.write",),
            effects=("write:outbound",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by packing unit code and state, staged transitions by command_ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("packing_unit.opened", "packing_unit.sealed",
                          "packing_unit.reopened", "packing_unit.unpacked",
                          "packing_unit.repacked", "packing_unit.linked",
                          "packing_unit.cancelled", "packing_unit.pack_staged", "packing_unit.unpack_staged",
                          "packing_unit.repack_task_created",
                          "packing_unit.repack_task_confirmed",
                          "packing_unit.repack_task_cancelled"),
            documentation_ref="help/capabilities/cap-out-012-packing-unit.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-012",
            name="Warehouse structure maintenance",
            description=(
                "Maintain the physical hierarchy - site, warehouse, zone, location and "
                "location type - and retire rows without deleting the history that "
                "references them."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "entity"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create", "list", "update", "disable", "enable"]},
                    "entity": {"type": "string",
                               "enum": ["site", "warehouse", "zone", "location",
                                        "location_type", "owner", "uom"]},
                    "code": {"type": "string", "maxLength": 64},
                    # Stable addressing: `id` wins, otherwise code + warehouse_id.
                    "id": {"type": "integer", "minimum": 1},
                    "name": {"type": "string", "maxLength": 128},
                    "timezone": {"type": "string", "maxLength": 64},
                    "site_id": {"type": "integer"},
                    "warehouse_id": {"type": "integer"},
                    "zone_id": {"type": "integer"},
                    "location_type_id": {"type": "integer"},
                    "kind": {"type": "string", "maxLength": 16},
                    "access": {"type": "string", "maxLength": 16},
                    "mixing": {"type": "string", "maxLength": 16},
                    "capacity": {"type": "string"},
                    "capacity_uom": {"type": "string", "maxLength": 16},
                    "max_weight": {"type": "string"},
                    "pick_sequence": {"type": "integer"},
                    "allocatable": {"type": "boolean"},
                    "decimals_allowed": {"type": "boolean"},
                    # Digest of the caller's impact preview; required for behaviour-carrying
                    # and physical fields (P0007 review §1).
                    "impact_digest": {"type": "string", "maxLength": 128},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action", "entity"],
                "properties": {"action": {"type": "string"},
                               "entity": {"type": "string"},
                               "id": {"type": "integer"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the parent entity exists and the caller may write master data",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by code within parent",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("masterdata.created", "masterdata.disabled"),
            documentation_ref="help/capabilities/cap-md-012-warehouse-structure.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-013",
            name="Product master data",
            description=(
                "Maintain products (stock keeping units) with their base unit and tracking "
                "flags, and retire them without breaking the identities that reference them."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create", "list", "update", "disable", "set_flags"]},
                    "sku": {"type": "string", "maxLength": 64},
                    "product_id": {"type": "integer"},
                    "name": {"type": "string", "maxLength": 128},
                    "uom": {"type": "string", "maxLength": 16},
                    "owner_id": {"type": "integer"},
                    "batch_tracked": {"type": "boolean"},
                    "serial_controlled": {"type": "boolean"},
                    "decimals_allowed": {"type": "boolean"},
                    "category": {"type": "string", "maxLength": 64},
                    "inspection_required": {"type": "boolean"},
                    # Physical facts: placement rules refuse a load whose weight is unknown
                    # when the destination declares a limit, so a product must be able to
                    # state them.
                    "unit_net_weight_kg": {"type": ["string", "number", "null"]},
                    "unit_volume_l": {"type": ["string", "number", "null"]},
                    "impact_digest": {"type": "string", "maxLength": 128},
                    "expected_version": {"type": "integer", "minimum": 1},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "product": {"type": "object"},
                               "products": {"type": "array"}},
            },
            preconditions=("the base unit exists and the caller may write master data",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by sku",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("product.created", "product.flags_changed",
                          "product.disabled"),
            documentation_ref="help/capabilities/cap-md-013-product.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-008",
            name="Warehouse resource hierarchy and physical attributes",
            description=(
                "Maintain aisles, racks, location levels, workstation mapping and the "
                "physical limits of a location (mode, dimensions, capacity, weight, "
                "restrictions). Missing measurements stay unknown, never zero."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create_aisle", "create_rack",
                                        "place_location", "set_physical",
                                        "add_restriction", "create_workstation",
                                        "set_active", "list"]},
                    "warehouse_id": {"type": "integer"},
                    "aisle_id": {"type": "integer"},
                    "rack_id": {"type": "integer"},
                    "location_id": {"type": "integer"},
                    "level_no": {"type": "integer"},
                    "levels": {"type": "integer"},
                    "code": {"type": "string", "maxLength": 64},
                    "name": {"type": "string", "maxLength": 120},
                    "kind": {"type": "string", "maxLength": 24},
                    "entity": {"type": "string",
                               "enum": ["aisle", "rack", "workstation"]},
                    "active": {"type": "boolean"},
                    "storage_mode": {"type": "string",
                                     "enum": ["fixed", "random", "mixed"]},
                    "capacity": {"type": "string"},
                    "capacity_uom": {"type": "string", "maxLength": 16},
                    "max_weight": {"type": "string"},
                    "max_volume_l": {"type": "string"},
                    "length_cm": {"type": "string"},
                    "width_cm": {"type": "string"},
                    "height_cm": {"type": "string"},
                    "restriction_kind": {"type": "string",
                                         "enum": ["product", "product_category",
                                                  "hu_type", "owner"]},
                    "ref_code": {"type": "string", "maxLength": 64},
                    "location_ids": {"type": "array", "items": {"type": "integer"}},
                    # Digest and version of the caller's physical-impact preview (P0007 §1).
                    "impact_digest": {"type": "string", "maxLength": 128},
                    "expected_version": {"type": "integer", "minimum": 1},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "id": {"type": "integer"},
                               "code": {"type": "string"},
                               "location": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the parent resource exists in the caller's warehouse scope",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by code within parent",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("resource.created", "resource.configured",
                          "resource.disabled", "resource.restriction_added"),
            documentation_ref="help/capabilities/cap-res-008-resources.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-009",
            name="Location availability and legal storage candidates",
            description=(
                "Read-only: what a location holds, whether a load fits there (with the "
                "reasons it does not), and which locations are legal candidates. "
                "Recommendations never change stock."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["availability", "evaluate", "candidates"]},
                    "location_id": {"type": "integer"},
                    "warehouse_id": {"type": "integer"},
                    "hu_code": {"type": "string", "maxLength": 64},
                    "product_id": {"type": "integer"},
                    "qty": {"type": "string"},
                    "uom": {"type": "string", "maxLength": 16},
                    "owner_id": {"type": "integer"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "location": {"type": "object"},
                               "verdict": {"type": "object"},
                               "candidates": {"type": "array"},
                               "hu": {"type": "object"}},
            },
            preconditions=("the location exists inside the caller's warehouse scope",),
            permissions=("stock.read",),
            effects=(),
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-res-009-availability.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-010",
            name="Physical stacking configuration and occupancy",
            description=(
                "Configure stacks and positions, record which HU stands where, and release "
                "the position when it leaves. Stacking is physical; it is not HU nesting."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create_stack", "set_position", "place",
                                        "release", "positions", "set_hu_physical"]},
                    "location_id": {"type": "integer"},
                    "stack_id": {"type": "integer"},
                    "code": {"type": "string", "maxLength": 64},
                    "max_layers": {"type": "integer"},
                    "max_total_weight": {"type": "string"},
                    "allowed_hu_types": {"type": "array",
                                         "items": {"type": "string"}},
                    "layer_no": {"type": "integer"},
                    "position_no": {"type": "integer"},
                    "weight_limit": {"type": "string"},
                    "hu_code": {"type": "string", "maxLength": 64},
                    "tare_weight_kg": {"type": "string"},
                    "net_weight_kg": {"type": "string"},
                    "length_cm": {"type": "string"},
                    "width_cm": {"type": "string"},
                    "height_cm": {"type": "string"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "stack": {"type": "object"},
                               "position": {"type": "object"},
                               "positions": {"type": "array"}},
            },
            preconditions=("the stack belongs to the location in the caller's scope",),
            permissions=("hu.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (stack, layer, position)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("stack.created", "stack.placed", "stack.released"),
            documentation_ref="help/capabilities/cap-res-010-stacking.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-011",
            name="Accessibility and removal tasks",
            description=(
                "Can this HU be taken out now? Returns the state, the blocking HUs, a plan "
                "with temporary locations, and books/executes/cancels the removal task "
                "that unblocks it."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["reachability", "plan", "create_removal_task",
                                        "confirm_removal_task", "cancel_removal_task"]},
                    "hu_code": {"type": "string", "maxLength": 64},
                    "to_location_id": {"type": "integer"},
                    "task_id": {"type": "integer"},
                    "reason": {"type": "string", "maxLength": 500},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "reachability": {"type": "object"},
                               "plan": {"type": "object"},
                               "task": {"type": "object"}},
            },
            preconditions=("the HU is inside the caller's scope",),
            permissions=("task.write",),
            effects=("write:task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by task number / current position",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("removal.task_created", "removal.task_confirmed",
                          "removal.task_cancelled"),
            documentation_ref="help/capabilities/cap-res-011-accessibility.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-012",
            name="Warehouse space model and distances",
            description=(
                "Maintain a warehouse's coordinates, layout versions and distances, and read "
                "the spatial model. A distance always states its kind; a missing distance "
                "stays unknown instead of being replaced by a straight line."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create_layout", "activate_layout", "set_origin",
                                        "set_coordinates", "set_zone_space",
                                        "batch_coordinates", "set_distance",
                                        "distance", "euclidean", "model"]},
                    "warehouse_id": {"type": "integer"},
                    "version": {"type": "integer"},
                    "note": {"type": "string", "maxLength": 255},
                    "origin_x_m": {"type": "string"},
                    "origin_y_m": {"type": "string"},
                    "rotation_deg": {"type": "string"},
                    "location_id": {"type": "integer"},
                    "zone_id": {"type": "integer"},
                    "x_m": {"type": "string"},
                    "y_m": {"type": "string"},
                    "z_m": {"type": "string"},
                    "boundary": {"type": "array"},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "from_kind": {"type": "string",
                                  "enum": ["location", "workstation", "zone"]},
                    "from_ref": {"type": "string", "maxLength": 64},
                    "to_kind": {"type": "string",
                                "enum": ["location", "workstation", "zone"]},
                    "to_ref": {"type": "string", "maxLength": 64},
                    "distance_m": {"type": "string"},
                    "distance_kind": {"type": "string",
                                      "enum": ["travel", "geometric"]},
                    "source": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "model": {"type": "object"},
                               "distance": {"type": "object"},
                               "layout": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the warehouse is inside the caller's scope",),
            permissions=("masterdata.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (warehouse, version) / (pair)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("layout.created", "layout.activated", "space.configured",
                          "distance.configured"),
            documentation_ref="help/capabilities/cap-res-012-space.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-ANA-001",
            name="ABC classification and turnover analysis",
            description=(
                "Compute ABC classes from real shipment or pick history over a stated period, "
                "query them, and override them manually. Manual and computed classes are "
                "kept separate; no sales value, cost or historical stock is invented."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["compute", "list", "class_of",
                                        "set_manual_class"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "product_id": {"type": "integer"},
                    "period_start": {"type": "string"},
                    "period_end": {"type": "string"},
                    "basis": {"type": "string",
                              "enum": ["shipped_qty", "pick_frequency"]},
                    "params": {"type": "object"},
                    "abc_id": {"type": "integer"},
                    "manual_class": {"type": "string",
                                     "enum": ["A", "B", "C", "UNCLASSIFIED"]},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "classification": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("stock.read",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by (scope, period, basis)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=("abc.computed", "abc.manual_class_set"),
            documentation_ref="help/capabilities/cap-ana-001-abc.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-013",
            name="Putaway recommendation with scoring",
            description=(
                "Two-stage putaway: the existing physical rules decide legality, then a "
                "configurable, deterministic score ranks the legal candidates and explains "
                "why. A recommendation changes no stock; execution re-validates."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id"],
                "if": {"properties": {"action": {"const": "recommend"}}},
                "then": {"required": ["product_id", "owner_id"]},
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string", "enum": ["recommend", "get_config",
                                                          "set_config"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "product_id": {"type": "integer"},
                    "qty": {"type": "string"},
                    "uom": {"type": "string", "maxLength": 16},
                    "lot_id": {"type": "integer"},
                    "hu_code": {"type": "string", "maxLength": 64},
                    "limit": {"type": "integer"},
                    "weights": {"type": "object"},
                    "enabled": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "recommended": {"type": "object"},
                               "candidates": {"type": "array"},
                               "strategy": {"type": "object"}},
            },
            preconditions=("the load is described by real product/quantity or an HU",),
            permissions=("stock.read",),
            effects=(),
            side_effect_level=SideEffect.READ,
            idempotency="deterministic for identical input",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=("slotting.config_set",),
            documentation_ref="help/capabilities/cap-res-013-slotting.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IE-001",
            name="Replenishment and put-back",
            description=(
                "Level-based replenishment from reserve to a pickface: evaluate the gap, book "
                "a replenishment task, confirm it into a conserving move, and move excess back. "
                "Reserved and frozen stock is never used, open tasks are counted once."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create_rule", "set_rule_enabled", "list_rules",
                                        "evaluate", "create_task", "confirm_task",
                                        "cancel_task", "return_to_reserve",
                                        "cancel_put_back", "list_tasks"]},
                    "search": {"type": "string", "maxLength": 120},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "product_id": {"type": "integer"},
                    "rule_id": {"type": "integer"},
                    "from_location_id": {"type": "integer"},
                    "to_location_id": {"type": "integer"},
                    "min_level": {"type": "string"},
                    "target_level": {"type": "string"},
                    "safety_stock": {"type": "string"},
                    "batch_qty": {"type": "string"},
                    "uom": {"type": "string", "maxLength": 16},
                    "enabled": {"type": "boolean"},
                    "qty": {"type": "string"},
                    "task_id": {"type": "integer"},
                    "reason": {"type": "string", "maxLength": 255},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rule": {"type": "object"},
                               "evaluation": {"type": "object"},
                               "task": {"type": "object"},
                               "moved": {"type": "string"}},
            },
            preconditions=("the rule scope is inside the caller's data scope",),
            permissions=("task.write",),
            effects=("write:task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="evaluation is read-only; tasks by rule and target",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("replenishment.rule_created", "replenishment.suggested",
                          "replenishment.task_created", "replenishment.task_confirmed",
                          "replenishment.task_cancelled", "replenishment.returned"),
            documentation_ref="help/capabilities/cap-ie-001-replenishment.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-014",
            name="Wave planning and zone picking",
            description=(
                "Group existing outbound orders into a wave, preview it, release it through the "
                "existing allocation/reservation/pick-task flow, order the work by zone, and "
                "cancel or close it without rewriting executed stock facts."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["create", "auto_group", "add_orders",
                                        "remove_order", "preview", "release", "progress",
                                        "zone_tasks", "generate_zone_tasks", "work_groups", "history",
                                        "cancel", "close"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "wave_no": {"type": "string", "maxLength": 64},
                    "wave_id": {"type": "integer"},
                    "order_ids": {"type": "array", "items": {"type": "integer"}},
                    "order_id": {"type": "integer"},
                    "staging_location_id": {"type": "integer"},
                    "zone_id": {"type": "integer"},
                    "note": {"type": "string", "maxLength": 255},
                    "reason": {"type": "string", "maxLength": 255},
                    "params": {"type": "object"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "wave": {"type": "object"},
                               "preview": {"type": "object"},
                               "released": {"type": "array"},
                               "progress": {"type": "object"},
                               "tasks": {"type": "array"}},
            },
            preconditions=("orders belong to the wave's warehouse and owner",),
            permissions=("outbound.write",),
            effects=("write:outbound",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by wave number; release reuses order state",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("wave.created", "wave.orders_added", "wave.released",
                          "wave.cancelled", "wave.closed"),
            documentation_ref="help/capabilities/cap-out-014-waves.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RES-014",
            name="Layout optimisation and relocation planning",
            description=(
                "Deterministic layout findings (fast mover in bulk, scattered stock, slow mover "
                "in a pickface, low utilisation), an explainable plan with legal targets, and "
                "relocation tasks that move stock only when confirmed."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["analyze", "plan", "apply", "confirm_task",
                                        "list_tasks", "cancel_task"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "moves": {"type": "array", "items": {"type": "object"}},
                    "task_id": {"type": "integer"},
                    "reason": {"type": "string", "maxLength": 255},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "findings": {"type": "array"},
                               "moves": {"type": "array"},
                               "tasks": {"type": "array"},
                               "moved": {"type": "string"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("task.write",),
            effects=("write:task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="analysis read-only; apply creates tasks once per plan",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "EQUIPMENT_RULE_VIOLATION"),
            audit_events=("optimization.analyzed", "optimization.planned",
                          "optimization.applied", "optimization.task_confirmed"),
            documentation_ref="help/capabilities/cap-res-014-optimization.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-IE-002",
            name="Stock freeze and unfreeze",
            description=('Freeze and release stock through the hold lifecycle: full or partial, per identity, with reason, responsible party and history. Releasing one freeze never releases another business protection.'),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                "action": {
                                "type": "string",
                                "enum": [
                                                "freeze",
                                                "release",
                                                "list"
                                ]
                },
                "identity_id": {
                                "type": "integer"
                },
                "location_id": {
                                "type": "integer"
                },
                "qty": {
                                "type": "string"
                },
                "freeze_scope": {
                                "type": "string",
                                "enum": ["identity", "hu", "location"]
                },
                "hu_id": {
                                "type": "integer"
                },
                "reason_code": {
                                "type": "string",
                                "maxLength": 64
                },
                "responsible": {
                                "type": "string",
                                "maxLength": 64
                },
                "hold_id": {
                                "type": "integer"
                },
                "scope_ref": {
                                "type": "string",
                                "maxLength": 64
                },
                "warehouse_id": {
                                "type": "integer"
                },
                "owner_id": {
                                "type": "integer"
                },
                "expected": {"type": "object", "additionalProperties": False,
                             "required": ["identity_id", "location_id", "remaining"],
                             "properties": {"identity_id": _IDENTITY_ID, "location_id": _LOCATION_ID,
                                            "remaining": _QTY_STR}},
                "include_released": {
                                "type": "boolean"
                }
},
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("count.write",),
            effects=["write:hold"],
            side_effect_level=SideEffect.WRITE,
            idempotency="by (identity, location, reason)",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT"],
            audit_events=[
                "freeze.created",
                "freeze.released"
],
            documentation_ref="help/capabilities/cap-ie-002-freeze.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-IE-003",
            name="Quality-status conversion",
            description=('Convert stock quality status through a conserving identity transition, with legal transitions, approval for high-risk moves and an auditable history.'),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                "action": {
                                "type": "string",
                                "enum": [
                                                "convert",
                                                "history",
                                                "get_rules",
                                                "set_rule"
                                ]
                },
                "identity_id": {
                                "type": "integer"
                },
                "location_id": {
                                "type": "integer"
                },
                "qty": {
                                "type": "string"
                },
                "to_status": {
                                "type": "string",
                                "maxLength": 24
                },
                "command_ref": {
                                "type": "string",
                                "maxLength": 64
                },
                "reason": {
                                "type": "string",
                                "maxLength": 255
                },
                "approval_token": {
                                "type": "string"
                },
                "warehouse_id": {
                                "type": "integer"
                },
                "product_id": {
                                "type": "integer"
                },
                "owner_id": {
                                "type": "integer"
                },
                "transitions": {
                                "type": "object",
                                "description": "Per source status, the allowed target statuses; may narrow, never bypass approval.",
                                "additionalProperties": {
                                                "type": "array",
                                                "items": {"type": "string", "maxLength": 24}
                                }
                }
},
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=('return.quality',),
            effects=["write:stock"],
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref",
            completion_semantics=Completion.SYNC,
            approval_scope_fields=("identity_id", "location_id", "qty", "from_status",
                                   "to_status"),
            error_codes=["VALIDATION_ERROR", "CONFLICT"],
            audit_events=[
                "quality.converted"
],
            documentation_ref="help/capabilities/cap-ie-003-quality.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-MD-006",
            name="Serial-number control",
            description=('Serial policy, live-serial trace and the uniqueness guarantee for serialised stock: live means on hand or in transit, and a drained historical row is not a duplicate.'),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                "action": {
                                "type": "string",
                                "enum": [
                                                "set_policy",
                                                "list",
                                                "trace"
                                ]
                },
                "product_id": {
                                "type": "integer"
                },
                "policy": {
                                "type": "string",
                                "enum": [
                                                "single_piece",
                                                "quantity"
                                ]
                },
                "serial_no": {
                                "type": "string",
                                "maxLength": 64
                },
                "warehouse_id": {
                                "type": "integer"
                },
                "owner_id": {
                                "type": "integer"
                }
},
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=('masterdata.write', "stock.read"),
            effects=["write:masterdata"],
            side_effect_level=SideEffect.WRITE,
            idempotency="by (product) / by serial",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT"],
            audit_events=[
                "serial.policy_set"
],
            documentation_ref="help/capabilities/cap-md-006-serial.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-001",
            name="Business trace of stock facts",
            description=('Read the chain stock ledger → document → task → execution evidence → compensations, filtered by warehouse and owner. Missing links remain unknown. lot_trace locates historical batches by warehouse and owner. Receipts require inbound.read, outbound reservations and shipments require outbound.read, production reservations and actual usage require production.read.'),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                "action": {
                                "type": "string",
                                "enum": [
                                                "ledger",
                                                "command",
                                                "task_chain",
                                                "lot_trace"
                                ]
                },
                "view": {"type": "string", "enum": ["lots", "positions", "receipts", "reserved", "shipped", "production", "usage", "movements"]},
                "search": {"type": "string", "maxLength": 120},
                "warehouse_id": {
                                "type": "integer"
                },
                "owner_id": {
                                "type": "integer"
                },
                "product_id": {
                                "type": "integer"
                },
                "lot_id": {
                                "type": "integer"
                },
                "serial_id": {
                                "type": "integer"
                },
                "hu_id": {
                                "type": "integer"
                },
                "location_id": {
                                "type": "integer"
                },
                "command_ref": {
                                "type": "string",
                                "maxLength": 64
                },
                "task_id": {
                                "type": "integer"
                },
                "serial_no": {
                                "type": "string",
                                "maxLength": 64
                },
                "since": {
                                "type": "string",
                                "maxLength": 40
                },
                "until": {
                                "type": "string",
                                "maxLength": 40
                },
                "limit": {
                                "type": "integer"
                },
                "offset": {
                                "type": "integer",
                                "minimum": 0
                }
},
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=('stock.read',),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-inv-001-trace.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-012",
            name="Position discrepancy reconciliation",
            description=('Persist, list, verify and resolve physical position discrepancies; resolution records the verification outcome while the correction stays a normal business movement.'),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                "action": {
                                "type": "string",
                                "enum": [
                                                "detect",
                                                "list",
                                                "verify",
                                                "resolve",
                                                "reject",
                                                "protect",
                                                "unprotect"
                                ]
                },
                "warehouse_id": {
                                "type": "integer"
                },
                "mismatch_id": {
                                "type": "integer"
                },
                "note": {
                                "type": "string",
                                "maxLength": 255
                },
                "include_closed": {
                                "type": "boolean"
                }
},
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=('stock.reconcile',),
            effects=["write:reconcile"],
            side_effect_level=SideEffect.WRITE,
            idempotency="by mismatch id",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT"],
            audit_events=[
                "mismatch.detected",
                "mismatch.resolved"
],
            documentation_ref="help/capabilities/cap-inv-012-mismatch.md",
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
            # The approval must name the reviewed run: an approval of "some"
            # rebuild authorises nothing in particular.
            approval_scope_fields=("run_id", "digest", "mismatch_count"),
            documentation_ref="help/capabilities/cap-inv-016-rebuild-reserved-apply.md",
        )
    )

    # ---------------------------------------------------------------- inbound
    # Contracts exist only for behaviour that is really implemented (P0004.2-A
    # §6). Every one below maps to `services.inbound_service`.

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-005",
            name="Query inbound documents",
            description=(
                "Read one inbound order or one receipt with its lines, HU "
                "allocations, variances and pending putaway demand. Read-only."
            ),
            input_schema=_receipt_query_schema(),
            output_schema={
                "type": "object",
                "required": ["kind"],
                "properties": {"kind": {"type": "string"}, "document": {"type": "object"}},
            },
            preconditions=("the document exists",),
            permissions=("inbound.read",),
            effects=("read:inbound",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-in-005-query-inbound.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-006",
            name="Create inbound order (demand)",
            description=(
                "Create an inbound demand with lines. Creates it in `draft`; "
                "dispatching is a separate, explicit decision. Never moves stock."
            ),
            input_schema={
                "type": "object",
                "required": ["order_no", "owner_id", "warehouse_id", "lines"],
                "additionalProperties": False,
                "properties": {
                    "order_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "owner_id": _IDENTITY_ID,
                    "warehouse_id": _LOCATION_ID,
                    "kind": {"type": "string", "maxLength": 16},
                    "supplier_ref": {"type": "string", "maxLength": 120},
                    "note": {"type": "string", "maxLength": 500},
                    "dispatch": {"type": "boolean"},
                    "lines": _inbound_order_lines_schema(),
                },
            },
            output_schema={
                "type": "object",
                "required": ["inbound_order_id", "state"],
                "properties": {
                    "inbound_order_id": {"type": "integer"},
                    "order_no": {"type": "string"},
                    "state": {"type": "string"},
                    "lines": {"type": "integer"},
                },
            },
            preconditions=("owner and warehouse exist", "order_no is not reused"),
            permissions=("inbound.write",),
            effects=("write:inbound_order",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by order_no (duplicate → CONFLICT)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT"),
            audit_events=("inbound_order.created", "inbound_order.dispatched"),
            documentation_ref="help/capabilities/cap-in-006-create-inbound-order.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-007",
            name="Register arrival",
            description=(
                "Open a receipt for an inbound order and register that the vehicle "
                "has arrived at a receiving location. Records a fact; posts no stock."
            ),
            input_schema={
                "type": "object",
                "required": ["receipt_no", "inbound_order_id", "dock_location_id"],
                "additionalProperties": False,
                "properties": {
                    "receipt_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "inbound_order_id": _RECEIPT_ID,
                    "dock_location_id": _LOCATION_ID,
                    "supplier_ref": {"type": "string", "maxLength": 120},
                    "note": {"type": "string", "maxLength": 500},
                },
            },
            output_schema={
                "type": "object",
                "required": ["receipt_id", "state"],
                "properties": {
                    "receipt_id": {"type": "integer"},
                    "receipt_no": {"type": "string"},
                    "state": {"type": "string"},
                    "lines": {"type": "integer"},
                },
            },
            preconditions=(
                "the inbound order is dispatched",
                "the location is a receiving location of the same warehouse",
            ),
            permissions=("inbound.receive",),
            effects=("write:receipt",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by receipt_no (duplicate → CONFLICT)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "INBOUND_STATE_INVALID",
                         "RECEIPT_RULE_VIOLATION"),
            audit_events=("receipt.created", "receipt.arrived"),
            documentation_ref="help/capabilities/cap-in-007-register-arrival.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-008",
            name="Confirm receipt line",
            description=(
                "Record a physical arrival on one receipt line and stock the part "
                "that falls inside the demand remainder. Any excess becomes a "
                "ReceiptVariance and is not stocked. Idempotent on command_ref."
            ),
            input_schema={
                "type": "object",
                "required": ["receipt_id", "line_no", "qty", "command_ref"],
                "additionalProperties": False,
                "properties": {
                    "receipt_id": _RECEIPT_ID,
                    "line_no": {"type": "integer", "minimum": 1},
                    "qty": _QTY_STR,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "lot_code": {"type": "string", "maxLength": 64},
                    "quality_status": {"type": "string", "maxLength": 16},
                    "note": {"type": "string", "maxLength": 500},
                    "serials": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "minLength": 1, "maxLength": 64},
                    },
                    "hu_allocations": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["qty"],
                            "additionalProperties": False,
                            "properties": {
                                "hu_id": {"type": ["integer", "null"], "minimum": 1},
                                "qty": _QTY_STR,
                                "lot_code": {"type": "string", "maxLength": 64},
                                "quality_status": {"type": "string", "maxLength": 16},
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["receipt_line_id", "accepted_qty", "replayed"],
                "properties": {
                    "receipt_id": {"type": "integer"},
                    "receipt_line_id": {"type": "integer"},
                    "command_ref": {"type": "string"},
                    "arrived_qty": {"type": "string"},
                    "accepted_qty": {"type": "string"},
                    "accepted_now": {"type": "string"},
                    "over_qty": {"type": "string"},
                    "variance_id": {"type": ["integer", "null"]},
                    "replayed": {"type": "boolean"},
                    "ledger_rows": {"type": "integer"},
                    "line_state": {"type": "string"},
                    "receipt_state": {"type": "string"},
                },
            },
            preconditions=(
                "the receipt is arrived/receiving/variance_pending",
                "the receipt has a receiving location",
                "batch-tracked products arrive with a lot",
            ),
            permissions=("inbound.receive",),
            effects=("write:stock", "write:receipt"),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref (replay returns the original result)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "STOCK_UOM_MISMATCH",
                         "INBOUND_STATE_INVALID", "RECEIPT_RULE_VIOLATION"),
            audit_events=("receipt.confirmed", "receipt.variance_raised"),
            documentation_ref="help/capabilities/cap-in-008-confirm-receipt-line.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-009",
            name="Query receipt variances",
            description=(
                "Read the difference records of a receipt (or one variance): kind, "
                "quantity, decision state and the authorising grant id."
            ),
            input_schema=_variance_query_schema(),
            output_schema={
                "type": "object",
                "required": ["variances"],
                "properties": {"variances": {"type": "array"}},
            },
            preconditions=("optional: the receipt exists",),
            permissions=("inbound.read",),
            effects=("read:inbound",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-in-009-query-variances.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-010",
            name="Decide a receipt variance",
            description=(
                "Close a difference without stocking it: refusing an over-receipt, "
                "or closing a receipt short. Never increases on-hand stock."
            ),
            input_schema={
                "type": "object",
                "required": ["variance_id"],
                "additionalProperties": False,
                "properties": {
                    "variance_id": _RECEIPT_ID,
                    "reason_code": {"type": "string", "maxLength": 64},
                    "note": {"type": "string", "maxLength": 500},
                },
            },
            output_schema={
                "type": "object",
                "required": ["variance_id", "state"],
                "properties": {
                    "variance_id": {"type": "integer"},
                    "kind": {"type": "string"},
                    "qty": {"type": "string"},
                    "state": {"type": "string"},
                },
            },
            preconditions=("the variance is open",),
            permissions=("inbound.decide",),
            effects=("write:receipt_variance",),
            side_effect_level=SideEffect.WRITE,
            idempotency="not idempotent (a decided variance cannot be re-decided)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "INBOUND_STATE_INVALID"),
            audit_events=("variance.reject",),
            documentation_ref="help/capabilities/cap-in-010-decide-variance.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-IN-011",
            name="Accept over-receipt (authorised)",
            description=(
                "Stock the excess of an over-receipt. High risk: requires a verified "
                "approval grant covering this variance, issued server-side. A caller "
                "can never assert its own authority."
            ),
            input_schema={
                "type": "object",
                "required": ["variance_id", "reason"],
                "additionalProperties": False,
                "properties": {
                    "variance_id": _RECEIPT_ID,
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                    "note": {"type": "string", "maxLength": 500},
                },
            },
            output_schema={
                "type": "object",
                "required": ["variance_id", "state"],
                "properties": {
                    "variance_id": {"type": "integer"},
                    "kind": {"type": "string"},
                    "qty": {"type": "string"},
                    "state": {"type": "string"},
                    "approval_grant_id": {"type": "string"},
                },
            },
            preconditions=(
                "the variance is open and is an over-receipt",
                "a verified approval grant covers it",
            ),
            permissions=("inbound.decide.over_receipt",),
            effects=("write:stock", "write:receipt_variance"),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="by variance id (a decided variance cannot be re-decided)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "INBOUND_STATE_INVALID",
                         "RECEIPT_RULE_VIOLATION"),
            audit_events=("variance.accept",),
            # An approval that does not name the variance is not an approval of
            # it (P0004.2-A review: "高风险授权 scope 必须有明确的必填绑定字段").
            approval_scope_fields=("variance_id",),
            documentation_ref="help/capabilities/cap-in-011-accept-over-receipt.md",
        )
    )

    # ------------------------------------------------------------ putaway/task
    # Contracts exist only for behaviour that is really implemented (P0004.2-B
    # §2). Handlers live in `services.task_service`.

    registry.register(
        CapabilityContract(
            capability_id="CAP-PA-004",
            name="Create putaway task from demand",
            description=(
                "Turn pending receiving demand into putaway work: one task per "
                "receipt, one line per demand piece, each with a suggested "
                "location. Claims the demand; moves no stock."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": _LOCATION_ID,
                    "demand_ids": {
                        "type": "array",
                        "items": _LOCATION_ID,
                        "minItems": 1,
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["tasks"],
                "properties": {"tasks": {"type": "array"}},
            },
            preconditions=(
                "the warehouse exists",
                "the demand is pending and unclaimed",
            ),
            permissions=("task.write",),
            effects=("write:warehouse_task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="claiming the demand once (pending → claimed)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=("task.created",),
            documentation_ref="help/capabilities/cap-pa-004-create-putaway-task.md",
        )
    )

    from factoryflow.capabilities.task_roster import ASSIGNMENT
    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-008",
            name="Assign a warehouse task",
            description=(
                "Give the work to an executor and record which device was used. "
                "The Core is deliberately blind to what the executor is "
                "(person, forklift, AGV): the field is free text."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id", "assignee"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    **ASSIGNMENT,
                    "assignee": {"type": "string", "minLength": 1, "maxLength": 64},
                    "device": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "state"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "assignee": {"type": "string"},
                },
            },
            preconditions=("the task exists and is not posted/cancelled",),
            permissions=("task.write",),
            effects=("write:warehouse_task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="idempotent for the same assignee",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID"),
            audit_events=("task.assigned",),
            documentation_ref="help/capabilities/cap-task-008-assign-task.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-010",
            name="Confirm task line (field fact)",
            description=(
                "Record what the operator did: destination actually used, quantity, "
                "and evidence. Validates capacity, mixing and identity, but moves "
                "no stock — posting is a separate capability."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id", "line_no"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "line_no": {"type": "integer", "minimum": 1},
                    "to_location_id": _LOCATION_ID,
                    "qty": _QTY_STR,
                    "device": {"type": "string", "maxLength": 64},
                    "note": {"type": "string", "maxLength": 500},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["kind", "value"],
                            "additionalProperties": False,
                            "properties": {
                                "kind": {
                                    "type": "string",
                                    "enum": ["scan", "weight", "photo", "manual"],
                                },
                                "value": {"type": "string", "maxLength": 200},
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "line_state", "posted"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "line_no": {"type": "integer"},
                    "line_state": {"type": "string"},
                    "confirmed_qty": {"type": "string"},
                    "to_location_id": {"type": "integer"},
                    "suggested_location_id": {"type": ["integer", "null"]},
                    "matched_suggestion": {"type": "boolean"},
                    "posted": {"type": "boolean"},
                },
            },
            preconditions=(
                "the task is open and the line is pending",
                "the destination passes capacity/mixing/identity rules",
            ),
            permissions=("task.execute",),
            effects=("write:task_execution",),
            side_effect_level=SideEffect.WRITE,
            idempotency="not idempotent (a confirmed line cannot be re-confirmed)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "PLACEMENT_VIOLATION"),
            audit_events=("task.line_confirmed",),
            documentation_ref="help/capabilities/cap-task-010-confirm-task-line.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-PA-005",
            name="Post putaway task (stock movement)",
            description=(
                "Move the stock for every confirmed line. Re-validates placement "
                "under the warehouse lock, posts a conserving pair per line and "
                "closes the receiving demand. Idempotent per line."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "task_state", "posted_lines"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "posted_lines": {"type": "array"},
                },
            },
            preconditions=(
                "at least one line is confirmed",
                "the destination still passes capacity/mixing/identity rules",
            ),
            permissions=("task.post",),
            effects=("write:stock", "write:warehouse_task"),
            side_effect_level=SideEffect.WRITE,
            idempotency="per line via the posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "PLACEMENT_VIOLATION"),
            audit_events=("task.posted",),
            documentation_ref="help/capabilities/cap-pa-005-post-putaway-task.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-009",
            name="Cancel a warehouse task",
            description=(
                "Give up on the work before it is posted: the operator's "
                "confirmation is voided (prior state recorded) and the receiving "
                "demand returns to the pool. Never moves stock."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id", "reason"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                    "release_demand": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "state"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "cancelled_from_state": {"type": ["string", "null"]},
                },
            },
            preconditions=("the task is not posted or closed",),
            permissions=("task.write",),
            effects=("write:warehouse_task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="cancelling a cancelled task returns it unchanged",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID"),
            audit_events=("task.cancelled",),
            documentation_ref="help/capabilities/cap-task-009-cancel-task.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-PA-006",
            name="Query task and placement state",
            description=(
                "Read one task with its lines, executions and evidence, or list the "
                "open tasks of a warehouse. Read-only."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "warehouse_id": _LOCATION_ID,
                },
            },
            output_schema={
                "type": "object",
                "required": ["kind"],
                "properties": {
                    "kind": {"type": "string"},
                    "document": {"type": "object"},
                },
            },
            preconditions=("optional: the task exists",),
            permissions=("task.read",),
            effects=("read:task",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-pa-006-query-tasks.md",
        )
    )

    # ------------------------------------------------------ movement / transit
    # P0004.2-C: internal movement, in-transit protection, recovery.

    registry.register(
        CapabilityContract(
            capability_id="CAP-MV-003",
            name="Create transfer task",
            description=(
                "Turn a transfer order into warehouse work. Moves no stock and "
                "creates no protection — starting the movement does that."
            ),
            input_schema={
                "type": "object",
                "required": ["order_id"],
                "additionalProperties": False,
                "properties": {"order_id": _RECEIPT_ID, "task_no": {"type": "string"}},
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "state"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_no": {"type": "string"},
                    "state": {"type": "string"},
                    "lines": {"type": "integer"},
                },
            },
            preconditions=("the transfer order is open and has open lines",),
            permissions=("task.write",),
            effects=("write:warehouse_task",),
            side_effect_level=SideEffect.WRITE,
            idempotency="not idempotent (creating a task twice creates two tasks)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID"),
            audit_events=("task.created",),
            documentation_ref="help/capabilities/cap-mv-003-create-transfer-task.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-011",
            name="Start movement (in-transit protection)",
            description=(
                "Begin the movement and protect the stock while it is carried: "
                "FREE adds protected_free, RESERVED does not (already deducted), "
                "and a cross-warehouse move posts into the real in_transit bucket "
                "instead of protecting anything."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "device": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "task_state", "transits"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "transits": {"type": "array"},
                    "in_transit_location_id": {"type": ["integer", "null"]},
                },
            },
            preconditions=(
                "the task is created/assigned and not already started",
                "for cross-warehouse: an active in_transit location exists",
            ),
            permissions=("task.execute",),
            effects=("write:task_transit",),
            side_effect_level=SideEffect.WRITE,
            idempotency="not idempotent (a started movement already has protection)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID", "TRANSIT_RULE_VIOLATION"),
            audit_events=("task.started",),
            documentation_ref="help/capabilities/cap-task-011-start-movement.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MV-001",
            name="Post transfer (conserving movement)",
            description=(
                "Move the stock for confirmed transfer lines: one conserving pair "
                "per line, reservations relocated with the stock, arrival recorded "
                "on the in-transit rows. Partial posting is a real state."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id"],
                "additionalProperties": False,
                "properties": {"task_id": _RECEIPT_ID},
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "task_state", "posted_lines"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "posted_lines": {"type": "array"},
                },
            },
            preconditions=(
                "at least one line is confirmed",
                "every line still holds a pending in-transit record",
                "the destination still passes placement rules",
            ),
            permissions=("task.post",),
            effects=("write:stock", "write:warehouse_task"),
            side_effect_level=SideEffect.WRITE,
            idempotency="per line via the posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "PLACEMENT_VIOLATION", "TRANSIT_RULE_VIOLATION"),
            audit_events=("transfer.post", "reservation.relocate"),
            documentation_ref="help/capabilities/cap-mv-001-post-transfer.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-MV-002",
            name="Compensate a posted movement",
            description=(
                "Undo a posted movement by moving the stock back. The original "
                "ledger rows stay; a reversing conserving pair is added per line "
                "and the task is abandoned with the reason. High risk."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id", "reason"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "task_state", "compensated_lines"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "compensated_lines": {"type": "array"},
                },
            },
            preconditions=(
                "the task is posted or partially posted",
                "every compensated line has a confirmed arrival",
            ),
            permissions=("task.compensate",),
            effects=("write:stock", "write:warehouse_task"),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="by line command ref (a second compensation cannot double-reverse)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "TRANSIT_RULE_VIOLATION"),
            audit_events=("move.compensate",),
            approval_scope_fields=("task_id", "task_no", "action", "digest"),
            documentation_ref="help/capabilities/cap-mv-002-compensate.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-004",
            name="Pause / resume / exception / takeover",
            description=(
                "Manage interrupted work: pause, resume, mark an exception, or hand "
                "it to another executor with the chain recorded. None of these "
                "moves stock or claims an arrival."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id", "action"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "action": {
                        "type": "string",
                        "enum": ["pause", "resume", "exception", "takeover", "recover"],
                    },
                    "reason": {"type": "string", "maxLength": 200},
                    "reason_code": {"type": "string", "maxLength": 64},
                    "from_actor": {"type": "string", "maxLength": 64},
                    **ASSIGNMENT,
                    "to_actor": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "state"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "assigned_to": {"type": ["string", "null"]},
                },
            },
            preconditions=("the task is not posted/closed/cancelled/abandoned",),
            permissions=("task.execute",),
            effects=("write:task_execution",),
            side_effect_level=SideEffect.WRITE,
            idempotency="state-guarded (an already-paused task cannot be paused again)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID"),
            audit_events=("task.paused", "task.resumed", "task.exception",
                          "task.manual_override", "transit.loss_recovered"),
            documentation_ref="help/capabilities/cap-task-004-recovery.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-012",
            name="Diagnose a stalled movement",
            description=(
                "Report what is unknown about a movement that has not arrived: age, "
                "protected quantity, book position. Never concludes arrival or loss; "
                "only recommends pause, reconcile and on-site verification."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id"],
                "additionalProperties": False,
                "properties": {"task_id": _RECEIPT_ID},
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "diagnosis", "concludes_arrival"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "diagnosis": {"type": "string"},
                    "stalled_transits": {"type": "array"},
                    "book_positions": {"type": "object"},
                    "concludes_arrival": {"type": "boolean"},
                    "concludes_loss": {"type": "boolean"},
                    "recommended_actions": {"type": "array"},
                },
            },
            preconditions=("the task exists",),
            permissions=("task.read",),
            effects=("read:task",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-task-012-diagnose.md",
        )
    )

    # ------------------------------------------------------------------ outbound
    # P0004.2-D. Each contract maps onto the capability row of the same id.

    _OUT_QTY = {"type": "string", "pattern": r"^\d+(\.\d+)?$"}

    def _outbound_line_schema() -> dict[str, Any]:
        return {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["product_id", "qty"],
                "additionalProperties": False,
                "properties": {
                    "product_id": _IDENTITY_ID,
                    "qty": _OUT_QTY,
                    "uom": {"type": "string", "maxLength": 16},
                    "min_remaining_days": {"type": "integer", "minimum": 0, "maximum": 36500},
                    "lot_code": {"type": "string", "maxLength": 64},
                },
            },
        }

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-001",
            name="Create outbound order",
            description=(
                "Register a customer demand with its lines. Creates the order in "
                "`open`; allocates nothing and moves nothing."
            ),
            input_schema={
                "type": "object",
                "required": ["order_no", "warehouse_id", "owner_id", "lines"],
                "additionalProperties": False,
                "properties": {
                    "order_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": _LOCATION_ID,
                    "owner_id": _IDENTITY_ID,
                    "customer_ref": {"type": "string", "maxLength": 120},
                    "staging_location_id": _LOCATION_ID,
                    "promised_at": {"type": "string", "minLength": 1, "maxLength": 48},
                    "priority": {"enum": ["normal", "urgent"]},
                    "dispatch_mode": {"enum": ["direct", "checked"]},
                    "note": {"type": "string", "maxLength": 500},
                    "lines": _outbound_line_schema(),
                },
            },
            output_schema={
                "type": "object",
                "required": ["order_id", "state"],
                "properties": {
                    "order_id": {"type": "integer"},
                    "order_no": {"type": "string"},
                    "state": {"type": "string"},
                    "lines": {"type": "integer"},
                },
            },
            preconditions=(
                "the warehouse exists",
                "a staging location, if given, is a non-promisable staging location",
            ),
            permissions=("outbound.write",),
            effects=("write:outbound_order",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by order_no (duplicate → CONFLICT)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "OUTBOUND_RULE_VIOLATION"),
            audit_events=("outbound.created",),
            documentation_ref="help/capabilities/cap-out-001-create-order.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-002",
            name="Allocate outbound demand",
            description=(
                "Decide which stock the demand will use, recording any shortfall. "
                "Changes no balance and no reservation — allocation is a plan."
            ),
            input_schema={
                "type": "object",
                "required": ["order_id", "command_ref"],
                "additionalProperties": False,
                "properties": {
                    "order_id": _RECEIPT_ID,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "lines": {"type": "array", "items": {"type": "integer"}},
                    "serial_pins": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["line_no", "serial_no"],
                            "additionalProperties": False,
                            "properties": {
                                "line_no": {"type": "integer", "minimum": 1},
                                "serial_no": {"type": "string", "minLength": 1,
                                              "maxLength": 64},
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["order_id", "short", "allocations"],
                "properties": {
                    "order_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "short": {"type": "string"},
                    "replayed": {"type": "boolean"},
                    "allocations": {"type": "array"},
                },
            },
            preconditions=("the order is not shipped/closed/cancelled",),
            permissions=("outbound.allocate",),
            effects=("write:outbound_allocation",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref and per line (an allocated line is never re-allocated)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID"),
            audit_events=("outbound.allocated",),
            documentation_ref="help/capabilities/cap-out-002-allocate.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-003",
            name="Reserve allocated stock",
            description=(
                "Turn the plan into a claim: reserve exactly the allocated balance "
                "keys. Availability drops; stock does not move."
            ),
            input_schema={
                "type": "object",
                "required": ["order_id", "command_ref"],
                "additionalProperties": False,
                "properties": {
                    "order_id": _RECEIPT_ID,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["order_id", "reserved", "groups"],
                "properties": {
                    "order_id": {"type": "integer"},
                    "reserved": {"type": "string"},
                    "replayed": {"type": "boolean"},
                    "groups": {"type": "array"},
                },
            },
            preconditions=(
                "the allocation's stock is still free",
                "the order is not terminal",
            ),
            permissions=("outbound.reserve",),
            effects=("write:stock_reserved",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref per allocation (a live group is returned, not duplicated)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "OUTBOUND_RULE_VIOLATION",
                         "STOCK_INSUFFICIENT"),
            audit_events=("outbound.reserved", "outbound.reserved_all"),
            documentation_ref="help/capabilities/cap-out-003-reserve.md",
        )
    )

    from factoryflow.domain.task import SHORT_REASONS

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-004",
            name="Confirm and post a pick",
            description=(
                "Record the physical pick (no stock change) and post it as a "
                "conserving BIN → STAGE movement that creates the staging binding "
                "in the same transaction. Short picks are recorded as picked."
            ),
            input_schema={
                "type": "object",
                "required": ["task_id"],
                "additionalProperties": False,
                "properties": {
                    "task_id": _RECEIPT_ID,
                    "line_no": {"type": "integer", "minimum": 1},
                    "qty": _OUT_QTY,
                    "note": {"type": "string", "maxLength": 500},
                    "note": {"type": "string", "maxLength": 500},
                    "short_reason": {"type": "string", "enum": list(SHORT_REASONS)},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["kind", "value"],
                            "additionalProperties": False,
                            "properties": {
                                "kind": {
                                    "type": "string",
                                    "enum": ["scan", "weight", "photo", "manual"],
                                },
                                "value": {"type": "string", "maxLength": 200},
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["task_id", "task_state"],
                "properties": {
                    "task_id": {"type": "integer"},
                    "task_state": {"type": "string"},
                    "line_state": {"type": "string"},
                    "confirmed_qty": {"type": "string"},
                    "posted": {"type": "boolean"},
                    "posted_lines": {"type": "array"},
                },
            },
            preconditions=(
                "the task is a pick task with a confirmed or confirmable line",
                "the staging destination is a staging location",
            ),
            permissions=("task.execute", "task.post"),
            effects=("write:stock", "write:staging_binding", "write:warehouse_task"),
            side_effect_level=SideEffect.WRITE,
            idempotency="per line via the posting command ref (a re-scan does not re-pick)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "OUTBOUND_RULE_VIOLATION"),
            audit_events=("task.line_confirmed", "task.posted", "reservation.relocate"),
            documentation_ref="help/capabilities/cap-out-004-pick.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-005",
            name="Ship staged stock",
            description=(
                "Consume the staged stock: −q at STAGE only, never more than the "
                "binding's remaining quantity, fulfilling the reservation as it "
                "goes. A repeated shipment command does not deduct twice."
            ),
            input_schema={
                "type": "object",
                "required": ["shipment_id"],
                "additionalProperties": False,
                "properties": {
                    "shipment_id": _RECEIPT_ID,
                    "action": {"type": "string", "enum": ["ship", "cancel_draft"]},
                    "check_revision": {"type": "integer", "minimum": 0},
                    "reason": {"type": "string", "minLength": 1, "maxLength": 500},
                },
                "if": {"required": ["action"], "properties": {"action": {"const": "cancel_draft"}}},
                "then": {"required": ["reason"]},
            },
            output_schema={
                "type": "object",
                "required": ["shipment_id", "state"],
                "properties": {
                    "shipment_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "replayed": {"type": "boolean"},
                    "shipped_lines": {"type": "array"},
                },
            },
            preconditions=(
                "the shipment is draft",
                "逐行复核装车的草稿须提供当前现场记录版本，发运前须已装车",
                "every line is within its binding's remaining quantity",
            ),
            permissions=("outbound.ship",),
            effects=("write:stock", "write:staging_binding"),
            side_effect_level=SideEffect.WRITE,
            idempotency="by shipment state and per-line posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "TASK_STATE_INVALID",
                         "OUTBOUND_RULE_VIOLATION"),
            audit_events=("shipment.shipped", "shipment.draft_cancelled"),
            documentation_ref="help/capabilities/cap-out-005-ship.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-008",
            name="Cancel outbound order",
            description=(
                "Give up on the order: release the claims if nothing was picked, "
                "move staged stock back to its bin with a conserving movement, and "
                "refuse outright if anything already shipped."
            ),
            input_schema={
                "type": "object",
                "required": ["order_id", "reason"],
                "additionalProperties": False,
                "properties": {
                    "order_id": _RECEIPT_ID,
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["order_id", "state"],
                "properties": {
                    "order_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "replayed": {"type": "boolean"},
                    "returned": {"type": "array"},
                    "released_groups": {"type": "array"},
                },
            },
            preconditions=("nothing has been shipped",),
            permissions=("outbound.cancel",),
            effects=("write:stock", "write:outbound_order"),
            side_effect_level=SideEffect.WRITE,
            idempotency="cancelling a cancelled order returns it unchanged",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "OUTBOUND_RULE_VIOLATION"),
            audit_events=("outbound.cancelled",),
            documentation_ref="help/capabilities/cap-out-008-cancel.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-OUT-009",
            name="Query outbound order and bindings",
            description=(
                "Read one order with its allocations, staging bindings and "
                "shipments, including shipped and remaining quantities. Read-only."
            ),
            input_schema={
                "type": "object",
                "required": ["order_id"],
                "additionalProperties": False,
                "properties": {"order_id": _RECEIPT_ID},
            },
            output_schema={
                "type": "object",
                "required": ["order"],
                "properties": {"order": {"type": "object"}},
            },
            preconditions=("the order exists",),
            permissions=("outbound.read",),
            effects=("read:outbound",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-out-009-query.md",
        )
    )

    # ------------------------------------------------------------ cycle counting
    _PLAN_ID = {"type": "integer", "minimum": 1}

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-001",
            name="Open count plan (freezes the area)",
            description=(
                "Open a counting plan for a range - the whole warehouse, a zone, named "
                "locations or one product - resolved by the server. The counting policy "
                "(full / cycle: occupied locations only / spot: bounded sample) may narrow "
                "which locations of the range are due, but every counted location is "
                "frozen whole-location with stock holds. The server stores the resolved "
                "scope and the expected items (including one explicit empty-location "
                "check per empty location). The whole range is authorised; a partially "
                "authorised range refuses the whole plan (no silent trimming). One active "
                "plan per location is enforced by a database index."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_no", "warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "plan_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": _LOCATION_ID,
                    "scope_kind": {"type": "string",
                                   "enum": ["warehouse", "zone", "locations", "product"]},
                    "locations": {"type": "array", "items": _LOCATION_ID, "minItems": 1},
                    "zone_id": _LOCATION_ID,
                    "product_id": _IDENTITY_ID,
                    "policy": {"type": "string", "enum": ["full", "cycle", "spot"]},
                    "sample_size": {"type": "integer", "minimum": 1, "maximum": 1000},
                    "method": {
                        "type": "string",
                        "enum": ["full", "zone", "location", "identity", "product"],
                    },
                    "review_threshold": _QTY_STR,
                    "note": {"type": "string", "maxLength": 500},
                },
            },
            output_schema={
                "type": "object",
                "required": ["plan_id", "state"],
                "properties": {
                    "plan_id": {"type": "integer"},
                    "plan_no": {"type": "string"},
                    "state": {"type": "string"},
                    "scopes": {"type": "integer"},
                    "scope_kind": {"type": "string"},
                    "policy": {"type": "string"},
                    "items": {"type": "integer"},
                },
            },
            contract_version="2.0.0",
            preconditions=(
                "the locations / zone / product belong to the warehouse",
                "no location already has an active count plan",
                "the caller is authorised for the whole resolved range",
            ),
            permissions=("count.write",),
            effects=("write:count_plan", "write:stock_held"),
            side_effect_level=SideEffect.WRITE,
            idempotency="by plan_no (duplicate → CONFLICT); scope claim is atomic",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "COUNT_RULE_VIOLATION",
                         "STOCK_INSUFFICIENT", "SCOPE_VIOLATION"),
            audit_events=("count.plan_created", "count.scope_frozen"),
            documentation_ref="help/capabilities/cap-cnt-001-open-plan.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-002",
            name="Record a count result",
            description=(
                "Record what the counter saw. The operator is the authenticated caller, "
                "never a name in the payload, and the response stays blind: it returns "
                "the observed quantity and round, never the book quantity or the "
                "difference. Creates the variance server-side; changes no balance. "
                "A recount is a new round for this item only: earlier rounds are kept, "
                "their variance and any approved-but-unposted adjustment are superseded. "
                "An empty-location check item records 0 with no identity; stock found "
                "where the plan did not expect it must name a real stock identity."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id", "location_id", "counted_qty", "command_ref"],
                "additionalProperties": False,
                "properties": {
                    "plan_id": _PLAN_ID,
                    "location_id": _LOCATION_ID,
                    "identity_id": {"type": ["integer", "null"], "minimum": 1},
                    "counted_qty": _QTY_STR,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "uom": {"type": "string", "maxLength": 16},
                    "evidence_ref": {"type": "string", "maxLength": 200},
                    "recount": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["result_id", "counted_qty", "round"],
                "properties": {
                    "result_id": {"type": "integer"},
                    "counted_qty": {"type": "string"},
                    "uom": {"type": ["string", "null"]},
                    "round": {"type": "integer"},
                    "state": {"type": "string"},
                },
            },
            contract_version="2.0.0",
            preconditions=(
                "the location is in scope for the plan",
                "the plan is not posted/closed/cancelled",
                "the caller is the assigned counter when the task has been assigned",
            ),
            permissions=("count.execute",),
            effects=("write:count_result",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref (a repeated scan is a replay)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "COUNT_RULE_VIOLATION",
                         "TASK_STATE_INVALID", "SCOPE_VIOLATION"),
            audit_events=("count.recorded",),
            documentation_ref="help/capabilities/cap-cnt-002-record-count.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-003",
            name="Review a variance",
            description=(
                "Record the reviewer's conclusion, reason and evidence. The reviewer is "
                "the authenticated caller and must differ from the counter (separation "
                "of duties); a non-zero variance needs a recorded reason. Accepting a "
                "difference makes the variance adjustable; a matching count (delta 0) "
                "is settled by the review; rejecting requires a recount. No stock moves."
            ),
            input_schema={
                "type": "object",
                "required": ["variance_id"],
                "additionalProperties": False,
                "properties": {
                    "variance_id": _PLAN_ID,
                    "reason_code": {"type": "string", "minLength": 1, "maxLength": 64},
                    "evidence_ref": {"type": "string", "maxLength": 200},
                    "accept": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["variance_id", "state"],
                "properties": {
                    "variance_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "delta": {"type": "string"},
                },
            },
            preconditions=("the variance is open",),
            contract_version="2.0.0",
            permissions=("count.review",),
            effects=("write:count_variance",),
            side_effect_level=SideEffect.WRITE,
            idempotency="state-guarded (a reviewed variance cannot be re-reviewed)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "COUNT_RULE_VIOLATION", "SCOPE_VIOLATION"),
            audit_events=("count.variance_reviewed",),
            documentation_ref="help/capabilities/cap-cnt-003-review.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-009",
            name="Approve an adjustment (authorised)",
            description=(
                "Create the approved adjustment instruction for a reviewed "
                "variance. High risk: requires a verified approval grant covering "
                "this variance and delta, from an approver independent of both the "
                "counter and the reviewer. Approving does not post."
            ),
            input_schema={
                "type": "object",
                "required": ["variance_id", "command_ref", "reason"],
                "additionalProperties": False,
                "properties": {
                    "variance_id": _PLAN_ID,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["adjustment_id", "state"],
                "properties": {
                    "adjustment_id": {"type": "integer"},
                    "variance_id": {"type": "integer"},
                    "qty_delta": {"type": "string"},
                    "state": {"type": "string"},
                    "approval_grant_id": {"type": "string"},
                },
            },
            preconditions=(
                "the variance is reviewed and has a non-zero delta",
                "a verified approval grant covers it",
            ),
            permissions=("count.approve",),
            contract_version="1.1.0",
            effects=("write:count_adjustment",),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="per variance (one adjustment per variance)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "COUNT_RULE_VIOLATION"),
            audit_events=("count.adjustment_approved",),
            approval_scope_fields=("variance_id",),
            documentation_ref="help/capabilities/cap-cnt-009-approve.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-010",
            name="Post a count adjustment",
            description=(
                "Apply an approved adjustment through the single posting engine: "
                "one immutable ledger row with movement_type count_adjustment "
                "(carrying the identity's container when it has one, and re-checking "
                "its load limits). Replaying the same adjustment changes nothing. "
                "Refuses while another hold (incident/quality) or a reservation "
                "protects the stock, and when the container is not at the counted "
                "location: counting never bypasses another protection."
            ),
            input_schema={
                "type": "object",
                "required": ["adjustment_id"],
                "additionalProperties": False,
                "properties": {"adjustment_id": _PLAN_ID},
            },
            output_schema={
                "type": "object",
                "required": ["adjustment_id", "state"],
                "properties": {
                    "adjustment_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "replayed": {"type": "boolean"},
                    "delta": {"type": "string"},
                },
            },
            preconditions=("the adjustment is approved and not yet posted",),
            permissions=("count.post",),
            effects=("write:stock", "write:count_adjustment"),
            side_effect_level=SideEffect.WRITE,
            contract_version="1.1.0",
            idempotency="by adjustment state and posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "COUNT_RULE_VIOLATION", "CONFLICT"),
            audit_events=("count.adjustment_posted",),
            documentation_ref="help/capabilities/cap-cnt-010-post.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-011",
            name="Close or cancel a count plan",
            description=(
                "Finish the plan and release only the freezes it took. A normal close "
                "refuses while any expected item (including an empty-location check) "
                "is still pending or any active variance is unsettled (open, reviewed, "
                "rejected, or approved-but-unposted). Cancelling needs a reason, keeps "
                "every result, variance, adjustment and posted ledger fact, and never "
                "leaves an untraceable hold behind; incident/quality holds survive."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id"],
                "additionalProperties": False,
                "properties": {
                    "plan_id": _PLAN_ID,
                    "close": {"type": "boolean"},
                    "reason": {"type": "string", "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["plan_id", "state"],
                "properties": {
                    "plan_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "released": {"type": "array"},
                },
            },
            preconditions=("no approved-but-unposted adjustment remains",),
            permissions=("count.write",),
            effects=("write:count_plan", "write:stock_held"),
            side_effect_level=SideEffect.WRITE,
            contract_version="1.1.0",
            idempotency="closing a closed plan returns it unchanged",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "COUNT_RULE_VIOLATION", "CONFLICT"),
            audit_events=("count.plan_closed", "count.plan_cancelled"),
            documentation_ref="help/capabilities/cap-cnt-011-close.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-008",
            name="Query count plan and evidence",
            description=(
                "Read one plan with its scopes, results, variances and adjustments "
                "(grants, approvers, timestamps). Read-only."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id"],
                "additionalProperties": False,
                "properties": {"plan_id": _PLAN_ID},
            },
            output_schema={
                "type": "object",
                "required": ["plan"],
                "properties": {"plan": {"type": "object"}},
            },
            preconditions=("the plan exists",),
            contract_version="1.1.0",
            permissions=("count.read",),
            effects=("read:count",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-cnt-008-query.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-012",
            name="Count worklist (blind execution view)",
            description=(
                "The counter's execution view: the expected items of a plan with their "
                "location and identity facts and the counter's own recorded observations. "
                "Blind by construction - the response never contains a book quantity, a "
                "difference or any variance fact."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "plan_id": _PLAN_ID,
                    "location_id": _LOCATION_ID,
                    "finding_sku": {"type": "string", "minLength": 1, "maxLength": 64},
                    "finding_offset": {"type": "integer", "minimum": 0, "maximum": 2147483647},
                    "only_pending": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "properties": {
                    "plans": {"type": "array"},
                    "plan": {"type": "object"},
                    "progress": {"type": "object"},
                    "items": {"type": "array"},
                    "identities": {"type": "array"},
                    "total": {"type": "integer"},
                    "found": {"type": "array"},
                },
            },
            preconditions=("the plan exists and is authorised for the caller",),
            permissions=("count.execute",),
            effects=("read:count",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "SCOPE_VIOLATION"),
            audit_events=(),
            documentation_ref="help/capabilities/cap-cnt-012-worklist.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-013",
            name="Count progress and accuracy",
            description=(
                "Progress of one plan: expected / counted / pending items, the waiting "
                "queues (recount, review, approval, posting) and accuracy computed from "
                "final effective results only - one row per item however many recounts "
                "it had - reported per unit of measure (units are never mixed)."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id"],
                "additionalProperties": False,
                "properties": {"plan_id": _PLAN_ID},
            },
            output_schema={
                "type": "object",
                "required": ["plan_id", "progress", "waiting", "accuracy"],
                "properties": {
                    "plan_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "progress": {"type": "object"},
                    "waiting": {"type": "object"},
                    "accuracy": {"type": "array"},
                    "accuracy_percent": {"type": ["string", "null"]},
                    "recovery_issue": {"type": ["string", "null"]},
                },
            },
            preconditions=("the plan exists and is authorised for the caller",),
            permissions=("count.read",),
            effects=("read:count",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "SCOPE_VIOLATION"),
            audit_events=(),
            documentation_ref="help/capabilities/cap-cnt-013-progress.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-014",
            name="Assign a count task",
            description=(
                "Hand a counting plan to an active user with count.execute who is authorised "
                "for the plan's warehouse and owners. The assignee is validated against "
                "the identity master, not taken as free text; the actor and time are "
                "recorded."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id", "assignee"],
                "additionalProperties": False,
                "properties": {
                    "plan_id": _PLAN_ID,
                    "assignee": {"type": "string", "minLength": 1, "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["plan_id", "assigned_to", "state"],
                "properties": {
                    "plan_id": {"type": "integer"},
                    "assigned_to": {"type": "string"},
                    "assigned_by": {"type": ["string", "null"]},
                    "state": {"type": "string"},
                },
            },
            preconditions=("the plan is counting", "the assignee is an active authorised user"),
            permissions=("count.write",),
            effects=("write:count_plan",),
            side_effect_level=SideEffect.WRITE,
            idempotency="re-assignment replaces the assignee and clears the claim",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "COUNT_RULE_VIOLATION", "SCOPE_VIOLATION"),
            audit_events=("count.task_assigned",),
            documentation_ref="help/capabilities/cap-cnt-014-assign.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-CNT-015",
            name="Claim a count task",
            description=(
                "The authenticated counter claims an unassigned counting task (or the "
                "task already assigned to them) - the claimer is always the caller's own "
                "verified identity. A task assigned to someone else cannot be claimed."
            ),
            input_schema={
                "type": "object",
                "required": ["plan_id"],
                "additionalProperties": False,
                "properties": {"plan_id": _PLAN_ID},
            },
            output_schema={
                "type": "object",
                "required": ["plan_id", "assigned_to"],
                "properties": {
                    "plan_id": {"type": "integer"},
                    "assigned_to": {"type": "string"},
                    "claimed_at": {"type": ["string", "null"]},
                    "state": {"type": "string"},
                },
            },
            preconditions=("the plan is counting", "the task is unassigned or assigned to the caller"),
            permissions=("count.execute",),
            effects=("write:count_plan",),
            side_effect_level=SideEffect.WRITE,
            idempotency="claiming twice by the same principal keeps the first claim time",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "COUNT_RULE_VIOLATION",
                         "SCOPE_VIOLATION"),
            audit_events=("count.task_claimed",),
            documentation_ref="help/capabilities/cap-cnt-015-claim.md",
        )
    )

    # ---------------------------------------------------------- reverse logistics
    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-001",
            name="Create customer return (against a shipment)",
            description=(
                "Register a return that references the shipment line it reverses, "
                "refusing anything beyond what was actually shipped. Creates the "
                "document only; nothing is stocked yet."
            ),
            input_schema={
                "type": "object",
                "required": ["order_no", "warehouse_id", "owner_id", "lines"],
                "additionalProperties": False,
                "properties": {
                    "order_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": _LOCATION_ID,
                    "owner_id": _IDENTITY_ID,
                    "shipment_id": _RECEIPT_ID,
                    "customer_ref": {"type": "string", "maxLength": 120},
                    "note": {"type": "string", "maxLength": 500},
                    "lines": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["product_id", "qty"],
                            "additionalProperties": False,
                            "properties": {
                                "product_id": _IDENTITY_ID,
                                "qty": _QTY_STR,
                                "uom": {"type": "string", "maxLength": 16},
                                "shipment_line_id": _RECEIPT_ID,
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["return_order_id", "state"],
                "properties": {
                    "return_order_id": {"type": "integer"},
                    "order_no": {"type": "string"},
                    "state": {"type": "string"},
                },
            },
            preconditions=(
                "the referenced shipment is shipped",
                "the returned quantity does not exceed the shipped quantity",
            ),
            permissions=("return.write",),
            effects=("write:return_order",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by order_no (duplicate → CONFLICT)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "RETURN_RULE_VIOLATION"),
            audit_events=("return.created",),
            documentation_ref="help/capabilities/cap-ret-001-create-return.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-003",
            name="Receive a customer return into quarantine",
            description=(
                "Post the returned goods into a location as QUARANTINE. They are not "
                "available until a quality decision is made. A repeated receipt "
                "number replays without stocking twice."
            ),
            input_schema={
                "type": "object",
                "required": ["return_order_id", "receipt_no", "location_id", "lines"],
                "additionalProperties": False,
                "properties": {
                    "return_order_id": _RECEIPT_ID,
                    "receipt_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "location_id": _LOCATION_ID,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "lot_code": {"type": "string", "maxLength": 64},
                    "evidence_ref": {"type": "string", "maxLength": 200},
                    "lines": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["line_no", "qty"],
                            "additionalProperties": False,
                            "properties": {
                                "line_no": {"type": "integer", "minimum": 1},
                                "qty": _QTY_STR,
                                "lot_code": {"type": "string", "maxLength": 64},
                                "serial_no": {"type": "string", "maxLength": 64},
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["receipt_id", "replayed"],
                "properties": {
                    "receipt_id": {"type": "integer"},
                    "replayed": {"type": "boolean"},
                    "lines": {"type": "array"},
                },
            },
            preconditions=(
                "the return line still has quantity outstanding",
                "the location belongs to the order's warehouse",
            ),
            permissions=("return.receive",),
            effects=("write:stock", "write:return_receipt"),
            side_effect_level=SideEffect.WRITE,
            idempotency="by receipt_no (a replay stocks nothing)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "RETURN_RULE_VIOLATION"),
            audit_events=("return.received",),
            documentation_ref="help/capabilities/cap-ret-003-receive-return.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-005",
            name="Quality decision (quarantine → available/blocked)",
            description=(
                "Change the quality status of received stock as a conserving identity "
                "transition: the old identity's history stays, a paired movement "
                "creates the new one. Optional inspection records full, fixed or percentage sampling."
            ),
            input_schema={
                "type": "object",
                "required": ["location_id", "identity_id", "qty", "command_ref"],
                "additionalProperties": False,
                "properties": {
                    "location_id": _LOCATION_ID,
                    "identity_id": _IDENTITY_ID,
                    "qty": _QTY_STR,
                    "command_ref": {"type": "string", "minLength": 8, "maxLength": 64},
                    "inspection": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["method", "sampled", "defective", "report"],
                        "properties": {
                            "method": {"type": "string", "enum": ["full", "fixed", "percent"]},
                            "value": {"type": "string", "maxLength": 21},
                            "sampled": {"type": "string", "maxLength": 21},
                            "defective": {"type": "string", "maxLength": 21},
                            "report": {"type": "string", "minLength": 1, "maxLength": 80},
                        },
                    },
                    "approve": {"type": "boolean"},
                    "reason": {"type": "string", "maxLength": 200},
                },
            },
            output_schema={
                "type": "object",
                "required": ["from_identity_id", "to_identity_id", "quality_status"],
                "properties": {
                    "from_identity_id": {"type": "integer"},
                    "to_identity_id": {"type": ["integer", "null"]},
                    "qty": {"type": "string"},
                    "inspection": {"type": ["object", "null"]},
                    "quality_status": {"type": "string"},
                },
            },
            preconditions=(
                "the identity holds at least the quantity at that location",
                "no live reservation or freeze sits on it",
            ),
            permissions=("return.quality",),
            effects=("write:stock",),
            side_effect_level=SideEffect.WRITE,
            idempotency="per posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "RETURN_RULE_VIOLATION", "STOCK_UOM_MISMATCH"),
            audit_events=("return.quality_released", "return.quality_blocked"),
            documentation_ref="help/capabilities/cap-ret-005-quality-decision.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-002",
            name="Create and post a supplier return",
            description=(
                "Send stock back to a supplier against the receipt it came from. "
                "Requires a verified approval grant; posting is a new negative "
                "movement, never a deletion."
            ),
            input_schema={
                "type": "object",
                "required": ["doc_no", "warehouse_id", "lines", "reason"],
                "additionalProperties": False,
                "properties": {
                    "doc_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": _LOCATION_ID,
                    "receipt_id": _RECEIPT_ID,
                    "source_ref": {"type": "string", "maxLength": 64},
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                    "staged": {"type": "boolean"},
                    "post": {"type": "boolean"},
                    "lines": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["identity_id", "location_id", "qty"],
                            "additionalProperties": False,
                            "properties": {
                                "identity_id": _IDENTITY_ID,
                                "location_id": _LOCATION_ID,
                                "qty": _QTY_STR,
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["document_id", "state"],
                "properties": {
                    "document_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "lines": {"type": "array"},
                },
            },
            preconditions=(
                "the stock exists at the named locations",
                "a verified approval grant covers this document",
            ),
            permissions=("return.supplier",),
            effects=("write:stock", "write:reverse_document"),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="by doc_no and per-line posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "RETURN_RULE_VIOLATION"),
            audit_events=("reverse.created", "reverse.approved", "reverse.posted"),
            # A reverse document is created by the call that needs the approval, so
            # the database id cannot be bound beforehand: the subject is the document
            # number, the action and the SHA-256 of the business facts (W4-5 batch 2).
            approval_scope_fields=("doc_no", "action", "digest"),
            documentation_ref="help/capabilities/cap-ret-002-supplier-return.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-004",
            name="Scrap stock (authorised)",
            description=(
                "Destroy stock with a reason and an approval. Approval and posting "
                "are separate steps; a refused approval leaves stock untouched."
            ),
            input_schema={
                "type": "object",
                "required": ["doc_no", "warehouse_id", "lines", "reason"],
                "additionalProperties": False,
                "properties": {
                    "doc_no": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": _LOCATION_ID,
                    "reason": {"type": "string", "minLength": 3, "maxLength": 200},
                    "post": {"type": "boolean"},
                    "lines": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "required": ["identity_id", "location_id", "qty"],
                            "additionalProperties": False,
                            "properties": {
                                "identity_id": _IDENTITY_ID,
                                "location_id": _LOCATION_ID,
                                "qty": _QTY_STR,
                            },
                        },
                    },
                },
            },
            output_schema={
                "type": "object",
                "required": ["document_id", "state"],
                "properties": {
                    "document_id": {"type": "integer"},
                    "state": {"type": "string"},
                    "lines": {"type": "array"},
                },
            },
            preconditions=(
                "the stock exists at the named locations",
                "a verified approval grant covering this scrap document",
            ),
            permissions=("return.scrap",),
            effects=("write:stock", "write:reverse_document"),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="by doc_no and per-line posting command ref",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR", "CONFLICT", "RETURN_RULE_VIOLATION"),
            audit_events=("reverse.created", "reverse.approved", "reverse.posted", "incident.post", "reverse.scrap"),
            # The subject binds the document, action and digest before creation.
            approval_scope_fields=("doc_no", "action", "digest"),
            documentation_ref="help/capabilities/cap-ret-004-scrap.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-RET-006",
            name="Query return and reverse documents",
            description=(
                "Read a return with its receipts and recorded variances, or a reverse "
                "document with its approval and posting facts. Read-only."
            ),
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "return_order_id": _RECEIPT_ID,
                    "reverse_document_id": _RECEIPT_ID,
                },
            },
            output_schema={
                "type": "object",
                "required": ["kind"],
                "properties": {"kind": {"type": "string"}, "document": {"type": "object"}},
            },
            preconditions=("the document exists",),
            permissions=("return.read",),
            effects=("read:return",),
            side_effect_level=SideEffect.READ,
            idempotency="natural (read-only)",
            completion_semantics=Completion.SYNC,
            error_codes=("VALIDATION_ERROR",),
            audit_events=(),
            documentation_ref="help/capabilities/cap-ret-006-query.md",
        )
    )

    registry.register(
        CapabilityContract(
            capability_id="CAP-AUD-003",
            name="Business status and execution history",
            description=(
                "The life of a business object: task state transitions with their timestamps, "
                "line executions and evidence, takeover steps, and the append-only audit trail. "
                "Reads stored facts only; a missing link is reported as unknown."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id", "owner_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["task_history", "identity_history", "document_history"],
                    },
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "task_id": {"type": "integer"},
                    "identity_id": {"type": "integer"},
                    "document_type": {"type": "string", "maxLength": 32},
                    "document_id": {"type": ["integer", "string"], "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the object is inside the caller's data scope",),
            permissions=("stock.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-aud-003-history.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-AUD-004",
            name="Original and compensating command trace",
            description=(
                "Which command produced a movement, which command reversed it, and vice versa. "
                "The link is the stored compensates_command_id, so it survives renames and "
                "translated notes; commands without a recorded counterpart say so plainly."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id", "owner_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["command_pair", "task_compensations"],
                    },
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "command_ref": {"type": "string", "maxLength": 64},
                    "task_id": {"type": "integer"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the command or task is inside the caller's data scope",),
            permissions=("stock.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-aud-004-compensation.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-IE-005",
            name="Cross-warehouse receipt and return to source",
            description=(
                "Receive a cross-warehouse delivery in parts or in full, declare the "
                "remainder short with its reason, close the order on real posted facts, or "
                "return the goods to their source. Arrival, confirmation and posting stay "
                "separate steps."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["receive", "declare_short", "close", "variances", "return_remaining"]},
                    "source_code": {"type": "string", "minLength": 1, "maxLength": 64},
                    "warehouse_id": {"type": "integer"},
                    "order_id": {"type": "integer"},
                    "task_id": {"type": "integer"},
                    "line_no": {"type": "integer", "minimum": 1},
                    "qty": _QTY_STR,
                    "reason": {"type": "string", "maxLength": 200},
                    "note": {"type": "string", "maxLength": 500},
                    "evidence": {"type": "array", "items": {"type": "object"}},
                    "final": {"type": "boolean"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"}, "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the task belongs to the caller's warehouses",),
            permissions=("task.execute", "task.post"),
            effects=("write:task_execution", "write:stock"),
            side_effect_level=SideEffect.WRITE,
            idempotency="by task line and quantity (a repeated arrival is refused)",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "TASK_STATE_INVALID", "TRANSIT_RULE_VIOLATION"],
            audit_events=["transfer.short_arrival", "transfer.completed", "transfer.returned"],
            documentation_ref="help/capabilities/cap-ie-005-cross-warehouse.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-008",
            name="Reservations follow the stock",
            description=(
                "See which claims sit on which stock, and verify that every reservation "
                "still has the stock it claims. A reservation is never moved by editing a "
                "number: it follows a real movement, or the invariant reports it."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id", "owner_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string", "enum": ["list", "verify"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "identity_id": {"type": "integer"},
                    "location_id": {"type": "integer"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"}, "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("stock.read", "stock.reconcile"),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-inv-008-reservations.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-INV-011",
            name="In-transit stock management",
            description=(
                "List and inspect stock that is committed but not arrived: source, "
                "destination, quantity, how long it has been travelling, and the facts "
                "needed to diagnose it. A long transit is a question, never a conclusion."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string", "enum": ["list", "detail", "diagnose"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "order_id": {"type": "integer"},
                    "task_id": {"type": "integer"},
                    "transit_id": {"type": "integer"},
                    "hu_id": {"type": "integer"},
                    "identity_id": {"type": "integer"},
                    "state": {"type": "string", "maxLength": 24},
                    "include_closed": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"}, "rows": {"type": "array"},
                               "result": {"type": "object"}},
            },
            preconditions=("the in-transit record touches the caller's warehouse",),
            permissions=("task.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-inv-011-in-transit.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-002",
            name="Task and document lifecycle",
            description=(
                "The life of a task next to the life of the document it serves: state "
                "timestamps, executions, and whether the document state agrees with what "
                "was really posted. Confirmed is not posted, and neither is arrived."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id", "owner_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["task", "document", "evidence", "takeovers"]},
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "task_id": {"type": "integer"},
                    "order_id": {"type": "integer"},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"}, "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("task.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-task-002-lifecycle.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-TASK-005",
            name="Execution evidence, takeovers and loss handling",
            description=(
                "Execution evidence and the takeover chain for a task, plus the only path "
                "that may call stock lost: declare a suspected loss (no stock change), "
                "write it off with a high-risk approval, or recover the units when they "
                "are found."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "task_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["mark_lost", "write_off_loss", "restore_loss"]},
                    "task_id": {"type": "integer"},
                    "reason": {"type": "string", "maxLength": 200},
                    "location_id": {"type": "integer"},
                    "qty": _QTY_STR,
                    "approval_token": {"type": "string", "maxLength": 64},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"}, "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the task is inside the caller's data scope",),
            permissions=("task.execute", "task.read"),
            effects=("write:stock", "write:task_execution"),
            side_effect_level=SideEffect.HIGH_RISK,
            idempotency="by task and action (a written-off line cannot be written off twice)",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "TASK_STATE_INVALID", "TRANSIT_RULE_VIOLATION",
                         "CONFLICT"],
            audit_events=["transit.loss_confirmed", "transit.loss_written_off",
                          "transit.loss_recovered"],
            approval_scope_fields=("task_id", "task_no", "action", "loss_digest"),
            documentation_ref="help/capabilities/cap-task-005-evidence-loss.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-RPT-001",
            name="Operations overview",
            description=(
                "The console's front page, answered from the business tables: stock, open "
                "receipts, open tasks by kind, open outbound orders, in-transit records, "
                "position discrepancies, pending approvals and protected quantity, each "
                "with a bounded sample of the real rows. Read-only and scope-filtered."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer"},
                    "owner_id": {"type": "integer"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
            },
            output_schema={
                "type": "object",
                "required": ["action"],
                "properties": {"action": {"type": "string"},
                               "result": {"type": "object"},
                               "rows": {"type": "array"}},
            },
            preconditions=("the scope is inside the caller's data scope",),
            permissions=("stock.read", "task.read", "inbound.read", "outbound.read"),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-rpt-001-overview.md",
        )
    )
    # ------------------------------------------------------------ Warehouse Designer
    # P0006.2 product contracts. They are counted separately from the 75 standard business
    # capabilities: the Designer is an implementation tool, not a new core business capability.
    _DSN_PHYSICAL = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "length_cm": {"type": "string"},
            "width_cm": {"type": "string"},
            "height_cm": {"type": "string"},
            "max_volume_l": {"type": "string"},
        },
    }
    _DSN_COMMON = {
        "zone_code": {"type": "string", "maxLength": 32},
        "zone_name": {"type": "string", "maxLength": 120},
        "zone_kind": {"type": "string", "maxLength": 32},
        "location_code_template": {"type": "string", "maxLength": 64},
        "storage_mode": {"type": "string", "enum": ["fixed", "random", "mixed"]},
        "location_kind": {"type": "string", "enum": ["bulk", "shelf", "pickface"]},
        "mixing": {"type": "string", "enum": ["mixed", "single_sku", "single_batch"]},
        "access": {"type": "string", "enum": ["ground", "step", "forklift"]},
        "pick_sequence": {"type": "integer", "minimum": 0},
        "exclusions": {"type": "array", "items": {"type": "object"}},
        "capacity": {"type": "string"},
        "capacity_uom": {"type": "string", "maxLength": 16},
        "max_weight": {"type": "string"},
        "location_type_id": {"type": "integer", "minimum": 1},
        "physical": _DSN_PHYSICAL,
        "aisles": {"type": "integer", "minimum": 1, "maximum": 200},
        "racks_per_aisle": {"type": "integer", "minimum": 1, "maximum": 200},
        "levels_per_rack": {"type": "integer", "minimum": 1, "maximum": 50},
        "slots_per_level": {"type": "integer", "minimum": 1, "maximum": 200},
        "start_x_m": {"type": "string"},
        "start_y_m": {"type": "string"},
        "direction": {"type": "string", "enum": ["x", "y"]},
        "aisle_width_m": {"type": "string"},
        "rack_spacing_m": {"type": "string"},
        "rack_length_m": {"type": "string"},
        "rack_depth_m": {"type": "string"},
        "slot_length_m": {"type": "string"},
        "level_height_m": {"type": "string"},
        "aisle_code_template": {"type": "string", "maxLength": 64},
        "rack_code_template": {"type": "string", "maxLength": 64},
        "start_index": {"type": "integer", "minimum": 1, "maximum": 100000},
        "boundary": {"type": "array", "items": {"type": "array"}},
        "lanes": {"type": "array", "items": {"type": "object"}},
        "exclusions": {"type": "array", "items": {"type": "object"}},
        "pallet_length_m": {"type": "string"},
        "pallet_width_m": {"type": "string"},
        "gap_m": {"type": "string"},
        "max_layers": {"type": "integer", "minimum": 1, "maximum": 20},
        "stack_max_weight": {"type": "string"},
        "layer_weight_limit": {"type": "string"},
        "codes": {"type": "array", "items": {"type": "string"}},
        "changes": {"type": "object"},
        "zone_id": {"type": "integer", "minimum": 1},
        "target_zone_code": {"type": "string", "maxLength": 32},
        "offset_x_m": {"type": "string"},
        "offset_y_m": {"type": "string"},
        "draft_id": {"type": "integer", "minimum": 1},
        "rows": {"type": "array", "items": {"type": "object"}},
    }
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-001",
            name="Warehouse structure read",
            description=(
                "The real structure of one warehouse (zones, aisles, racks, levels) plus a "
                "paged slice of locations with coordinates, dimensions and physical attributes. "
                "Scope-filtered in SQL; counts come from the same predicate."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "zone_id": {"type": "integer", "minimum": 1},
                    "aisle_id": {"type": "integer", "minimum": 1},
                    "rack_id": {"type": "integer", "minimum": 1},
                    "level_no": {"type": "integer", "minimum": 1},
                    "search": {"type": "string", "maxLength": 64},
                    "offset": {"type": "integer", "minimum": 0, "maximum": 100000},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 2000},
                },
            },
            output_schema={"type": "object",
                           "required": ["counts", "locations", "filtered", "loaded"]},
            preconditions=("the warehouse is inside the caller's scope",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-001-structure.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-002",
            name="Design preview",
            description=(
                "Server-side design preview and validation: parametric rack grids, floor areas "
                "with stacking and lanes, bulk edits and area copies. Returns the exact objects "
                "that would be written, the counts and every conflict against existing facts. "
                "Writes nothing."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id", "kind"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "kind": {"type": "string",
                             "enum": ["rack_grid", "floor_area", "bulk_edit", "duplicate_area"]},
                    **_DSN_COMMON,
                },
            },
            output_schema={"type": "object", "required": ["objects", "conflicts", "counts"]},
            preconditions=("the warehouse is inside the caller's scope and enabled",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-002-preview.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-003",
            name="Design apply",
            description=(
                "Apply a previewed design in one transaction: creates the real zone, aisle, rack "
                "and location rows (coordinates, dimensions, physical limits, stack positions), "
                "or performs the bulk edit / area copy / spreadsheet batch. Re-validates against "
                "the database first; any conflict aborts the whole application."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id", "kind"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "kind": {"type": "string",
                             "enum": ["rack_grid", "floor_area", "bulk_edit", "duplicate_area",
                                      "excel"]},
                    "command_ref": {"type": "string", "maxLength": 64},
                    "plan_digest": {"type": "string", "maxLength": 64},
                    "content_base64": {"type": "string"},
                    "row_numbers": {"type": "array", "maxItems": 20000,
                                    "items": {"type": "integer", "minimum": 1}},
                    "batch_digest": {"type": "string", "maxLength": 64},
                    **_DSN_COMMON,
                },
            },
            output_schema={"type": "object", "required": ["created", "counts"]},
            preconditions=("a fresh preview of the same facts reports no conflict",),
            permissions=("designer.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
            audit_events=("designer.applied", "designer.excel_applied"),
            documentation_ref="help/capabilities/cap-dsn-003-apply.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-004",
            name="Design drafts and underlays (read)",
            description=(
                "List and read saved canvas drafts and DXF underlays. Read-only: saving, "
                "discarding and persisting an underlay are CAP-DSN-009. Drafts are working "
                "material - never a location, a capacity or an availability fact."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string", "enum": ["list", "get", "list_backgrounds"]},
                    "draft_id": {"type": "integer", "minimum": 1},
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "kind": {"type": "string",
                             "enum": ["rack_grid", "floor_area", "bulk_edit", "excel", "dxf"]},
                },
            },
            output_schema={"type": "object", "required": ["action"]},
            preconditions=("the warehouse is inside the caller's scope",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-004-drafts.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-005",
            name="Designer spreadsheet exchange",
            description=(
                "Download a real .xlsx template, export the current configuration, preview an "
                "import row by row (create/update plus blocking errors with their spreadsheet row "
                "number) and apply it atomically. A batch with any blocking error writes "
                "nothing. Stock, holds and task state are never importable."
            ),
            input_schema={
                "type": "object",
                "required": ["action", "warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["template", "export", "import_preview", "import_apply"]},
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "zone_id": {"type": "integer", "minimum": 1},
                    "rows": {"type": "array", "maxItems": 20000,
                             "items": {"type": "object"}},
                    "row_numbers": {"type": "array", "maxItems": 20000,
                                    "items": {"type": "integer", "minimum": 1}},
                    "batch_digest": {"type": "string", "maxLength": 64},
                    "content_base64": {"type": "string"},
                    "content_base64": {"type": "string"},
                },
            },
            output_schema={"type": "object", "required": ["action"]},
            preconditions=("the warehouse is inside the caller's scope; a batch is atomic",),
            permissions=("designer.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref for apply; read-only otherwise",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
            audit_events=("designer.excel_applied", "designer.excel_exported"),
            documentation_ref="help/capabilities/cap-dsn-005-excel.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-006",
            name="DXF underlay parsing",
            description=(
                "Parse a DXF into normalised 2D geometry in metres with its layers, detected unit "
                "and bounds, so an operator can calibrate a scale and trace business zones over "
                "it. Only a bounded set of geometry types is read; nothing in the file is "
                "executed."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id", "content_base64"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "content_base64": {"type": "string"},
                    "unit_override": {"type": "string",
                                      "enum": ["mm", "cm", "m", "in", "ft", "unitless"]},
                    "scale": {"type": "string"},
                    "name": {"type": "string", "maxLength": 120},
                },
            },
            output_schema={"type": "object", "required": ["layers", "entities", "bounds"]},
            preconditions=("the uploaded DXF is bounded in size and contains 2D geometry",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-006-dxf.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-007",
            name="Designer occupancy view",
            description=(
                "What is really in each location: on-hand per unit, reserved and held quantity, "
                "HU codes, quality state, stack layers and capacity usage. Reads existing "
                "stock/HU/hold facts inside the caller's warehouse and owner authority; unknown "
                "capacity stays unknown."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "zone_id": {"type": "integer", "minimum": 1},
                    "owner_id": {"type": "integer", "minimum": 1},
                    "offset": {"type": "integer", "minimum": 0, "maximum": 100000},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 2000},
                },
            },
            output_schema={"type": "object", "required": ["rows", "total", "page"]},
            preconditions=("a scoped caller holds both warehouse and owner authority",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-007-occupancy.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-008",
            name="Location labels",
            description=(
                "Code 128 labels for real location codes: the encoded value is the location code "
                "itself, so a scanned label identifies the same object the API does. Select by "
                "explicit codes, or by zone/rack to label a whole shelf in one batch."
            ),
            input_schema={
                "type": "object",
                "required": ["warehouse_id"],
                "additionalProperties": False,
                "properties": {
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "codes": {"type": "array", "maxItems": 500,
                              "items": {"type": "string", "maxLength": 64}},
                    "zone_id": {"type": "integer", "minimum": 1},
                    "rack_id": {"type": "integer", "minimum": 1},
                    "copies": {"type": "integer", "minimum": 1, "maximum": 50},
                },
            },
            output_schema={"type": "object", "required": ["labels"]},
            preconditions=("every code names a real location in this warehouse",),
            permissions=("designer.read",),
            effects=[],
            side_effect_level=SideEffect.READ,
            idempotency="read-only",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
            audit_events=[],
            documentation_ref="help/capabilities/cap-dsn-008-labels.md",
        )
    )
    registry.register(
        CapabilityContract(
            capability_id="CAP-DSN-009",
            name="Design drafts, underlays and withdrawal (write)",
            description=(
                "Persist design working material and withdraw configurations: save/discard canvas "
                "drafts, store a parsed DXF underlay, and retire (or delete, when provably empty) "
                "resources a design created. Drafts are working material; withdrawal only touches "
                "resources with no stock, no holds and no task history."
            ),
            input_schema={
                "type": "object",
                "required": ["action"],
                "additionalProperties": False,
                "properties": {
                    "action": {"type": "string",
                               "enum": ["save", "discard", "save_background", "withdraw"]},
                    "draft_id": {"type": "integer", "minimum": 1},
                    "warehouse_id": {"type": "integer", "minimum": 1},
                    "kind": {"type": "string",
                             "enum": ["rack_grid", "floor_area", "bulk_edit", "excel", "dxf"]},
                    "name": {"type": "string", "maxLength": 120},
                    "payload": {"type": "object"},
                    "codes": {"type": "array", "maxItems": 5000,
                              "items": {"type": "string", "maxLength": 64}},
                    "mode": {"type": "string", "enum": ["retire", "delete"]},
                    "reason": {"type": "string", "maxLength": 255},
                },
            },
            output_schema={"type": "object", "required": ["action"]},
            preconditions=("the warehouse is inside the caller's scope",
                           "withdrawal refuses resources with stock, holds or history"),
            permissions=("designer.write",),
            effects=("write:masterdata",),
            side_effect_level=SideEffect.WRITE,
            idempotency="by command_ref for withdraw; by payload for drafts",
            completion_semantics=Completion.SYNC,
            error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
            audit_events=("designer.draft_saved", "designer.withdrawn"),
            documentation_ref="help/capabilities/cap-dsn-009-design-write.md",
        )
    )

    _register_product_surfaces(registry)
    _register_config_surfaces(registry)
    from factoryflow.capabilities.document_review import register as register_reviews

    from factoryflow.capabilities.fulfilment import register as register_fulfilment

    register_reviews(registry)
    from factoryflow.capabilities.production import register as register_production
    register_production(registry)
    from factoryflow.capabilities.incidents import register as register_incidents
    register_incidents(registry)
    from factoryflow.capabilities.reverse import register as register_reverse
    register_reverse(registry)
    from factoryflow.capabilities import printing, task_roster
    printing.register(registry)
    task_roster.register(registry)
    from factoryflow.capabilities import alerts, integration, intelligence
    from factoryflow.capabilities import metrics
    metrics.register(registry)
    alerts.register(registry)
    integration.register(registry)
    intelligence.register(registry)
    from factoryflow.capabilities.protection import register as register_protection
    register_protection(registry)
    register_fulfilment(registry)
    from factoryflow.capabilities.disposition import register as register_disposition

    register_disposition(registry)
    from factoryflow.capabilities.dispatch import register as register_dispatch

    register_dispatch(registry)
    from factoryflow.capabilities.putback import register as register_putback

    register_putback(registry)
    from factoryflow.capabilities.receipt_close import register as register_close

    register_close(registry)
    from factoryflow.capabilities.arrival import register as register_arrival

    register_arrival(registry)
    return registry


# --------------------------------------------------------------------------- P0006.3 surfaces
#: The product query surfaces. They are read-only console reads: the standard contracts read one
#: object, these read the *range* an operator is looking at, paged and filtered in SQL. Counted
#: separately (`CAP-WEB-*`), so the 75 standard business capabilities keep their denominator.
_PRODUCT_SURFACES: tuple[tuple[str, str, str, tuple[str, ...], str], ...] = (
    ("CAP-WEB-001", "Inbound document console",
     "Page inbound orders and receipts with real progress (expected / arrived / accepted per unit "
     "of measure, open variances, pending putaway). Read-only.",
     ("inbound.read",), "help/capabilities/cap-web-001-inbound-console.md"),
    ("CAP-WEB-002", "Outbound document console",
     "Page outbound orders with allocation, pick, staging and shipment progress, plus their "
     "shipments. Read-only.",
     ("outbound.read",), "help/capabilities/cap-web-002-outbound-console.md"),
    ("CAP-WEB-003", "Stock workbench",
     "Page stock balances with the engine's own availability figures, filterable by warehouse, "
     "zone, location, owner, product, lot, serial, HU, quality status and unit. Read-only.",
     ("stock.read",), "help/capabilities/cap-web-003-stock-workbench.md"),
    ("CAP-WEB-004", "Task centre",
     "Page warehouse tasks with their lines, evidence-derived progress and in-transit state. "
     "Read-only.",
     ("task.read",), "help/capabilities/cap-web-004-task-centre.md"),
    ("CAP-WEB-005", "Counting console",
     "Page count plans with scopes, results, variances and adjustments; other owners' quantities "
     "are filtered out in SQL. Read-only.",
     ("count.read",), "help/capabilities/cap-web-005-counting-console.md"),
    ("CAP-WEB-006", "Returns console",
     "Page customer returns and reverse documents (supplier return / scrap). Read-only.",
     ("return.read",), "help/capabilities/cap-web-006-returns-console.md"),
    ("CAP-WEB-007", "Movement and transfer console",
     "Page transfer orders (including cross-warehouse) with lines, variances and their tasks. "
     "Read-only.",
     ("task.read",), "help/capabilities/cap-web-007-movement-console.md"),
    ("CAP-WEB-008", "Business object picker",
     "Bounded, scope-correct option lists for the console pickers (product, owner, unit, lot, "
     "serial, location, HU, document). Read-only.",
     ("stock.read",), "help/capabilities/cap-web-008-object-picker.md"),
    ("CAP-WEB-009", "Operational reports",
     "Report queries over authoritative facts (balance, ledger, documents, tasks, commands, "
     "approvals, quality transitions), filtered before aggregation and paging. Read-only.",
     ("stock.read",), "help/capabilities/cap-web-009-reports.md"),
)

_PAGE_PROPS = {
    "offset": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
}
_WAREHOUSE_FILTER = {"warehouse_id": {"type": "integer"}}
_OWNER_FILTER = {"owner_id": {"type": "integer"}}


def _surface_schema(extra: dict | None = None) -> dict:
    properties = dict(_PAGE_PROPS)
    properties.update(_WAREHOUSE_FILTER)
    properties.update(extra or {})
    return {"type": "object", "additionalProperties": False, "properties": properties}


#: What each console read returns. Declared per contract so a response shape cannot drift from
#: what the screen was built against.
_SURFACE_OUTPUTS: dict[str, dict] = {
    "CAP-WEB-001": {"type": "object", "required": ["orders", "receipts", "demand_queue"]},
    "CAP-WEB-002": {"type": "object", "required": ["rows", "total"]},
    "CAP-WEB-003": {"type": "object", "required": ["rows", "total"]},
    "CAP-WEB-004": {"type": "object", "required": ["rows", "total"]},
    "CAP-WEB-005": {"type": "object", "required": ["rows", "total"]},
    "CAP-WEB-006": {"type": "object", "required": ["returns", "reverse_documents"]},
    "CAP-WEB-007": {"type": "object", "required": ["rows", "total"]},
    "CAP-WEB-008": {"type": "object", "required": ["kind", "rows"]},
    "CAP-WEB-009": {"type": "object", "required": ["kind"]},
}


def _register_product_surfaces(registry: CapabilityRegistry) -> None:
    """Register the `CAP-WEB-*` console reads (P0006.3)."""
    schemas = {
        "CAP-WEB-001": _surface_schema({**_OWNER_FILTER,
                                        "receipt_id": _RECEIPT_ID,
                                        "inbound_order_id": _RECEIPT_ID,
                                        "demand_id": {"type": "integer", "minimum": 1},
                                        "queue_search": {"type": "string", "maxLength": 120},
                                        "queue_offset": {"type": "integer", "minimum": 0},
                                        "queue_limit": {"type": "integer", "minimum": 1, "maximum": 200},
                                        # orders and receipts have different state machines
                                        "order_status": {"type": "array",
                                                         "items": {"type": "string"}},
                                        "receipt_status": {"type": "array",
                                                           "items": {"type": "string"}},
                                        "search": {"type": "string"}}),
        "CAP-WEB-002": _surface_schema({**_OWNER_FILTER,
                                        "order_id": {"type": "integer", "minimum": 1},
                                        "status": {"type": "array", "items": {"type": "string"}},
                                        "search": {"type": "string"}}),
        "CAP-WEB-003": _surface_schema({**_OWNER_FILTER,
                                        "identity_id": {"type": "integer", "minimum": 1},
                                        "zone_id": {"type": "integer"},
                                        "location_id": {"type": "integer"},
                                        "product_id": {"type": "integer"},
                                        "lot_code": {"type": "string"},
                                        "serial_no": {"type": "string"},
                                        "hu_code": {"type": "string"},
                                        "quality_status": {"type": "array",
                                                           "items": {"type": "string"}},
                                        "uom": {"type": "string"},
                                        "include_empty": {"type": "boolean"}}),
        "CAP-WEB-004": _surface_schema({**_OWNER_FILTER, "kind": {"type": "array", "items": {"type": "string"}},
                                        "status": {"type": "array", "items": {"type": "string"}},
                                        "assigned_to": {"type": "string"},
                                        "source_type": {"type": "string"},
                                        "search": {"type": "string"},
                                        "open_only": {"type": "boolean"}}),
        "CAP-WEB-005": _surface_schema({"summary_only": {"type": "boolean"},
                                        "status": {"type": "array", "items": {"type": "string"}},
                                        "search": {"type": "string"},
                                        "plan_id": {"type": "integer"}}),
        "CAP-WEB-006": _surface_schema({**_OWNER_FILTER,
                                        "status": {"type": "array", "items": {"type": "string"}},
                                        "kind": {"type": "string"},
                                        "search": {"type": "string"}}),
        "CAP-WEB-007": _surface_schema({"status": {"type": "array", "items": {"type": "string"}},
                                        "kind": {"type": "string"},
                                        "search": {"type": "string"}}),
        "CAP-WEB-008": {
            "type": "object",
            "required": ["kind"],
            "additionalProperties": False,
            "properties": {
                "kind": {"type": "string",
                         "enum": list(__import__("factoryflow.services.query_service",
                                                 fromlist=["PICKER_KINDS"]).PICKER_KINDS)},
                "search": {"type": "string"},
                "warehouse_id": {"type": "integer"},
                "owner_id": {"type": "integer"},
                "object_id": {"type": "integer", "minimum": 1},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
        },
        "CAP-WEB-009": _surface_schema({**_OWNER_FILTER,
                                        "kind": {"type": "string",
                                                 "enum": ["balance", "ledger", "documents",
                                                          "tasks", "commands", "approvals",
                                                          "quality"]},
                                        "product_id": {"type": "integer"},
                                        "location_id": {"type": "integer"},
                                        "movement_type": {"type": "string"},
                                        "date_from": {"type": "string"},
                                        "date_to": {"type": "string"},
                                        "search": {"type": "string"}}),
    }
    closing_writes = (
        ("CAP-WEB-013", "Dispatch an inbound order",
         "Move an inbound order from draft to dispatched so a receipt can be registered against "
         "it. Never moves stock.",
         ("inbound.write",), "write:inbound",
         "help/capabilities/cap-web-013-dispatch-inbound.md",
         {"type": "object", "required": ["inbound_order_id"], "additionalProperties": False,
          "properties": {"inbound_order_id": {"type": "integer", "minimum": 1}}}),
        ("CAP-WEB-014", "Create a pick task from reserved allocations",
         "Create the picking task for an outbound order's reserved allocations, with the staging "
         "location the picked stock goes to. Creates a task; posts nothing.",
         ("task.write",), "write:task",
         "help/capabilities/cap-web-014-create-pick-task.md",
         {"type": "object", "required": ["order_id", "staging_location_id"],
          "additionalProperties": False,
          "properties": {"order_id": {"type": "integer", "minimum": 1},
                         "staging_location_id": {"type": "integer", "minimum": 1},
                         "task_no": {"type": ["string", "null"], "maxLength": 64}}}),
        ("CAP-WEB-015", "Create a transfer order (internal move or cross-warehouse)",
         "Create the movement order: `internal` keeps custody, `cross_warehouse` names a "
         "destination warehouse and becomes in-transit stock. The task and its posting are "
         "separate steps.",
         ("task.write",), "write:task",
         "help/capabilities/cap-web-015-create-transfer-order.md",
         {"type": "object", "required": ["order_no", "warehouse_id", "lines"],
          "additionalProperties": False,
          "properties": {"order_no": {"type": "string", "minLength": 1, "maxLength": 64},
                         "warehouse_id": {"type": "integer", "minimum": 1},
                         "to_warehouse_id": {"type": ["integer", "null"], "minimum": 1},
                         "kind": {"type": "string", "enum": ["internal", "cross_warehouse"]},
                         "reason": {"type": ["string", "null"], "maxLength": 255},
                         "note": {"type": ["string", "null"], "maxLength": 255},
                         "lines": {"type": "array", "minItems": 1, "items": {
                             "type": "object", "additionalProperties": False,
                             "properties": {"identity_id": {"type": "integer"},
                                            "hu_id": {"type": ["integer", "null"]},
                                            "qty": {"type": "string"},
                                            "uom": {"type": "string"},
                                            "from_location_id": {"type": "integer"},
                                            "to_location_id": {"type": "integer"}}}}}}),
        ("CAP-WEB-017", "Create a receiving dock or staging position",
         "Create a `dock` or `staging` location, which the Designer's rack/floor generators "
         "deliberately do not produce. Delegates to the existing location rules.",
         ("masterdata.write",), "write:masterdata",
         "help/capabilities/cap-web-017-dock-location.md",
         {"type": "object", "required": ["warehouse_id", "code"], "additionalProperties": False,
          "properties": {"warehouse_id": {"type": "integer", "minimum": 1},
                         "code": {"type": "string", "minLength": 1, "maxLength": 64},
                         "name": {"type": "string", "maxLength": 120},
                         "kind": {"type": "string",
                                  "enum": ["dock", "staging", "in_transit"]},
                         "zone_id": {"type": ["integer", "null"]}},
          "output": {"location_id": {"type": "integer"}, "code": {"type": "string"},
                     "state": {"type": "string"}}}),
        ("CAP-WEB-016", "Handling-unit lifecycle",
         "Create a handling unit and change its content: load, unload, nest, unnest, split, "
         "merge, repack. Each operation is a conserving identity transition implemented by "
         "`hu_service`; occupancy guards are the service's own and are not relaxed here.",
         ("hu.write",), "write:stock",
         "help/capabilities/cap-web-016-hu-lifecycle.md",
         # audit events are declared below (the HU service records its own relations; this
         # contract's audit line names the business action it performs)
         {"type": "object", "required": ["action"], "additionalProperties": False,
          "properties": {
              "action": {"type": "string",
                         "enum": ["create", "load", "unload", "nest", "unnest", "split",
                                  "merge", "repack"]},
              "command_ref": {"type": "string", "maxLength": 64},
              "hu_id": {"type": "integer", "minimum": 1},
              "new_hu_id": {"type": "integer", "minimum": 1},
              "to_hu_id": {"type": "integer", "minimum": 1},
              "target_hu_id": {"type": "integer", "minimum": 1},
              "parent_hu_id": {"type": "integer", "minimum": 1},
              "source_hu_ids": {"type": "array", "items": {"type": "integer"}},
              "identity_id": {"type": "integer", "minimum": 1},
              "location_id": {"type": "integer", "minimum": 1},
              "qty": {"type": "string"},
              "code": {"type": "string", "maxLength": 64},
              "owner_id": {"type": "integer", "minimum": 1},
              "warehouse_id": {"type": "integer", "minimum": 1},
              "hu_type": {"type": "string", "maxLength": 32},
              "sscc": {"type": ["string", "null"], "maxLength": 32},
              "carrier_id": {"type": ["integer", "null"]},
              "allow_held": {"type": "boolean"},
              "reason": {"type": ["string", "null"], "maxLength": 255}}}),

        ("CAP-WEB-010", "Create shipment from staged bindings",
         "Create the draft shipment that `CAP-OUT-005` then ships, from staging bindings of the "
         "order. Never moves stock by itself: shipping is the posting step.",
         ("outbound.ship",), "write:staging_binding",
         "help/capabilities/cap-web-010-create-shipment.md",
         {"type": "object", "required": ["order_id", "shipment_no", "lines"],
          "additionalProperties": False,
          "properties": {"order_id": {"type": "integer", "minimum": 1},
                         "shipment_no": {"type": "string", "minLength": 1, "maxLength": 64},
                         "carrier_ref": {"type": ["string", "null"], "maxLength": 64},
                         "note": {"type": ["string", "null"], "maxLength": 200},
                         "lines": {"type": "array", "minItems": 1, "items": {
                             "type": "object", "required": ["binding_id", "qty"],
                             "additionalProperties": False,
                             "properties": {"binding_id": {"type": "integer", "minimum": 1},
                                            "qty": {"type": "string", "pattern":
                                                    "^[0-9]+(\\.[0-9]+)?$"}}}}}}),
        ("CAP-WEB-011", "结束本批收货或正常关闭",
         "有后续到货时仅结束本批，未决差异须先处理。终止缺口须另行申请短收审批。",
         ("inbound.receive",), "write:inbound",
         "help/capabilities/cap-web-011-close-receipt.md",
         {"type": "object", "required": ["receipt_id"], "additionalProperties": False,
          "properties": {"receipt_id": {"type": "integer", "minimum": 1},
                         "allow_short": {"type": "boolean"},
                         "finish_batch": {"type": "boolean"},
                         "note": {"type": ["string", "null"], "maxLength": 200}}}),
        ("CAP-WEB-012", "Close a shipped outbound order",
         "Close only after every demand line is fully shipped and reconciled. The "
         "stock was already reduced by shipping.",
         ("outbound.write",), "write:outbound",
         "help/capabilities/cap-web-012-close-outbound.md",
         {"type": "object", "required": ["order_id"], "additionalProperties": False,
          "properties": {"order_id": {"type": "integer", "minimum": 1}}}),
    )
    _AUDIT = {
        "CAP-WEB-010": ("outbound.shipment_created",),
        "CAP-WEB-011": ("inbound.receipt_closed",),
        "CAP-WEB-012": ("outbound.closed",),
        "CAP-WEB-013": ("inbound_order.dispatched",),
        "CAP-WEB-014": ("task.created",),
        "CAP-WEB-015": ("transfer_order.created",),
        "CAP-WEB-016": ("hu.lifecycle",),
        "CAP-WEB-017": ("location.created",),
    }
    for capability_id, name, description, permissions, effect, doc, schema in closing_writes:
        registry.register(
            CapabilityContract(
                capability_id=capability_id,
                name=name,
                description=description,
                input_schema=schema,
                output_schema=({"type": "object", "required": ["state"]} if "output" not in schema
                               else {"type": "object",
                                     "required": list(schema["output"]),
                                     "properties": schema["output"]}),
                preconditions=("the document exists inside the caller's scope",
                               "the document is in a state that allows it"),
                permissions=permissions,
                effects=(effect,),
                side_effect_level=SideEffect.WRITE,
                idempotency="by document state (a closed document returns unchanged)",
                completion_semantics=Completion.SYNC,
                error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
                audit_events=_AUDIT.get(capability_id, ()),
                documentation_ref=doc,
            )
        )

    for capability_id, name, description, permissions, doc in _PRODUCT_SURFACES:
        extra = [] if capability_id == "CAP-WEB-009" else []
        registry.register(
            CapabilityContract(
                capability_id=capability_id,
                name=name,
                description=description,
                input_schema=schemas[capability_id],
                output_schema=_SURFACE_OUTPUTS[capability_id],
                preconditions=(
                    "a verified data scope covers the requested warehouse and owners",
                    "the caller holds the domain read permission",
                ),
                permissions=permissions,
                effects=("read:console",),
                side_effect_level=SideEffect.READ,
                idempotency="natural (read-only)",
                completion_semantics=Completion.SYNC,
                error_codes=["VALIDATION_ERROR", "SCOPE_VIOLATION"],
                audit_events=(),
                documentation_ref=doc,
            )
        )


_CONFIG_SURFACES: tuple[tuple[str, str, str, tuple[str, ...], SideEffect, str], ...] = (
    ("CAP-CFG-001", "Business definitions (read)",
     "List definition groups, the items of one group and one item, with the business label, "
     "source and whether the value is maintainable. Fixed vocabularies come from the program; "
     "configurable categories come from customer rows. Read-only.",
     ("masterdata.read",), SideEffect.READ,
     "help/capabilities/cap-cfg-001-definitions.md"),
    ("CAP-CFG-002", "Business definitions (maintain)",
     "Create, rename, re-sort, disable and enable codes in a configurable group. Fixed "
     "vocabulary has no writable path here; every change carries the version the caller saw.",
     ("config.manage",), SideEffect.WRITE,
     "help/capabilities/cap-cfg-002-definition-maintenance.md"),
    ("CAP-CFG-003", "Master data query",
     "Page and describe master data (products, owners, units, sites, warehouses, zones, "
     "locations, location types, HU types, carriers, partners) under the caller's data scope, "
     "with a stable id or a complete business key. Read-only.",
     ("masterdata.read",), SideEffect.READ,
     "help/capabilities/cap-cfg-003-masterdata-query.md"),
    ("CAP-CFG-004", "Configuration impact preview",
     "Answer whether a physical or behavioural configuration change is safe against the stock, "
     "HUs and open tasks that exist now, and return a digest the write must repeat. Read-only.",
     ("masterdata.write",), SideEffect.READ,
     "help/capabilities/cap-cfg-004-impact-preview.md"),
    ("CAP-CFG-005", "Initialisation templates and checks",
     "List structural templates, preview the zones a template would create in a real warehouse, "
     "and check whether a warehouse can start operating. Read-only.",
     ("masterdata.read",), SideEffect.READ,
     "help/capabilities/cap-cfg-005-onboarding-templates.md"),
    ("CAP-CFG-006", "Apply an initialisation template",
     "Create the selected functional zones in a real warehouse from a previewed digest. It "
     "creates no locations, capacity or stock: the Designer still draws the real warehouse.",
     ("config.manage", "masterdata.write"), SideEffect.WRITE,
     "help/capabilities/cap-cfg-006-apply-template.md"),
    ("CAP-CFG-007", "Business partners (maintain)",
     "Create, rename, enable/disable suppliers, customers and carriers and manage their per-owner "
     "links. Partners are not owners and never grant stock ownership; reading them is CFG-003.",
     ("masterdata.write",), SideEffect.WRITE,
     "help/capabilities/cap-cfg-007-partners.md"),
    ("CAP-CFG-008", "Master data import preview",
     "Validate a normalised batch of master-data rows (products, partners, units, categories), "
     "report create/update/conflict/invalid per row and return the digest the apply must repeat. "
     "Read-only.",
     ("masterdata.write",), SideEffect.READ,
     "help/capabilities/cap-cfg-008-import-preview.md"),
    ("CAP-CFG-009", "Master data import apply",
     "Apply a previewed batch atomically: every row or none, bound to the previewed digest.",
     ("masterdata.write",), SideEffect.WRITE,
     "help/capabilities/cap-cfg-009-import-apply.md"),
)

_CONFIG_TEMPLATE = {"type": "integer", "minimum": 1}


def _config_schemas() -> dict[str, dict]:
    page = {"offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100}}
    return {
        "CAP-CFG-001": {
            "type": "object", "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string",
                           "enum": ["list_groups", "list_items", "describe"]},
                "group": {"type": "string", "maxLength": 64},
                "code": {"type": "string", "maxLength": 64},
                "search": {"type": "string", "maxLength": 120},
                "active": {"type": "boolean"},
                **page,
            },
        },
        "CAP-CFG-002": {
            "type": "object", "additionalProperties": False,
            "required": ["action", "group", "code"],
            "properties": {
                "action": {"type": "string",
                           "enum": ["create", "update", "disable", "enable"]},
                "group": {"type": "string", "maxLength": 64},
                "code": {"type": "string", "maxLength": 64},
                "name": {"type": "string", "maxLength": 120},
                "description": {"type": "string", "maxLength": 400},
                "sort_order": {"type": "integer"},
                "expected_version": {"type": "integer", "minimum": 1},
                "command_ref": {"type": "string", "maxLength": 64},
            },
        },
        "CAP-CFG-003": {
            "type": "object", "additionalProperties": False,
            "required": ["action", "entity"],
            "properties": {
                "action": {"type": "string",
                           "enum": ["list", "describe", "by_ids"]},
                "entity": {"type": "string",
                           "enum": ["product", "owner", "uom", "site", "warehouse", "zone",
                                    "location", "location_type", "hu_type", "carrier",
                                    "partner"]},
                # Read-back of a selection made across pages: stable database ids, answered by
                # the same scoped query (a row the caller may not see is reported, not shown).
                "ids": {"type": "array", "items": {"type": "integer", "minimum": 1},
                        "maxItems": 500},
                "id": {"type": "integer", "minimum": 1},
                "code": {"type": "string", "maxLength": 64},
                "search": {"type": "string", "maxLength": 120},
                "warehouse_id": {"type": "integer", "minimum": 1},
                "owner_id": {"type": "integer", "minimum": 1},
                "parent_id": {"type": "integer", "minimum": 1},
                "active": {"type": "boolean"},
                "roles": {"type": "array", "items": {"type": "string"}},
                **page,
            },
        },
        "CAP-CFG-004": {
            "type": "object", "additionalProperties": False,
            "required": ["entity", "id", "changes"],
            "properties": {
                "entity": {"type": "string",
                           "enum": ["location", "zone", "product", "hu_type",
                                    "location_type"]},
                "id": {"type": "integer", "minimum": 1},
                "changes": {"type": "object"},
                "command_ref": {"type": "string", "maxLength": 64},
            },
        },
        "CAP-CFG-005": {
            "type": "object", "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string",
                           "enum": ["list_templates", "preview", "check"]},
                "template_code": {"type": "string", "maxLength": 64},
                "warehouse_id": {"type": "integer", "minimum": 1},
                "owner_id": {"type": "integer", "minimum": 1},
                "area_codes": {"type": "array", "items": {"type": "string"}},
            },
        },
        "CAP-CFG-006": {
            "type": "object", "additionalProperties": False,
            "required": ["template_code", "warehouse_id", "expected_digest"],
            "properties": {
                "template_code": {"type": "string", "maxLength": 64},
                "warehouse_id": {"type": "integer", "minimum": 1},
                "expected_digest": {"type": "string", "maxLength": 128},
                "area_codes": {"type": "array", "items": {"type": "string"}},
                "command_ref": {"type": "string", "maxLength": 64},
            },
        },
        "CAP-CFG-007": {
            "type": "object", "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {"type": "string",
                           "enum": ["create", "update", "enable", "disable",
                                    "attach_owner", "detach_owner"]},
                "id": {"type": "integer", "minimum": 1},
                "code": {"type": "string", "maxLength": 64},
                "name": {"type": "string", "maxLength": 200},
                "roles": {"type": "array", "items": {"type": "string"}},
                # Not `owner_ids`: the gateway reserves that name for the caller's own data
                # scope, and a payload must never be able to state its scope.
                "linked_owner_ids": {"type": "array",
                                     "items": {"type": "integer", "minimum": 1}},
                "linked_owner_id": {"type": "integer", "minimum": 1},
                "active": {"type": "boolean"},
                "search": {"type": "string", "maxLength": 120},
                "expected_version": {"type": "integer", "minimum": 1},
                "command_ref": {"type": "string", "maxLength": 64},
                **page,
            },
        },
        "CAP-CFG-008": {
            "type": "object", "additionalProperties": False,
            "required": ["dataset"],
            "oneOf": [{"required": ["rows"]}, {"required": ["workbook"]}, {"required": ["template"]}],
            "properties": {
                "dataset": {"type": "string", "enum": ["product", "partner", "uom", "category"]},
                "template": {"const": True},
                "workbook": {"type": "string", "minLength": 1, "maxLength": 1398104},
                "owner_id": {"type": "integer", "minimum": 1},
                "rows": {"type": "array", "items": {"type": "object"}},
                "command_ref": {"type": "string", "maxLength": 64},
            },
        },
        "CAP-CFG-009": {
            "type": "object", "additionalProperties": False,
            "required": ["dataset", "rows", "expected_digest"],
            "properties": {
                "dataset": {"type": "string", "enum": ["product", "partner", "uom", "category"]},
                "rows": {"type": "array", "items": {"type": "object"}},
                "expected_digest": {"type": "string", "maxLength": 128},
                "command_ref": {"type": "string", "maxLength": 64},
            },
        },
    }


_CONFIG_OUTPUTS: dict[str, dict] = {
    "CAP-CFG-001": {"type": "object", "required": ["action"]},
    "CAP-CFG-002": {"type": "object", "required": ["action", "item"]},
    "CAP-CFG-003": {"type": "object", "required": ["action", "entity"]},
    # The version the caller must present on the write is part of the preview answer, and it is
    # the number the digest binds (P0007 review §A3).
    "CAP-CFG-004": {"type": "object",
                    "required": ["allowed", "blockers", "digest", "expected_version"]},
    "CAP-CFG-005": {"type": "object", "required": ["action"]},
    "CAP-CFG-006": {"type": "object", "required": ["warehouse_id", "created"]},
    "CAP-CFG-007": {"type": "object", "required": ["action"]},
    "CAP-CFG-008": {"type": "object", "oneOf": [
        {"required": ["dataset", "rows", "summary", "digest"]},
        {"required": ["dataset", "workbook"]}]},
    "CAP-CFG-009": {"type": "object", "required": ["dataset", "created", "updated"]},
}


#: What each configuration capability really touches. Kept next to the schema so a reviewer
#: reads the contract and its effect in one place.
_CONFIG_EFFECTS: dict[str, tuple[str, ...]] = {
    "CAP-CFG-001": ("read:configuration",),
    "CAP-CFG-002": ("write:configuration",),
    "CAP-CFG-003": ("read:configuration",),
    "CAP-CFG-004": ("read:configuration",),
    "CAP-CFG-005": ("read:configuration",),
    "CAP-CFG-006": ("write:masterdata",),
    "CAP-CFG-007": ("write:masterdata",),
    "CAP-CFG-008": ("read:configuration",),
    "CAP-CFG-009": ("write:masterdata",),
}


def _register_config_surfaces(registry: CapabilityRegistry) -> None:
    """Register the `CAP-CFG-*` foundation configuration surface (P0007)."""
    schemas = _config_schemas()
    for capability_id, name, description, permissions, effect, doc in _CONFIG_SURFACES:
        registry.register(
            CapabilityContract(
                capability_id=capability_id,
                name=name,
                description=description,
                input_schema=schemas[capability_id],
                output_schema=_CONFIG_OUTPUTS[capability_id],
                preconditions=(
                    "the caller holds the declared permission",
                    "the object is inside the caller's verified data scope",
                ),
                permissions=permissions,
                # The handler registry (client.HANDLER_EFFECTS) is the other half of this
                # declaration; a mismatch is a test failure, not a documentation detail.
                effects=_CONFIG_EFFECTS[capability_id],
                side_effect_level=effect,
                idempotency="not applicable (read)" if effect is SideEffect.READ
                else "by document version and digest",
                completion_semantics=Completion.SYNC,
                error_codes=["VALIDATION_ERROR", "CONFLICT", "SCOPE_VIOLATION"],
                audit_events=(),
                documentation_ref=doc,
            )
        )


def _scoped_owner(scope, owner_id: int | None, *, what: str) -> int | None:
    """The owner a query is really about: explicit, or the only one in scope.

    "No owner" must never mean "every owner": a scope covering several owners has to name
    one (P0005.5 B).
    """
    if owner_id is not None:
        scope.assert_owner(owner_id)
        return owner_id
    if scope.is_global:
        return None
    if len(scope.owner_ids) == 1:
        return next(iter(scope.owner_ids))
    raise ValidationError(
        f"a {what} query needs an explicit owner_id when the scope covers several owners")


def _dec_value(value) -> "Decimal":
    from decimal import Decimal as _Decimal

    return value if isinstance(value, _Decimal) else _Decimal(str(value or 0))


def _authorize_owner_or_warehouse(session, scope, order) -> None:
    """A transfer order is of two warehouses; the caller must hold the ones it touches."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.transfer import TransferLine

    scope.assert_warehouse(order.warehouse_id)
    for line in session.scalars(select(TransferLine).where(
            TransferLine.order_id == order.id)).all():
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is not None:
            scope.assert_owner(identity.owner_id)


#: Fields an operator may change, per entity. Codes and parents are identity: they stay.
_EDITABLE = {
    "site": ("name", "timezone"),
    "warehouse": ("name",),
    "zone": ("name", "kind"),
    "location": ("name", "kind", "access", "mixing", "capacity", "capacity_uom",
                 "pick_sequence", "zone_id", "location_type_id"),
    "location_type": ("name", "kind", "allocatable"),
    "owner": ("name",),
    "uom": ("name", "decimals_allowed"),
}


def _apply_structure_update(session, entity: str, row, payload: dict) -> None:
    """Apply only the fields that entity may change, with its own business checks.

    Refusing unknown fields is deliberate: a silent `setattr` loop would let a caller move a
    warehouse to another site or rename a code, which would rewrite history's meaning.
    """
    allowed = _EDITABLE[entity]
    # `id` and `warehouse_id` are addressing keys, not editable fields: the target is resolved by
    # them before this function runs.
    unknown = {key for key in payload
               if key not in allowed
               and key not in ("action", "entity", "code", "id", "warehouse_id")}
    if unknown:
        raise ValidationError(
            f"{entity} cannot be edited in fields {sorted(unknown)}",
            details={"editable": list(allowed)})
    if entity == "uom" and "decimals_allowed" in payload:
        # Turning decimals on for a unit already used by exact integer stock is a data change
        # disguised as configuration; refuse instead of silently reinterpreting quantities.
        used = session.scalar(select(func.count()).select_from(StockBalance).where(
            StockBalance.uom == row.code))
        if used and bool(payload["decimals_allowed"]) != bool(row.decimals_allowed):
            raise ValidationError(
                f"unit {row.code} is already used by stock; decimals_allowed is frozen")
    for field_name in allowed:
        if field_name not in payload:
            continue
        value = payload[field_name]
        if field_name == "capacity" and value is not None:
            from decimal import Decimal

            value = Decimal(str(value))
        if field_name == "kind" and entity == "zone":
            pass  # zone kind is a classification, not a state machine
        setattr(row, field_name, value)
    row.name = (row.name or "").strip() or row.name
    session.flush()


def _structure_row(session, entity: str, row) -> dict:
    """One master-data row, shaped for a real product table (never ids only).

    The folder list needs names and parents to be usable: a table of bare codes forced the
    UI to invent its own joins, which is exactly the second source of truth we avoid.
    """
    base = {"id": row.id, "code": row.code, "active": getattr(row, "active", True)}

    def _clean(value):
        """JSON-safe: decimals become exact strings, everything else keeps its type."""
        from decimal import Decimal as _Decimal

        if isinstance(value, _Decimal):
            return str(value)
        return value
    if entity == "site":
        base.update({"name": row.name, "timezone": getattr(row, "timezone", None)})
    elif entity == "warehouse":
        base.update({"name": row.name, "site_id": row.site_id,
                     "site_code": (session.get(__import__(
                         "factoryflow.domain.masterdata", fromlist=["Site"]).Site,
                         row.site_id).code if row.site_id else None)})
    elif entity == "zone":
        base.update({"name": row.name, "kind": row.kind,
                     "warehouse_id": row.warehouse_id,
                     "warehouse_code": (session.get(__import__(
                         "factoryflow.domain.models", fromlist=["Warehouse"]).Warehouse,
                         row.warehouse_id).code if row.warehouse_id else None)})
    elif entity == "location":
        base.update({"name": row.name, "kind": row.kind, "access": row.access,
                     "mixing": row.mixing, "warehouse_id": row.warehouse_id,
                     "zone_id": row.zone_id, "location_type_id": row.location_type_id,
                     "pick_sequence": int(getattr(row, "pick_sequence", 0) or 0),
                     "capacity": None if getattr(row, "capacity", None) is None
                     else str(row.capacity),
                     "capacity_uom": getattr(row, "capacity_uom", None),
                     # The physical limits an operator configures must be readable back.
                     "max_weight": None if getattr(row, "max_weight", None) is None
                     else str(row.max_weight),
                     "max_volume_l": None if getattr(row, "max_volume_l", None) is None
                     else str(row.max_volume_l),
                     "storage_mode": getattr(row, "storage_mode", None)})
    elif entity == "location_type":
        base.update({"name": row.name, "kind": row.kind,
                     "allocatable": getattr(row, "allocatable", True)})
    elif entity == "owner":
        base.update({"name": row.name})
    elif entity == "uom":
        base.update({"name": row.name,
                     "decimals_allowed": getattr(row, "decimals_allowed", False)})
    return {key: _clean(value) for key, value in base.items()}


def _parse_moment(value):
    """Parse an ISO timestamp argument, refusing anything ambiguous."""
    if value is None or value == "":
        return None
    from datetime import datetime as _dt

    try:
        return _dt.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"invalid timestamp {value!r}") from exc


# ------------------------------------------------------------------ handlers
def make_handlers(session: Session, *, scope=None, principal: str | None = None, context=None,
                  permissions: frozenset[str] | set[str] | None = None
                  ) -> dict[str, callable]:
    """Deterministic handlers used by the test client (no LLM involved).

    `scope` is the verified data scope (RP-01 W3). Handlers wired for object
    authorisation refuse to run without one, and apply it **inside the query**
    rather than trimming results afterwards.

    `principal` is the verified principal *id* of the caller. It is what audit attribution
    and approval-executor binding must use: `DataScope` carries no identity, so deriving
    "who is acting" from it would produce "system" and silently break approval binding.
    """
    from factoryflow.services import (
        inbound_service,
        outbound_service,
        return_service,
        task_service,
        transfer_service,
    )
    from factoryflow.security.authorization import (
        DataScope,
        authorize_object,
        require_owner_scope,
        require_warehouse_scope,
    )

    def _require_scope() -> DataScope:
        if scope is None:
            # Not "no restriction": the absence of a verified scope is a refusal.
            from factoryflow.security import PermissionDenied

            raise PermissionDenied("capability requires a verified data scope")
        return scope

    def _caller_permissions() -> set[str]:
        """Permissions the verifier granted this caller (never the request body)."""
        return set(permissions or ())

    def _authorize(obj) -> None:
        authorize_object(session, _require_scope(), obj)

    def _in_scope_warehouse(data_scope, warehouse_id) -> bool:
        try:
            data_scope.assert_warehouse(warehouse_id)
        except Exception:
            return False
        return True

    def _in_scope(data_scope, warehouse_id, owner_id) -> bool:
        """True when both dimensions are authorised (no partial visibility)."""
        try:
            data_scope.assert_warehouse(warehouse_id)
            data_scope.assert_owner(owner_id)
        except Exception:
            return False
        return True

    def _authorize_task(task, *, reading=False) -> None:
        from factoryflow.security.authorization import authorize_task

        authorize_task(session, _require_scope(), task)
        if task.kind == "production" and not reading:
            from factoryflow.errors import ConflictError
            raise ConflictError("生产备料须从原工单处理，不能通过通用任务变更。")


    def _movement_lock(task, permission):
        from factoryflow.services.transfer_remainder import lock_execution
        lock_execution(session, task, _require_scope(), _actor(), permission, context)

    def query_product_stock(payload: dict) -> dict:
        data_scope = _require_scope()
        return {
            "rows": inventory_service.stock_by_product(
                session, product_id=payload["product_id"], scope=data_scope,
                owner_id=payload.get("owner_id"),
            )
        }

    def query_available(payload: dict) -> dict:
        from factoryflow.domain.models import InventoryIdentity, Location

        data_scope = _require_scope()
        location = session.get(Location, payload["location_id"])
        identity = session.get(InventoryIdentity, payload["identity_id"])
        if location is None or identity is None:
            from factoryflow.security import ScopeViolation

            # Same answer for "absent" and "outside my scope": no existence leak.
            raise ScopeViolation("location or identity is not available")
        _authorize(location)
        _authorize(identity)
        result = inventory_service.available(
            session,
            location_id=payload["location_id"],
            identity_id=payload["identity_id"],
            # Derived from live TaskTransit records; a caller may not assert its
            # own protection amount (that would let it hide in-transit stock).
            protected_free=None,
        )
        return {
            "on_hand": str(result.on_hand),
            "reserved": str(result.reserved),
            "held": str(result.held),
            "protected_free": str(result.protected_free),
            "allocatable": str(result.allocatable),
            **({"reason": result.reason} if result.reason else {}),
        }

    def _date(value):
        if value is None:
            return None
        from datetime import date

        if isinstance(value, date):
            return value
        try:
            parsed = date.fromisoformat(str(value))
            if parsed.isoformat() != value:
                raise ValueError
            return parsed
        except ValueError as exc:
            raise ValidationError("请填写有效日期，格式为 YYYY-MM-DD。") from exc

    def _actor() -> str:
        """The invoking principal id, for audit attribution and approval binding."""
        if principal is not None:
            return principal
        scope = _require_scope()
        return getattr(scope, "principal", "system")

    def _authorize_hu(hu) -> None:
        from factoryflow.security.authorization import authorize_hu

        authorize_hu(session, _require_scope(), hu_id=hu.id,
                     expected_owner=hu.owner_id, expected_warehouse=hu.warehouse_id)

    def _audit_unit(action: str, unit, metadata: dict) -> None:
        audit_business(session, action=action, entity="packing_unit",
                       entity_id=unit.code, actor=_actor(), metadata=metadata)

    def freeze_admin(payload: dict) -> dict:
        """Freeze lifecycle over the existing hold records."""
        from factoryflow.services import freeze_service

        from factoryflow.domain.models import InventoryIdentity as _Identity
        from factoryflow.domain.models import Location as _Location
        from factoryflow.security.authorization import authorize_object

        scope = _require_scope()

        def _owner_scope(owner_id: int | None) -> int | None:
            """A list query needs a concrete owner: "no owner" is not "all owners"."""
            if owner_id is not None:
                scope.assert_owner(owner_id)
                return owner_id
            if scope.is_global:
                return None
            if len(scope.owner_ids) == 1:
                return next(iter(scope.owner_ids))
            raise ValidationError(
                "a freeze query needs an explicit owner_id when the scope covers "
                "several owners"
            )

        action = payload["action"]
        if action == "list":
            if not payload.get("warehouse_id"):
                raise ValidationError("请先选择仓库。")
            scope.assert_warehouse(payload["warehouse_id"])
            return {"action": action, "rows": freeze_service.list_freezes(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=_owner_scope(payload.get("owner_id")),
                identity_id=payload.get("identity_id"),
                include_released=bool(payload.get("include_released", False))), "result": {}}
        from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock
        from factoryflow.services.document_review_service import _author
        from factoryflow.security.authorization import authorize_hu

        def _verify(item, place):
            authorize_object(session, scope, item)
            authorize_object(session, scope, place)
            authorize_hu(session, scope, hu_id=item.hu_id, expected_warehouse=place.warehouse_id,
                         expected_owner=item.owner_id)
            if context and context.principal.principal_type.value == "user" and not context.delegation:
                _author(session, _actor(), "count.write", place.warehouse_id, item.owner_id)
            if action == "release" and payload.get("qty"):
                from factoryflow.domain.models import Product as _Product
                if (Decimal(payload["qty"]) % 1 and not session.get(_Product, item.product_id).decimals_allowed
                        and Decimal(payload["qty"]) != hold.allocated_qty):
                    raise ValidationError("请按基本单位解冻整数或全部释放。")

        acquire_admin_lock(session)
        if "qty" in payload:
            import re
            if not re.fullmatch(r"[0-9]{1,16}([.][0-9]{1,4})?", payload["qty"]) or Decimal(payload["qty"]) <= 0:
                raise ValidationError("请输入正数，最多四位小数。")
        if action == "release":
            if not payload.get("hold_id"):
                raise ValidationError("请先选择要解冻的记录。")
            from factoryflow.domain.reservation import StockHold as _Hold
            from factoryflow.domain.models import InventoryIdentity as _I2
            from factoryflow.domain.models import Location as _L2

            hold = session.get(_Hold, payload["hold_id"])
            if hold is None:
                raise ValidationError(f"unknown freeze {payload['hold_id']}")
            for obj in (session.get(_I2, hold.identity_id) if hold.identity_id else None,
                        session.get(_L2, hold.location_id) if hold.location_id else None):
                if obj is not None:
                    authorize_object(session, scope, obj)
            view = freeze_service.release_freeze(
                session, hold_id=payload["hold_id"], qty=payload.get("qty"),
                authorize=_verify, expected=payload.get("expected"))
            audit_business(session, action="freeze.released", entity="stock_hold",
                           entity_id=str(payload["hold_id"]), actor=_actor(),
                           metadata={"remaining": view["remaining"]})
            return {"action": action, "result": view, "rows": []}
        if (not payload.get("reason_code", "").strip() or not payload.get("responsible", "").strip()
                or payload["reason_code"].startswith(("position_mismatch:", "in_transit_lost:"))):
            raise ValidationError("请核对人工冻结原因与责任人。")
        if payload.get("freeze_scope") in ("hu", "location"):
            # 范围冻结按 HU / 库位对象授权，不需要（也不应要求）identity_id
            ref_id = payload.get("hu_id") or payload.get("location_id")
            if ref_id is None:
                raise ValidationError("a range freeze needs its hu_id or location_id")
            if payload["freeze_scope"] == "hu":
                from factoryflow.domain.hu import HandlingUnit as _HU

                hu_row = session.get(_HU, ref_id)
                if hu_row is None:
                    raise ValidationError(f"unknown HU {ref_id}")
                _authorize_hu(hu_row)
            else:
                loc_row = session.get(_Location, ref_id)
                if loc_row is None:
                    raise ValidationError(f"unknown location {ref_id}")
                authorize_object(session, scope, loc_row)
            def _authorize_row(identity, location) -> None:
                """Every balance in the range must be in scope: a partial view is a refusal."""
                _verify(identity, location)

            holds = freeze_service.freeze_scope(
                session, scope=payload["freeze_scope"], ref_id=ref_id,
                qty=payload.get("qty"), reason_code=payload["reason_code"],
                responsible=payload["responsible"], authorize=_authorize_row)
            for view_row in holds:
                audit_business(session, action="freeze.created", entity="stock_hold",
                               entity_id=str(view_row["hold_id"]), actor=_actor(),
                               metadata={"qty": view_row["qty"],
                                         "scope": payload["freeze_scope"]})
            return {"action": action, "result": holds[0], "rows": holds}
        if not all(payload.get(key) for key in ("qty", "identity_id", "location_id")):
            raise ValidationError("请从实际库存行选择实物并填写冻结数量。")
        identity_row = session.get(_Identity, payload["identity_id"])
        location_row = session.get(_Location, payload["location_id"])
        if identity_row is None or location_row is None:
            raise ValidationError("unknown stock identity or location")
        authorize_object(session, scope, identity_row)
        authorize_object(session, scope, location_row)
        warehouse = location_row.warehouse_id
        acquire_scope_lock(session, warehouse)
        session.expire_all()
        _verify(identity_row, location_row)
        if location_row.warehouse_id != warehouse:
            raise ValidationError("仓库已变化，请刷新后重试。")
        from factoryflow.domain.models import Product as _Product
        if (not session.get(_Product, identity_row.product_id).decimals_allowed
                and Decimal(payload["qty"]) % 1):
            raise ValidationError("请按物料的基本单位填写整数。")
        view = freeze_service.create_freeze(
            session, identity_id=payload["identity_id"],
            location_id=payload["location_id"], qty=payload["qty"],
            reason_code=payload["reason_code"], responsible=payload["responsible"],
            scope_ref=payload.get("scope_ref"))
        audit_business(session, action="freeze.created", entity="stock_hold",
                       entity_id=str(view["hold_id"]), actor=_actor(),
                       metadata={"qty": view["qty"], "reason": view["reason_code"]})
        return {"action": action, "result": view, "rows": []}

    def quality_admin(payload: dict) -> dict:
        """Quality conversions; the risky ones require a real, single-use approval."""
        from factoryflow.domain.models import InventoryIdentity
        from factoryflow.errors import ConflictError
        from factoryflow.services import quality_service
        action = payload["action"]
        from factoryflow.security.authorization import authorize_object

        scope = _require_scope()

        def _owner_scope(owner_id: int | None) -> int | None:
            if owner_id is not None:
                scope.assert_owner(owner_id)
                return owner_id
            if scope.is_global:
                return None
            if len(scope.owner_ids) == 1:
                return next(iter(scope.owner_ids))
            raise ValidationError(
                "a quality query needs an explicit owner_id when the scope covers "
                "several owners"
            )

        if action in ("history", "get_rules", "set_rule"):
            if not payload.get("warehouse_id"):
                raise ValidationError("请选择仓库。")
            scope.assert_warehouse(payload["warehouse_id"])
        if action == "history":
            return {"action": action, "rows": quality_service.history(
                session, warehouse_id=payload["warehouse_id"],
                product_id=payload.get("product_id"),
                owner_id=_owner_scope(payload.get("owner_id"))), "result": {}}
        if action == "get_rules":
            # 规则（含 approval_required）直接出现在响应结果里，调用方不必猜嵌套结构
            return {"action": action, "rows": [], **quality_service.rules_of(
                session, warehouse_id=payload["warehouse_id"])}
        if action == "set_rule":
            rules = quality_service.set_rules(
                session, warehouse_id=payload["warehouse_id"],
                transitions=payload.get("transitions") or {})
            audit_business(session, action="quality.rules_set", entity="strategy_config",
                           entity_id=str(payload["warehouse_id"]), actor=_actor(),
                           metadata={"configured": rules["configured"]})
            return {"action": action, "rows": [], **rules}
        if not all(payload.get(field) for field in ("identity_id", "location_id", "qty", "to_status")):
            raise ValidationError("质量转换需要库存身份、实际库位、数量及目标状态。")
        identity = session.get(InventoryIdentity, payload["identity_id"])
        if identity is None:
            raise ValidationError(f"unknown identity {payload['identity_id']}")
        from factoryflow.domain.models import Location as _QLocation
        from factoryflow.security.authorization import authorize_object as _authz

        _loc = session.get(_QLocation, payload["location_id"])
        if _loc is None:
            raise ValidationError(f"unknown location {payload['location_id']}")
        _authz(session, _require_scope(), identity)
        _authz(session, _require_scope(), _loc)
        target_status = payload["to_status"]
        grant = None
        if quality_service.needs_approval(identity.quality_status, target_status):
            # Verified as this caller and consumed *inside* the same transaction as the
            # conversion: an approval can never be burnt by a failed execution, and a
            # replay cannot consume it twice.
            from factoryflow.approvals import DatabaseApprovalVerifier
            from factoryflow.approvals.subject import authoritative_scope

            token = payload.get("approval_token")
            if not token:
                raise ConflictError(
                    f"{identity.quality_status} -> {target_status} requires an approval"
                )
            verifier = DatabaseApprovalVerifier(session)
            grant = verifier.verify(token, executor=_actor())
            if grant.capability_id != "CAP-IE-003":
                raise ConflictError(
                    f"approval was issued for {grant.capability_id}, not CAP-IE-003"
                )
            approved = authoritative_scope(
                session, capability_id="CAP-IE-003",
                payload={"identity_id": identity.id,
                         "location_id": payload["location_id"],
                         "qty": str(payload["qty"]), "to_status": target_status})
            for field, value in approved.items():
                if value is None:
                    continue
                if grant.scope.get(field) != value:
                    raise ConflictError(
                        f"approval does not cover {field}: granted "
                        f"{grant.scope.get(field)!r}, actual {value!r}")
            verifier.consume(grant, executor=_actor())
        result = quality_service.convert(
            session, identity=identity, location_id=payload["location_id"], scope=scope,
            qty=payload["qty"], to_status=target_status,
            command_ref=payload.get("command_ref") or f"quality:{identity.id}",
            actor=_actor(), approval=None if grant is None else grant.grant_id,
            reason=payload.get("reason"))
        audit_business(session, action="quality.converted", entity="inventory_identity",
                       entity_id=str(identity.id), actor=_actor(),
                       metadata={"from": result["from_status"], "to": result["to_status"],
                                 "qty": result["qty"],
                                 "approval_id": result["approval_used"]})
        return {"action": action, "result": result, "rows": []}

    def transfer_arrival(payload: dict) -> dict:
        """CAP-IE-005: cross-warehouse arrival, short declaration and closure."""
        from factoryflow.services import transfer_remainder
        from factoryflow.domain.transfer import TransferVariance
        from factoryflow.services import transfer_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        action = payload["action"]

        current = transfer_remainder.locked(session, scope, payload, _actor(), person=bool(
            context and not context.delegation and context.principal.principal_type.value == "user"
            and context.principal.issuer != "static-token"))
        if action == "variances":
            order = current
            rows = session.scalars(select(TransferVariance).where(
                TransferVariance.order_id == order.id).order_by(
                    TransferVariance.id.desc())).all()
            return {"action": action, "rows": [
                {"id": row.id, "transfer_line_id": row.transfer_line_id,
                 "kind": row.kind, "state": row.state,
                 "expected_qty": str(row.expected_qty),
                 "arrived_qty": str(row.arrived_qty),
                 "short_qty": str(row.short_qty), "uom": row.uom,
                 "reason": row.reason,
                 "resolved_by": row.resolved_by,
                 "recorded_at": None if row.recorded_at is None
                 else row.recorded_at.isoformat()} for row in rows],
                "result": {"count": len(rows)}}

        if action == "close":
            order = current
            result = transfer_service.close_transfer_order(
                session, order_id=order.id, actor=_actor())
            return {"action": action, "result": result, "rows": []}

        task = current
        if action == "return_remaining":
            return {"action": action, "rows": [], "result": transfer_remainder.receive_back(
                session, task, payload, _actor())}
        if action == "receive":
            result = transfer_service.confirm_transfer_line(
                session, task_id=task.id, line_no=payload["line_no"],
                qty=payload.get("qty"), actor=_actor(),
                note=payload.get("note"), final=bool(payload.get("final", False)),
                evidence=[(item.get("kind", "manual"), str(item.get("value", "")))
                          for item in payload.get("evidence") or []])
            return {"action": action, "result": result, "rows": []}
        result = transfer_service.record_short_arrival(
            session, task_id=task.id, line_no=payload["line_no"],
            qty=payload.get("qty"), reason=payload.get("reason") or "short arrival",
            actor=_actor())
        return {"action": action, "result": result, "rows": []}

    def reservation_follows_stock(payload: dict) -> dict:
        """CAP-INV-008: what is reserved where, and whether the stock is still there."""
        from factoryflow.domain.models import InventoryIdentity, Location
        from factoryflow.domain.reservation import (
            ReservationAllocation,
            ReservationGroup,
        )
        from factoryflow.services import inventory_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        scope.assert_owner(payload["owner_id"])
        action = payload["action"]
        if action == "list":
            stmt = (select(ReservationAllocation)
                    .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
                    .where(ReservationGroup.state.in_(("open", "partially_fulfilled"))))
            if payload.get("identity_id") is not None:
                stmt = stmt.where(ReservationAllocation.identity_id == payload["identity_id"])
            if payload.get("location_id") is not None:
                stmt = stmt.where(ReservationAllocation.location_id == payload["location_id"])
            rows = []
            for allocation in session.scalars(
                    stmt.order_by(ReservationAllocation.id.desc()).limit(200)).all():
                group = session.get(ReservationGroup, allocation.group_id)

                identity = session.get(InventoryIdentity, allocation.identity_id)
                location = session.get(Location, allocation.location_id)
                if identity is None or location is None:
                    continue
                if identity.owner_id != payload["owner_id"]:
                    continue
                if location.warehouse_id != payload["warehouse_id"]:
                    continue
                rows.append({"allocation_id": allocation.id,
                             "group_id": group.id, "group_state": group.state,
                             "identity_id": allocation.identity_id,
                             "location_id": allocation.location_id,
                             "qty": str(allocation.qty),
                             "source_type": group.source_type,
                             "source_id": group.source_id})
            return {"action": action, "rows": rows, "result": {"count": len(rows)}}
        problems = [
            row for row in inventory_service.invariant_violations(
                session, warehouse_id=payload["warehouse_id"])
            if row.get("owner_id") in (None, payload["owner_id"])
        ]
        return {"action": action, "rows": problems, "result": {
            "verified": not problems, "problems": len(problems)}}

    def in_transit(payload: dict) -> dict:
        """CAP-INV-011: what is on the road, and what cannot be concluded about it."""
        from factoryflow.services import transfer_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        action = payload["action"]
        owner_id = payload.get("owner_id")
        if owner_id is not None:
            scope.assert_owner(owner_id)
        else:
            owner_id = _scoped_owner(scope, None, what="in-transit")
        if action == "detail":
            detail = transfer_service.transit_detail(
                session, warehouse_id=payload["warehouse_id"],
                transit_id=payload["transit_id"])
            # The record names an owner and two warehouses; both must be ours.
            if detail.get("owner_id") is None:
                raise ValidationError(
                    "this in-transit record has no resolvable owner; its scope cannot be "
                    "proven")
            scope.assert_owner(detail["owner_id"])
            if owner_id is not None and detail["owner_id"] != owner_id:
                raise ValidationError("in-transit record is outside this owner's scope")
            return {"action": action, "rows": [], "result": detail}
        if action == "diagnose":
            rows = transfer_service.list_transits(
                session, warehouse_id=payload["warehouse_id"], owner_id=owner_id,
                include_closed=False)
            stale = [row for row in rows if (row["age_hours"] or 0) >= 24]
            return {"action": action, "rows": stale, "result": {
                "open_transits": len(rows), "stale_transits": len(stale),
                "conclusion": "unknown",
                "note": "a long transit is a question; it is not evidence of arrival, "
                        "loss or completion"}}
        rows = transfer_service.list_transits(
            session, warehouse_id=payload["warehouse_id"], owner_id=owner_id,
            order_id=payload.get("order_id"), task_id=payload.get("task_id"),
            hu_id=payload.get("hu_id"), identity_id=payload.get("identity_id"),
            state=payload.get("state"),
            include_closed=bool(payload.get("include_closed", False)),
            limit=payload.get("limit", 200))
        return {"action": action, "rows": rows, "result": {"count": len(rows)}}

    def task_lifecycle(payload: dict) -> dict:
        """CAP-TASK-002: task timeline beside the document it serves."""
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.domain.transfer import TransferOrder
        from factoryflow.security.authorization import authorize_task
        from factoryflow.services import audit_trace_service, transfer_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        scope.assert_owner(payload["owner_id"])
        action = payload["action"]
        if action in ("evidence", "takeovers"):
            task = session.get(WarehouseTask, payload["task_id"])
            if task is None:
                raise ValidationError(f"unknown task {payload['task_id']}")
            authorize_task(session, scope, task)
            history = audit_trace_service.task_history(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], task_id=task.id, scope=scope)
            if action == "takeovers":
                return {"action": action, "rows": history["takeovers"],
                        "result": {"count": len(history["takeovers"])}}
            return {"action": action, "rows": history["executions"],
                    "result": {"executions": history["executions"],
                               "audit": history["audit"]}}
        if action == "task":
            task = session.get(WarehouseTask, payload["task_id"])
            if task is None:
                raise ValidationError(f"unknown task {payload['task_id']}")
            authorize_task(session, scope, task)
            history = audit_trace_service.task_history(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], task_id=task.id, scope=scope)
            document = None
            if task.source_type == "transfer_order" and task.source_id is not None:
                order = session.get(TransferOrder, int(task.source_id))
                if order is not None:
                    document = {"type": "transfer_order", "id": order.id,
                                "order_no": order.order_no, "state": order.state}
            return {"action": action, "rows": history["states"],
                    "result": {**history, "document": document}}

        order = session.get(TransferOrder, payload["order_id"])
        if order is None:
            raise ValidationError(f"unknown transfer order {payload['order_id']}")
        if order.warehouse_id != payload["warehouse_id"] and (
                order.to_warehouse_id != payload["warehouse_id"]):
            raise ScopeViolation("transfer order is outside this warehouse")
        tasks = []
        for task in session.scalars(select(WarehouseTask).where(
                WarehouseTask.source_type == "transfer_order",
                WarehouseTask.source_id == str(order.id))).all():
            authorize_task(session, scope, task)
            posted = sum((_dec_value(ln.posted_qty) for ln in task.lines), Decimal(0))
            tasks.append({"task_id": task.id, "task_no": task.task_no,
                          "state": task.state, "posted_qty": str(posted),
                          "lines": len(task.lines)})
        posted_total = sum((Decimal(item["posted_qty"]) for item in tasks), Decimal(0))
        demand = sum((_dec_value(line.qty) for line in order.lines), Decimal(0))
        consistent = (order.state in ("completed", "cancelled")
                      or posted_total < demand)
        return {"action": action, "rows": tasks, "result": {
            "document": {"type": "transfer_order", "id": order.id,
                         "order_no": order.order_no, "state": order.state},
            "demand_qty": str(demand), "posted_qty": str(posted_total),
            "state_matches_facts": consistent,
            "short_qty": str(sum((_dec_value(v.short_qty) for v in
                                  transfer_service.shortages(session, order.id)), Decimal(0)))}}

    def loss_admin(payload: dict) -> dict:
        """CAP-TASK-005: evidence, takeover chain and the only loss path."""
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.security.authorization import authorize_task
        from factoryflow.services import audit_trace_service, transfer_service

        scope = _require_scope()
        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ValidationError(f"unknown task {payload['task_id']}")
        scope.assert_warehouse(task.warehouse_id)
        authorize_task(session, scope, task)
        action = payload["action"]
        reason = payload.get("reason") or ""
        if action == "mark_lost":
            grant = payload.get("_approval_grant")
            result = transfer_service.mark_lost(
                session, task.id, grant=grant, reason=reason or "suspected loss",
                actor=_actor())
            return {"action": action, "result": result, "rows": result["holds"]}
        if action == "write_off_loss":
            grant = payload.get("_approval_grant")
            result = transfer_service.write_off_loss(
                session, task.id, grant=grant, reason=reason or "confirmed loss",
                actor=_actor())
            return {"action": action, "result": result, "rows": result["written_off"]}
        if action == "restore_loss":
            grant = payload.get("_approval_grant")
            result = transfer_service.restore_written_off_loss(
                session, task.id, grant=grant, location_id=payload["location_id"],
                qty=payload.get("qty"), reason=reason or "found again", actor=_actor())
            return {"action": action, "result": result, "rows": result["restored"]}
        raise ValidationError(f"unknown loss action {action!r}")

    def operations_overview(payload: dict) -> dict:
        """CAP-RPT-001: real counts plus real samples, inside the caller's scope."""
        from factoryflow.services import overview_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        owner_id = payload.get("owner_id")
        if owner_id is not None:
            scope.assert_owner(owner_id)
        result = overview_service.overview(
            session, scope=scope, warehouse_id=payload["warehouse_id"],
            owner_id=owner_id, limit=payload.get("limit", 20),
            # The approval tile must obey the *same* visibility rule as the approval centre,
            # so the principal and its permissions travel with the request.
            principal=_actor(),
            # The data scope carries the authoritative warehouse/owner sets; permissions come
            # from the verified context (a request can never add one).
            permissions=_caller_permissions())
        return {"action": "overview", "result": result, "rows": result["tasks"]["sample"]}

    def audit_history(payload: dict) -> dict:
        """CAP-AUD-003: status/execution history from stored facts."""
        from factoryflow.services import audit_trace_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        scope.assert_owner(payload["owner_id"])
        action = payload["action"]
        if action == "task_history":
            result = audit_trace_service.task_history(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], task_id=payload["task_id"],
                scope=scope)
        elif action == "identity_history":
            result = audit_trace_service.identity_history(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], identity_id=payload["identity_id"],
                scope=scope)
        else:
            result = audit_trace_service.document_history(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"],
                document_type=payload["document_type"],
                document_id=payload["document_id"], scope=scope)
        return {"action": action, "result": result, "rows": result.get("audit", [])}

    def compensation_trace(payload: dict) -> dict:
        """CAP-AUD-004: original ↔ compensating commands, both directions."""
        from factoryflow.services import audit_trace_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        scope.assert_owner(payload["owner_id"])
        action = payload["action"]
        if action == "command_pair":
            result = audit_trace_service.command_pair(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], command_ref=payload["command_ref"],
                scope=scope)
        else:
            result = audit_trace_service.task_compensations(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], task_id=payload["task_id"],
                scope=scope)
        return {"action": action, "result": result,
                "rows": result.get("compensations", [])}

    def serial_admin(payload: dict) -> dict:
        from factoryflow.services import serial_service

        scope = _require_scope()

        def _owner_scope(owner_id: int | None) -> int | None:
            return _scoped_owner(scope, owner_id, what="serial")

        def _authorize_owner(owner_id: int | None) -> None:
            if owner_id is not None:
                scope.assert_owner(owner_id)

        def _moment(value):  # noqa: F811 - local, keeps the handler self-contained
            return _parse_moment(value)

        action = payload["action"]
        if action == "list":
            from factoryflow.domain.models import Product as _Product

            product = (session.get(_Product, payload["product_id"])
                       if payload.get("product_id") is not None else None)
            if payload.get("product_id") is not None and product is None:
                raise ValidationError(f"unknown product {payload['product_id']}")
            if product is not None:
                _authorize_owner(product.owner_id)
            rows = serial_service.list_policies(
                session, owner_id=_owner_scope(payload.get("owner_id")),
                product_id=None if product is None else product.id)
            for row in rows:
                _authorize_owner(row["owner_id"])
            return {"action": action, "rows": rows, "result": {"count": len(rows)}}
        if action == "set_policy":
            from factoryflow.domain.models import Product as _ProductModel

            product = session.get(_ProductModel, payload["product_id"])
            if product is None:
                raise ValidationError(f"unknown product {payload['product_id']}")
            _authorize_owner(product.owner_id)
            product = serial_service.set_policy(
                session, product_id=payload["product_id"], policy=payload.get("policy"))
            audit_business(session, action="serial.policy_set", entity="product",
                           entity_id=str(product.id), actor=_actor(),
                           metadata={"policy": product.serial_policy})
            return {"action": action, "result": {"product_id": product.id,
                                                "policy": product.serial_policy},
                    "rows": []}
        scope.assert_warehouse(payload["warehouse_id"])
        result = serial_service.trace(
            session, warehouse_id=payload["warehouse_id"],
            serial_no=payload["serial_no"],
            owner_id=_owner_scope(payload.get("owner_id")),
            product_id=payload.get("product_id"),
            # 授权范围在消歧之前生效：别的货主的同号序列号连"存在"都不该泄漏
            allowed_owners=None if scope.is_global else set(scope.owner_ids))
        return {"action": action, "result": result, "rows": result["movements"]}

    def trace_admin(payload: dict) -> dict:
        from factoryflow.services import trace_service

        scope = _require_scope()

        def _owner_scope(owner_id: int | None) -> int | None:
            return _scoped_owner(scope, owner_id, what="stock history")

        def _moment(value):
            return _parse_moment(value)

        action = payload["action"]
        if action == "lot_trace":
            from factoryflow.services import lot_trace

            return lot_trace.query(session, scope, context, payload)
        scope.assert_warehouse(payload["warehouse_id"])
        if action == "ledger":
            page = trace_service.ledger(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=_owner_scope(payload.get("owner_id")),
                product_id=payload.get("product_id"),
                lot_id=payload.get("lot_id"), serial_id=payload.get("serial_id"),
                serial_no=payload.get("serial_no"),
                hu_id=payload.get("hu_id"), location_id=payload.get("location_id"),
                since=_moment(payload.get("since")), until=_moment(payload.get("until")),
                limit=payload.get("limit"), offset=payload.get("offset", 0))
            return {"action": action, "rows": page["rows"],
                    "result": {k: page[k] for k in ("total", "limit", "offset", "has_more")}}
        if action == "command":
            return {"action": action, "result": trace_service.command(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=_owner_scope(payload.get("owner_id")),
                command_ref=payload["command_ref"], scope=scope), "rows": []}
        return {"action": action, "result": trace_service.task_chain(
            session, warehouse_id=payload["warehouse_id"],
            owner_id=_owner_scope(payload.get("owner_id")),
            task_id=payload["task_id"], scope=scope), "rows": []}

    def mismatch_admin(payload: dict) -> dict:
        from factoryflow.services import transfer_service

        scope = _require_scope()
        scope.assert_warehouse(payload["warehouse_id"])
        action = payload["action"]
        if action == "detect":
            rows = transfer_service.persist_position_mismatches(
                session, warehouse_id=payload["warehouse_id"], actor=_actor())
            for row in rows:
                audit_business(session, action="mismatch.detected", entity="position_mismatch",
                               entity_id=str(row["id"]), actor=_actor(),
                               metadata={"kind": row["kind"]})
            return {"action": action, "rows": rows, "result": {}}
        if action == "list":
            listed = transfer_service.list_position_mismatches(
                session, warehouse_id=payload["warehouse_id"],
                include_closed=bool(payload.get("include_closed", False)))
            # A discrepancy names an owner; another owner's records are not "filtered out
            # for convenience", they are not visible at all.
            visible = []
            for row in listed:
                if row.get("owner_id") is None:
                    continue
                try:
                    scope.assert_owner(row["owner_id"])
                except Exception:
                    continue
                visible.append(row)
            return {"action": action, "rows": visible,
                    "result": {"count": len(visible)}}
        result = transfer_service.resolve_position_mismatch(
            session, mismatch_id=payload["mismatch_id"], action=action,
            note=payload.get("note", ""), actor=_actor(), scope=scope)
        audit_business(session, action=f"mismatch.{action}", entity="position_mismatch",
                       entity_id=str(result["id"]), actor=_actor(),
                       metadata={"state": result.get("state"),
                                 "hold_id": result.get("hold_id")})
        return {"action": action, "result": result, "rows": []}

    def replenishment_admin(payload: dict) -> dict:
        """Level-based replenishment: evaluate, book, confirm, cancel, put back."""
        from factoryflow.services import replenishment_guard as guard, replenishment_service

        action = payload["action"]
        data_scope = _require_scope()
        if action == "list_rules":
            return guard.rules(session, data_scope, payload)
        rule = guard.guard(session, data_scope, _actor(), payload)
        if action == "list_tasks":
            return guard.tasks(session, data_scope, rule, payload)
        if action == "create_rule":
            rule = replenishment_service.create_rule(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], product_id=payload["product_id"],
                from_location_id=payload.get("from_location_id"),
                to_location_id=payload["to_location_id"],
                min_level=payload["min_level"], target_level=payload["target_level"],
                uom=payload.get("uom", "EA"),
                safety_stock=payload.get("safety_stock"),
                batch_qty=payload.get("batch_qty"))
            audit_business(session, action="replenishment.rule_created",
                           entity="replenishment_rule", entity_id=str(rule.id),
                           actor=_actor(), metadata={"target": rule.to_location_id})
            return {"action": action, "rule": {"id": rule.id,
                                              "min_level": str(rule.min_level),
                                              "target_level": str(rule.target_level)}}
        if action == "cancel_put_back":
            task = replenishment_service.cancel_put_back(
                session, task_id=payload["task_id"], reason=payload.get("reason"),
                actor=_actor())
            audit_business(session, action="replenishment.task_cancelled",
                           entity="warehouse_task", entity_id=task.task_no,
                           actor=_actor())
            return {"action": action, "task": {"task_id": task.id,
                                              "task_no": task.task_no,
                                              "state": task.state}}
        if action in ("confirm_task", "cancel_task"):
            if action == "confirm_task":
                result = replenishment_service.confirm_task(
                    session, task_id=payload["task_id"], actor=_actor())
                audit_business(session, action="replenishment.task_confirmed",
                               entity="warehouse_task", entity_id=result["task_no"],
                               actor=_actor(), metadata={"moved": result["moved"]})
                return {"action": action,
                        "task": {"task_id": result["task_id"],
                                 "task_no": result["task_no"],
                                 "state": result["state"]},
                        "moved": result["moved"]}
            task = replenishment_service.cancel_task(
                session, task_id=payload["task_id"], reason=payload.get("reason"),
                actor=_actor())
            audit_business(session, action="replenishment.task_cancelled",
                           entity="warehouse_task", entity_id=task.task_no,
                           actor=_actor())
            return {"action": action, "task": {"task_id": task.id,
                                              "task_no": task.task_no,
                                              "state": task.state}}
        if action == "set_rule_enabled":
            rule = replenishment_service.set_rule_enabled(
                session, rule_id=rule.id, enabled=bool(payload.get("enabled", False)))
            return {"action": action, "rule": {"id": rule.id, "enabled": rule.enabled}}
        if action == "evaluate":
            evaluation = replenishment_service.evaluate(session, rule=rule, actor=_actor())
            audit_business(session, action="replenishment.suggested",
                           entity="replenishment_rule", entity_id=str(rule.id),
                           actor=_actor(),
                           metadata={"suggested_qty": evaluation["suggested_qty"],
                                     "reasons": evaluation["reasons"]})
            evaluation["source_code"] = guard._code(session, rule.warehouse_id, evaluation["source_location_id"])
            return {"action": action, "evaluation": evaluation}
        if action == "create_task":
            task = replenishment_service.create_task(
                session, rule=rule, qty=payload["qty"], actor=_actor(),
                expected_source=payload.get("from_location_id"),
                reason=payload.get("reason"))
            audit_business(session, action="replenishment.task_created",
                           entity="warehouse_task", entity_id=task.task_no,
                           actor=_actor(), metadata={"rule_id": rule.id})
            return {"action": action, "task": {"task_id": task.id,
                                              "task_no": task.task_no,
                                              "state": task.state,
                                              "params": task.params}}
        task = replenishment_service.return_to_reserve(
            session, rule=rule, qty=payload["qty"], actor=_actor(),
            reason=payload.get("reason"))
        audit_business(session, action="replenishment.returned",
                       entity="warehouse_task", entity_id=task.task_no, actor=_actor())
        return {"action": action, "task": {"task_id": task.id, "task_no": task.task_no,
                                          "state": task.state, "params": task.params}}

    def wave_admin(payload: dict) -> dict:
        """Waves over existing orders, reusing the single-order release flow."""
        from factoryflow.services import wave_service

        action = payload["action"]
        if action == "create":
            wave = wave_service.create_wave(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], wave_no=payload["wave_no"],
                note=payload.get("note"))
            audit_business(session, action="wave.created", entity="wave",
                           entity_id=wave.wave_no, actor=_actor())
            return {"action": action, "wave": {"id": wave.id, "wave_no": wave.wave_no,
                                              "state": wave.state}}
        if action == "auto_group":
            result = wave_service.auto_group(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], wave_no=payload["wave_no"],
                params=payload.get("params"))
            audit_business(session, action="wave.created", entity="wave",
                           entity_id=result["wave_no"], actor=_actor(),
                           metadata={"orders": len(result["orders"]), "auto": True})
            return {"action": action, "wave": {"id": result["wave_id"],
                                              "wave_no": result["wave_no"],
                                              "state": result["state"]},
                    "released": result["orders"]}
        wave = session.get(__import__("factoryflow.domain.masterdata",
                                      fromlist=["Wave"]).Wave, payload["wave_id"])
        if wave is None:
            raise ValidationError(f"unknown wave {payload.get('wave_id')}")
        if action == "history":
            return {"action": action,
                    "tasks": wave_service.membership_history(session, wave_id=wave.id)}
        if action == "generate_zone_tasks":
            created = wave_service.create_zone_pick_tasks(session, wave_id=wave.id,
                                                         actor=_actor())
            audit_business(session, action="wave.zone_tasks_created", entity="wave",
                           entity_id=wave.wave_no, actor=_actor(),
                           metadata={"tasks": len(created)})
            return {"action": action, "tasks": created}
        if action == "work_groups":
            return {"action": action,
                    "tasks": wave_service.work_groups(session, wave_id=wave.id)["groups"]}
        if action == "add_orders":
            added = wave_service.add_orders(session, wave_id=wave.id,
                                            order_ids=payload.get("order_ids") or [])
            audit_business(session, action="wave.orders_added", entity="wave",
                           entity_id=wave.wave_no, actor=_actor(),
                           metadata={"orders": len(added)})
            return {"action": action, "wave": {"id": wave.id, "orders": added}}
        if action == "remove_order":
            wave = wave_service.remove_order(session, wave_id=wave.id,
                                             order_id=payload["order_id"])
            return {"action": action, "wave": {"id": wave.id, "state": wave.state}}
        if action == "preview":
            return {"action": action, "preview": wave_service.preview(session,
                                                                      wave_id=wave.id)}
        if action == "release":
            released = wave_service.release(
                session, wave_id=wave.id,
                staging_location_id=payload["staging_location_id"], actor=_actor())
            audit_business(session, action="wave.released", entity="wave",
                           entity_id=wave.wave_no, actor=_actor(),
                           metadata={"orders": len(released["released"])})
            return {"action": action, "released": released["released"],
                    "wave": {"id": wave.id, "state": released["state"]}}
        if action == "progress":
            return {"action": action, "progress": wave_service.progress(session,
                                                                        wave_id=wave.id)}
        if action == "zone_tasks":
            return {"action": action, "tasks": wave_service.zone_tasks(
                session, wave_id=wave.id, zone_id=payload.get("zone_id"),
                order_ids=payload.get("order_ids"))}
        if action == "cancel":
            result = wave_service.cancel(session, wave_id=wave.id,
                                         reason=payload.get("reason"), actor=_actor())
            audit_business(session, action="wave.cancelled", entity="wave",
                           entity_id=wave.wave_no, actor=_actor())
            return {"action": action, **result}
        wave = wave_service.close(session, wave_id=wave.id, actor=_actor())
        audit_business(session, action="wave.closed", entity="wave",
                       entity_id=wave.wave_no, actor=_actor())
        return {"action": action, "wave": {"id": wave.id, "state": wave.state}}

    def optimization_admin(payload: dict) -> dict:
        """Layout findings, an explainable plan, and relocation tasks."""
        from factoryflow.services import optimization_service

        action = payload["action"]
        if action == "analyze":
            result = optimization_service.analyze(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], actor=_actor())
            audit_business(session, action="optimization.analyzed",
                           entity="strategy_run", entity_id=str(result["run"]["id"]),
                           actor=_actor(), metadata={"findings": len(result["findings"])})
            return {"action": action, "findings": result["findings"],
                    "run": result["run"]}
        if action == "plan":
            plan = optimization_service.plan(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"])
            audit_business(session, action="optimization.planned", entity="layout_plan",
                           entity_id=str(payload["warehouse_id"]), actor=_actor(),
                           metadata={"moves": len(plan["moves"])})
            return {"action": action, "moves": plan["moves"], "note": plan["note"]}
        if action == "apply":
            created = optimization_service.apply(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], moves=payload.get("moves") or [],
                actor=_actor(), reason=payload.get("reason"))
            audit_business(session, action="optimization.applied", entity="layout_plan",
                           entity_id=str(payload["warehouse_id"]), actor=_actor(),
                           metadata={"tasks": len(created)})
            return {"action": action, "tasks": created}
        if action == "list_tasks":
            return {"action": action, "tasks": optimization_service.list_tasks(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload.get("owner_id"))}
        if action == "cancel_task":
            task = optimization_service.cancel_task(
                session, task_id=payload["task_id"], reason=payload.get("reason"),
                actor=_actor())
            audit_business(session, action="optimization.task_cancelled",
                           entity="warehouse_task", entity_id=task.task_no,
                           actor=_actor())
            return {"action": action, "task": {"task_id": task.id,
                                              "task_no": task.task_no,
                                              "state": task.state}}
        result = optimization_service.confirm_task(
            session, task_id=payload["task_id"], actor=_actor())
        audit_business(session, action="optimization.task_confirmed",
                       entity="warehouse_task", entity_id=result["task_no"],
                       actor=_actor(), metadata={"moved": result["moved"]})
        return {"action": action, "task": {"task_id": result["task_id"],
                                          "task_no": result["task_no"],
                                          "state": result["state"]},
                "moved": result["moved"]}

    def space_admin(payload: dict) -> dict:
        """Warehouse space model: coordinates, layout versions and typed distances."""
        from factoryflow.services import space_service

        action = payload["action"]
        warehouse_id = payload.get("warehouse_id")
        if action == "model":
            return {"action": action,
                    "model": space_service.spatial_model(session,
                                                         warehouse_id=warehouse_id)}
        if action == "create_layout":
            row = space_service.create_layout_version(
                session, warehouse_id=warehouse_id, version=payload["version"],
                note=payload.get("note"))
            _audit_resource("layout.created", "warehouse_layout",
                            f"{warehouse_id}:v{row.version}", {})
            return {"action": action, "layout": {"id": row.id, "version": row.version,
                                                 "active": row.active}}
        if action == "activate_layout":
            row = space_service.set_layout_active(
                session, warehouse_id=warehouse_id, version=payload["version"])
            _audit_resource("layout.activated", "warehouse_layout",
                            f"{warehouse_id}:v{row.version}", {})
            return {"action": action, "layout": {"id": row.id, "version": row.version,
                                                 "active": row.active}}
        if action == "set_origin":
            row = space_service.set_origin(
                session, warehouse_id=warehouse_id,
                origin_x_m=payload.get("origin_x_m"),
                origin_y_m=payload.get("origin_y_m"),
                rotation_deg=payload.get("rotation_deg"))
            _audit_resource("space.configured", "warehouse", row.code,
                            {"origin": [str(row.origin_x_m), str(row.origin_y_m)]})
            return {"action": action, "model": space_service.spatial_model(
                session, warehouse_id=warehouse_id)["origin"]}
        if action == "set_coordinates":
            row = space_service.set_coordinates(
                session, location_id=payload["location_id"], x_m=payload.get("x_m"),
                y_m=payload.get("y_m"), z_m=payload.get("z_m"))
            _audit_resource("space.configured", "location", row.code,
                            {"x_m": str(row.x_m), "y_m": str(row.y_m)})
            return {"action": action, "location": {
                "id": row.id, "code": row.code,
                "x_m": None if row.x_m is None else str(row.x_m),
                "y_m": None if row.y_m is None else str(row.y_m)}}
        if action == "set_zone_space":
            row = space_service.set_zone_space(
                session, zone_id=payload["zone_id"], x_m=payload.get("x_m"),
                y_m=payload.get("y_m"), boundary=payload.get("boundary"))
            _audit_resource("space.configured", "zone", row.code,
                            {"points": len(row.boundary or [])})
            return {"action": action, "zone": {"id": row.id, "code": row.code}}
        if action == "batch_coordinates":
            rows = space_service.batch_set_coordinates(
                session, warehouse_id=warehouse_id, rows=payload.get("rows") or [])
            _audit_resource("space.configured", "location",
                            f"batch:{len(rows)}", {"warehouse_id": warehouse_id})
            return {"action": action, "rows": rows}
        if action == "set_distance":
            row = space_service.set_distance(
                session, warehouse_id=warehouse_id,
                from_kind=payload.get("from_kind", "location"),
                from_ref=payload["from_ref"],
                to_kind=payload.get("to_kind", "location"), to_ref=payload["to_ref"],
                distance_m=payload["distance_m"],
                distance_kind=payload.get("distance_kind", "travel"),
                source=payload.get("source"))
            _audit_resource("distance.configured", "location_distance",
                            f"{row.from_ref}->{row.to_ref}",
                            {"kind": row.distance_kind})
            return {"action": action, "distance": {
                "from": row.from_ref, "to": row.to_ref,
                "distance_m": str(row.distance_m), "kind": row.distance_kind}}
        if action == "distance":
            return {"action": action, "distance": space_service.distance(
                session, warehouse_id=warehouse_id, from_ref=payload["from_ref"],
                to_ref=payload["to_ref"],
                from_kind=payload.get("from_kind", "location"),
                to_kind=payload.get("to_kind", "location"))}
        return {"action": action, "distance": space_service.euclidean_m(
            session, warehouse_id=warehouse_id, from_ref=payload["from_ref"],
            to_ref=payload["to_ref"])}

    def abc_admin(payload: dict) -> dict:
        """ABC classes from real history; manual override kept separate."""
        from factoryflow.services import abc_service

        action = payload["action"]
        if action == "compute":
            rows = abc_service.compute(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], period_start=payload["period_start"],
                period_end=payload["period_end"],
                basis=payload.get("basis", "shipped_qty"), params=payload.get("params"))
            audit_business(session, action="abc.computed", entity="abc_class",
                           entity_id=str(payload["warehouse_id"]), actor=_actor(),
                           metadata={"rows": len(rows),
                                     "basis": payload.get("basis", "shipped_qty")})
            return {"action": action, "rows": rows}
        if action == "list":
            return {"action": action, "rows": abc_service.list_classes(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload.get("owner_id"), basis=payload.get("basis"))}
        if action == "class_of":
            return {"action": action, "classification": abc_service.class_of(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload["owner_id"], product_id=payload["product_id"])}
        row = abc_service.set_manual_class(
            session, abc_id=payload["abc_id"], manual_class=payload.get("manual_class"),
            actor=_actor())
        audit_business(session, action="abc.manual_class_set", entity="abc_class",
                       entity_id=str(payload["abc_id"]), actor=_actor(),
                       metadata={"manual_class": row["manual_class"]})
        return {"action": action, "rows": [row]}

    def slotting_admin(payload: dict) -> dict:
        """Legal candidates, scored and explained."""
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.services import slotting_service

        action = payload["action"]
        if action == "get_config":
            return {"action": action, "strategy": slotting_service.config_of(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload.get("owner_id"))}
        if action == "set_config":
            row = slotting_service.set_config(
                session, warehouse_id=payload["warehouse_id"],
                owner_id=payload.get("owner_id"), weights=payload.get("weights"),
                enabled=bool(payload.get("enabled", True)))
            audit_business(session, action="slotting.config_set", entity="strategy_config",
                           entity_id=f"{payload['warehouse_id']}", actor=_actor(),
                           metadata={"version": row.version, "enabled": row.enabled})
            return {"action": action, "strategy": {"version": row.version,
                                                    "enabled": row.enabled,
                                                    "params": row.params}}
        hu = None
        if payload.get("hu_code"):
            hu = session.scalar(select(HandlingUnit).where(
                HandlingUnit.code == payload["hu_code"]))
            if hu is None:
                raise ValidationError(f"unknown HU {payload['hu_code']!r}")
            _authorize_hu(hu)
        result = slotting_service.recommend(
            session, warehouse_id=payload["warehouse_id"],
            product_id=payload["product_id"], owner_id=payload["owner_id"],
            qty=payload.get("qty"), uom=payload.get("uom"), hu=hu,
            lot_id=payload.get("lot_id"), limit=payload.get("limit", 5))
        return {"action": action, **result}

    def resource_admin(payload: dict) -> dict:
        """Aisles, racks, levels, workstations and a location's physical limits."""
        from factoryflow.domain.models import Location
        from factoryflow.services import resource_service, stack_service

        action = payload["action"]
        if action == "list":
            rows = session.scalars(select(Location).where(
                Location.warehouse_id == payload["warehouse_id"]
            ).order_by(Location.code)).all()
            return {"action": action, "rows": [
                {"id": row.id, "code": row.code, "storage_mode": row.storage_mode,
                 "aisle_id": row.aisle_id, "rack_id": row.rack_id,
                 "level_no": row.level_no, "active": row.active} for row in rows]}
        if action == "create_aisle":
            row = resource_service.create_aisle(
                session, warehouse_id=payload["warehouse_id"], code=payload["code"],
                name=payload.get("name", ""))
            _audit_resource("resource.created", "aisle", row.code, {"warehouse_id": row.warehouse_id})
            return {"action": action, "id": row.id, "code": row.code}
        if action == "create_rack":
            row = resource_service.create_rack(
                session, aisle_id=payload["aisle_id"], code=payload["code"],
                name=payload.get("name", ""), levels=payload.get("levels"))
            _audit_resource("resource.created", "rack", row.code, {"aisle_id": row.aisle_id})
            return {"action": action, "id": row.id, "code": row.code}
        if action == "create_workstation":
            row = resource_service.create_workstation(
                session, warehouse_id=payload["warehouse_id"], code=payload["code"],
                kind=payload["kind"], name=payload.get("name", ""),
                location_ids=payload.get("location_ids") or ())
            _audit_resource("resource.created", "workstation", row.code,
                            {"kind": row.kind})
            return {"action": action, "id": row.id, "code": row.code}
        if action == "place_location":
            row = resource_service.place_location(
                session, location_id=payload["location_id"],
                aisle_id=payload.get("aisle_id"), rack_id=payload.get("rack_id"),
                level_no=payload.get("level_no"))
            _audit_resource("resource.configured", "location", row.code,
                            {"aisle_id": row.aisle_id, "rack_id": row.rack_id,
                             "level_no": row.level_no})
            return {"action": action, "location": _location_view(session, row)}
        if action == "set_physical":
            from factoryflow.services import config_guard

            # Every physical field of a location - mode, capacity, weight, volume and the three
            # dimensions - changes what may stand there, so every one of them goes through the
            # previewed write. Nothing is applied here afterwards: a second writer would be able
            # to move a limit the operator never approved.
            fields = ("storage_mode", "capacity", "capacity_uom", "max_weight", "max_volume_l",
                      "length_cm", "width_cm", "height_cm")
            changes = {key: payload[key] for key in fields if key in payload}
            if changes:
                config_guard.apply_change(
                    session, scope=scope, entity="location",
                    entity_id=int(payload["location_id"]), changes=changes,
                    expected_digest=payload.get("impact_digest") or "", actor=_actor(),
                    expected_version=payload.get("expected_version"))
            row = resource_service._location(session, int(payload["location_id"]))
            _audit_resource("resource.configured", "location", row.code,
                            {"storage_mode": row.storage_mode})
            return {"action": action, "location": _location_view(session, row)}
        if action == "add_restriction":
            row = resource_service.add_restriction(
                session, location_id=payload["location_id"],
                kind=payload["restriction_kind"], ref_code=payload.get("ref_code"))
            _audit_resource("resource.restriction_added", "location_restriction",
                            f"{row.location_id}:{row.kind}:{row.ref_code}", {})
            return {"action": action, "id": row.id}
        row = resource_service.set_active(
            session, entity=payload["entity"], code=payload["code"],
            active=bool(payload.get("active", False)),
            warehouse_id=payload.get("warehouse_id"))
        _audit_resource("resource.disabled" if not row.active else "resource.enabled",
                        payload["entity"], row.code, {})
        return {"action": action, "id": row.id, "code": row.code,
                "active": row.active}

    def _location_view(session, row) -> dict:
        from factoryflow.services import resource_service as _res

        occupancy = _res.location_occupancy(session, row)
        return {"id": row.id, "code": row.code, "storage_mode": row.storage_mode,
                "aisle_id": row.aisle_id, "rack_id": row.rack_id,
                "level_no": row.level_no,
                "capacity": None if row.capacity is None else str(row.capacity),
                "capacity_uom": row.capacity_uom,
                "max_weight": None if row.max_weight is None else str(row.max_weight),
                "length_cm": None if row.length_cm is None else str(row.length_cm),
                "width_cm": None if row.width_cm is None else str(row.width_cm),
                "height_cm": None if row.height_cm is None else str(row.height_cm),
                "occupied": occupancy["quantity_by_uom"],
                "occupied_weight_kg": occupancy["occupied_weight_kg"]}

    def _audit_resource(action: str, entity: str, entity_id, metadata: dict) -> None:
        audit_business(session, action=action, entity=entity, entity_id=str(entity_id),
                       actor=_actor(), metadata=metadata)

    def location_query(payload: dict) -> dict:
        """Read-only availability, physical verdict and legal candidates."""
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.domain.models import Location
        from factoryflow.services import resource_service

        action = payload["action"]
        hu = None
        if payload.get("hu_code"):
            hu = session.scalar(select(HandlingUnit).where(
                HandlingUnit.code == payload["hu_code"]))
            if hu is None:
                raise ValidationError(f"unknown HU {payload['hu_code']!r}")
            _authorize_hu(hu)
        if action == "availability":
            location = _resource_location(payload)
            occupancy = resource_service.location_occupancy(session, location)
            body = _location_view(session, location)
            body.update(occupancy)
            if hu is not None:
                body["hu"] = resource_service.hu_physical(session, hu)
            return {"action": action, "location": body}
        if action == "evaluate":
            location = _resource_location(payload)
            verdict = resource_service.evaluate(
                session, location=location, hu=hu,
                product_id=payload.get("product_id"), qty=payload.get("qty"),
                uom=payload.get("uom"), owner_id=payload.get("owner_id"))
            return {"action": action, "verdict": verdict,
                    "hu": None if hu is None else resource_service.hu_physical(session, hu)}
        candidates = resource_service.legal_candidates(
            session, warehouse_id=payload["warehouse_id"], hu=hu,
            product_id=payload.get("product_id"), qty=payload.get("qty"),
            uom=payload.get("uom"), owner_id=payload.get("owner_id"))
        return {"action": action, "candidates": candidates}

    def _resource_location(payload: dict) -> object:
        from factoryflow.domain.models import Location

        location = session.get(Location, payload["location_id"])
        if location is None:
            raise ValidationError(f"unknown location {payload['location_id']}")
        scope = _require_scope()
        if not scope.is_global and location.warehouse_id not in scope.warehouse_ids:
            from factoryflow.security import ScopeViolation

            raise ScopeViolation("location is not available")
        return location

    def stack_admin(payload: dict) -> dict:
        """Stack configuration and physical occupancy."""
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.services import resource_service, stack_service

        action = payload["action"]
        if action == "create_stack":
            row = stack_service.create_stack(
                session, location_id=payload["location_id"], code=payload["code"],
                max_layers=payload.get("max_layers", 2),
                max_total_weight=payload.get("max_total_weight"),
                allowed_hu_types=payload.get("allowed_hu_types"))
            _audit_resource("stack.created", "storage_stack", row.code,
                            {"location_id": row.location_id,
                             "max_layers": row.max_layers})
            return {"action": action, "stack": {"id": row.id, "code": row.code,
                                                "max_layers": row.max_layers},
                    "positions": stack_service.positions(session, stack_id=row.id)}
        if action == "set_position":
            row = stack_service.set_position(
                session, stack_id=payload["stack_id"], layer_no=payload["layer_no"],
                position_no=payload.get("position_no", 1),
                weight_limit=payload.get("weight_limit"))
            return {"action": action, "position": {
                "id": row.id, "layer_no": row.layer_no, "position_no": row.position_no,
                "weight_limit": None if row.weight_limit is None else str(row.weight_limit)}}
        if action == "positions":
            return {"action": action,
                    "positions": stack_service.positions(session, stack_id=payload["stack_id"])}
        hu = session.scalar(select(HandlingUnit).where(
            HandlingUnit.code == payload["hu_code"]))
        if hu is not None and action == "set_hu_physical":
            _authorize_hu(hu)
            for field in ("tare_weight_kg", "net_weight_kg", "length_cm", "width_cm",
                          "height_cm"):
                if payload.get(field) is not None:
                    value = Decimal(str(payload[field]))
                    if value < 0:
                        raise ValidationError(f"{field} cannot be negative")
                    setattr(hu, field, value)
            if payload.get("net_weight_kg") is not None:
                # Tie the measurement to the goods it measured: after a repack it is stale.
                hu.net_weight_digest = resource_service.content_digest(session, hu)
            session.flush()
            _audit_resource("resource.configured", "handling_unit", hu.code,
                            {"fields": [k for k in ("tare_weight_kg", "net_weight_kg",
                                                    "length_cm", "width_cm", "height_cm")
                                        if payload.get(k) is not None]})
            return {"action": action,
                    "hu": resource_service.hu_physical(session, hu)}
        if hu is None:
            raise ValidationError(f"unknown HU {payload['hu_code']!r}")
        _authorize_hu(hu)
        if action == "place":
            row = stack_service.place(
                session, hu=hu, location_id=payload["location_id"],
                layer_no=payload["layer_no"], position_no=payload.get("position_no", 1))
            _audit_resource("stack.placed", "handling_unit", hu.code,
                            {"layer_no": row.layer_no, "position_no": row.position_no})
            return {"action": action, "position": {
                "id": row.id, "layer_no": row.layer_no, "position_no": row.position_no},
                "reachability": stack_service.reachability(session, hu)}
        stack_service.release(session, hu=hu)
        _audit_resource("stack.released", "handling_unit", hu.code, {})
        return {"action": action, "reachability": stack_service.reachability(session, hu)}

    def accessibility_admin(payload: dict) -> dict:
        """Reachability, removal plan and the removal task lifecycle."""
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.services import stack_service

        action = payload["action"]
        if action in ("reachability", "plan"):
            hu = session.scalar(select(HandlingUnit).where(
                HandlingUnit.code == payload["hu_code"]))
            if hu is None:
                raise ValidationError(f"unknown HU {payload['hu_code']!r}")
            _authorize_hu(hu)
            if action == "reachability":
                return {"action": action,
                        "reachability": stack_service.reachability(session, hu)}
            return {"action": action,
                    "plan": stack_service.plan_removal(session, hu=hu, actor=_actor())}
        if action == "create_removal_task":
            hu = session.scalar(select(HandlingUnit).where(
                HandlingUnit.code == payload["hu_code"]))
            if hu is None:
                raise ValidationError(f"unknown HU {payload['hu_code']!r}")
            _authorize_hu(hu)
            task = stack_service.create_removal_task(
                session, hu=hu, to_location_id=payload["to_location_id"],
                actor=_actor(), reason=payload.get("reason"))
            _audit_resource("removal.task_created", "warehouse_task", task.task_no,
                            {"hu": hu.code})
            return {"action": action,
                    "task": {"task_id": task.id, "task_no": task.task_no,
                             "state": task.state, "params": task.params}}
        if action == "confirm_removal_task":
            result = stack_service.confirm_removal_task(
                session, task_id=payload["task_id"], actor=_actor())
            _audit_resource("removal.task_confirmed", "warehouse_task",
                            result["task_no"], {"hu": result["hu_code"]})
            return {"action": action, "task": {
                "task_id": result["task_id"], "task_no": result["task_no"],
                "state": result["state"]}, "reachability": result["reachability"]}
        task = stack_service.cancel_removal_task(
            session, task_id=payload["task_id"], reason=payload.get("reason"),
            actor=_actor())
        _audit_resource("removal.task_cancelled", "warehouse_task", task.task_no,
                        {"reason": payload.get("reason")})
        return {"action": action,
                "task": {"task_id": task.id, "task_no": task.task_no,
                         "state": task.state}}

    def _scoped_structure_query(session, entity: str, model, scope):
        """The rows this caller may see, as a SQL query.

        Shared vocabulary (owner, unit, site, location type) is readable with the master-data
        read permission; warehouse-owned rows are filtered by the warehouse scope; a product is
        filtered by owner. Nothing is filtered in Python after the query.
        """
        from factoryflow.domain.masterdata import LocationType, Owner, Site, Uom, Zone
        from factoryflow.domain.models import Location as _Location
        from factoryflow.domain.models import Warehouse as _Warehouse

        stmt = select(model)
        if entity in ("owner", "uom", "site", "location_type"):
            return stmt
        if scope.is_global:
            return stmt
        if entity == "warehouse":
            return stmt.where(_Warehouse.id.in_(sorted(scope.warehouse_ids) or [-1]))
        if entity in ("zone", "location"):
            return stmt.where(model.warehouse_id.in_(sorted(scope.warehouse_ids) or [-1]))
        if entity == "product":
            return stmt.where(model.owner_id.in_(sorted(scope.owner_ids) or [-1]))
        return stmt

    def _structure_target(session, entity: str, model, payload: dict, scope):
        """Resolve the object a write addresses — by stable id, or by a complete business key.

        A zone or location code is unique *per warehouse*; resolving it by code alone would edit
        whichever warehouse happened to be first. The server therefore demands the id or the
        warehouse, and refuses an ambiguous key instead of guessing.
        """
        from factoryflow.domain.models import Location as _Location
        from factoryflow.domain.models import Warehouse as _Warehouse

        if payload.get("id") is not None:
            row = session.get(model, int(payload["id"]))
            if row is None:
                raise ValidationError(f"unknown {entity} id {payload['id']}")
        else:
            code = payload.get("code")
            if not code:
                raise ValidationError("code or id is required")
            stmt = select(model).where(model.code == code)
            if entity in ("zone", "location"):
                warehouse_id = payload.get("warehouse_id")
                if warehouse_id is None:
                    matches = session.scalars(stmt.limit(2)).all()
                    if len(matches) > 1:
                        raise ValidationError(
                            f"{entity} code {code!r} exists in more than one warehouse; "
                            "send warehouse_id or id")
                    row = matches[0] if matches else None
                else:
                    all_warehouses = stmt.where(
                        model.warehouse_id == int(warehouse_id))
                    row = session.scalar(all_warehouses)
            else:
                row = session.scalar(stmt)
            if row is None:
                raise ValidationError(f"unknown {entity} {code!r}")
        if scope.is_global:
            return row
        warehouse_id = getattr(row, "warehouse_id", None)
        if entity == "warehouse":
            if row.id not in scope.warehouse_ids:
                raise ValidationError(f"unknown {entity}")
        elif entity in ("zone", "location") and warehouse_id not in scope.warehouse_ids:
            raise ValidationError(f"unknown {entity}")
        elif entity == "product":
            owner_id = getattr(row, "owner_id", None)
            if owner_id is not None and owner_id not in scope.owner_ids:
                raise ValidationError(f"unknown {entity}")
        elif entity == "owner":
            if row.id not in scope.owner_ids:
                raise ValidationError(f"unknown {entity}")
        return row

    def warehouse_structure_admin(payload: dict) -> dict:
        """Site / warehouse / zone / location / owner / unit maintenance.

        Each entity has its own lifecycle. They are dispatched explicitly rather than through
        one shared `setattr` loop: a warehouse's parent site and a unit's decimal flag are not
        the same kind of fact, and a browser must not be able to change either by accident.
        """
        from factoryflow.domain.masterdata import LocationType, Owner, Site, Uom, Zone
        from factoryflow.domain.models import Location as _Location
        from factoryflow.domain.models import Warehouse

        action, entity = payload["action"], payload["entity"]
        model = {"site": Site, "warehouse": Warehouse, "zone": Zone,
                 "location": _Location, "location_type": LocationType,
                 "owner": Owner, "uom": Uom}[entity]

        if action == "list":
            # Scope first, in SQL: a structure list must never enumerate another warehouse.
            stmt = _scoped_structure_query(session, entity, model, scope)
            if payload.get("warehouse_id") is not None and entity in ("zone", "location"):
                scope.assert_warehouse(int(payload["warehouse_id"]))
                stmt = stmt.where(model.warehouse_id == int(payload["warehouse_id"]))
            if payload.get("search"):
                needle = f"%{str(payload['search']).strip()}%"
                stmt = stmt.where(or_(model.code.ilike(needle), model.name.ilike(needle)))
            rows = session.scalars(stmt.order_by(model.id)).all()
            return {"action": action, "entity": entity,
                    "rows": [_structure_row(session, entity, row) for row in rows]}

        if action == "create":
            if entity == "owner":
                row = masterdata_service.create_owner(
                    session, code=payload["code"], name=payload["name"])
            elif entity == "uom":
                row = masterdata_service.create_uom(
                    session, code=payload["code"], name=payload["name"],
                    decimals_allowed=bool(payload.get("decimals_allowed", False)))
            elif entity == "site":
                row = masterdata_service.create_site(
                    session, code=payload["code"], name=payload["name"],
                    timezone=payload.get("timezone", "Asia/Shanghai"))
            elif entity == "warehouse":
                row = masterdata_service.create_warehouse(
                    session, code=payload["code"], name=payload["name"],
                    site_id=payload.get("site_id"))
            elif entity == "zone":
                row = masterdata_service.create_zone(
                    session, warehouse_id=payload["warehouse_id"], code=payload["code"],
                    name=payload["name"], kind=payload.get("kind", "bulk"))
            elif entity == "location_type":
                row = masterdata_service.create_location_type(
                    session, code=payload["code"], name=payload["name"],
                    kind=payload.get("kind", "shelf"),
                    allocatable=payload.get("allocatable", True))
            else:
                row = masterdata_service.create_location(
                    session, warehouse_id=payload["warehouse_id"], code=payload["code"],
                    name=payload["name"], zone_id=payload.get("zone_id"),
                    location_type_id=payload.get("location_type_id"),
                    kind=payload.get("kind", "bulk"),
                    access=payload.get("access", "ground"),
                    mixing=payload.get("mixing", "mixed"),
                    capacity=payload.get("capacity"),
                    capacity_uom=payload.get("capacity_uom"),
                    max_weight=payload.get("max_weight"),
                    pick_sequence=payload.get("pick_sequence", 0))
            audit_business(session, action="masterdata.created", entity=entity,
                           entity_id=row.id, actor=_actor(), metadata={"code": row.code})
            session.flush()
            return {"action": action, "entity": entity, "id": row.id,
                    "row": _structure_row(session, entity, row)}

        row = _structure_target(session, entity, model, payload, scope)

        if action in ("disable", "enable"):
            masterdata_service.deactivate(session, row) if action == "disable" \
                else masterdata_service.activate(session, row)
            audit_business(session, action=f"masterdata.{action}d", entity=entity,
                           entity_id=row.code, actor=_actor())
            session.flush()
            return {"action": action, "entity": entity, "id": row.id,
                    "row": _structure_row(session, entity, row)}

        if action == "update":
            from factoryflow.services import config_guard

            # Behaviour-carrying and physical changes are guarded: the caller must present the
            # digest of a preview it made against these same facts, and the guard re-evaluates
            # under the warehouse lock before writing (P0007 review §1).
            protected = config_guard.protected_fields(entity, payload)
            if entity in ("zone", "location", "location_type") and protected:
                config_guard.apply_change(
                    session, scope=scope, entity=entity, entity_id=row.id,
                    changes=protected, expected_digest=payload.get("impact_digest") or "",
                    actor=_actor())
                payload = {key: value for key, value in payload.items()
                           if key not in protected}
                if not payload.keys() - {"action", "entity", "code", "id", "warehouse_id",
                                         "impact_digest"}:
                    return {"action": action, "entity": entity, "id": row.id,
                            "row": _structure_row(session, entity, row)}
            _apply_structure_update(session, entity, row, payload)
            audit_business(session, action="masterdata.updated", entity=entity,
                           entity_id=row.code, actor=_actor(),
                           metadata={"fields": sorted(
                               key for key in payload
                               if key not in ("action", "entity", "code"))})
            session.flush()
            return {"action": action, "entity": entity, "id": row.id,
                    "row": _structure_row(session, entity, row)}

        raise ValidationError(f"unknown action {action!r} for {entity}")

    def product_admin(payload: dict) -> dict:
        """Product master data (P0005.2 §3.1)."""
        from factoryflow.domain.models import Product

        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        action = payload["action"]
        if action == "list":
            from factoryflow.domain.masterdata import Owner as _Owner

            stmt = select(Product).order_by(Product.id)
            if not data_scope.is_global:
                stmt = stmt.where(Product.owner_id.in_(data_scope.owner_ids))
            rows = session.scalars(stmt).all()
            return {"action": action, "products": [
                {"id": row.id, "sku": row.sku, "name": row.name, "uom": row.uom,
                 "owner_id": row.owner_id,
                 "owner_code": (session.get(_Owner, row.owner_id).code
                                if row.owner_id else None),
                 "category": getattr(row, "category", None),
                 "batch_tracked": row.batch_tracked,
                 "serial_controlled": row.serial_controlled,
                 "serial_policy": getattr(row, "serial_policy", None),
                 "inspection_required": bool(getattr(row, "inspection_required", False)),
                 "decimals_allowed": getattr(row, "decimals_allowed", False),
                 "unit_net_weight_kg": None if row.unit_net_weight_kg is None
                 else str(row.unit_net_weight_kg),
                 "unit_volume_l": None if row.unit_volume_l is None
                 else str(row.unit_volume_l),
                 "active": getattr(row, "active", True)} for row in rows]}
        if action == "create":
            product = masterdata_service.create_product(
                session, sku=payload["sku"], name=payload["name"],
                uom=payload.get("uom", "EA"),
                owner_id=_scoped_owner(data_scope, payload.get("owner_id"), what="物料"),
                batch_tracked=payload.get("batch_tracked", False),
                serial_controlled=payload.get("serial_controlled", False),
                decimals_allowed=payload.get("decimals_allowed", False),
                unit_net_weight_kg=payload.get("unit_net_weight_kg"),
                unit_volume_l=payload.get("unit_volume_l"))
            if payload.get("category"):
                product.category = payload["category"]
            if payload.get("inspection_required"):
                product.inspection_required = True
            audit_business(session, action="product.created", entity="product",
                           entity_id=product.id, actor=_actor(),
                           metadata={"sku": product.sku, "uom": product.uom})
            session.flush()
            return {"action": action, "product": {"id": product.id,
                                                  "sku": product.sku,
                                                  "uom": product.uom}}
        product = session.get(Product, payload["product_id"])
        if not product or (not data_scope.is_global and product.owner_id not in data_scope.owner_ids):
            raise ScopeViolation("未找到可维护的物料。")
        if action == "update":
            # Name and category are the editable facts. The base unit and the owner are part
            # of the inventory identity: changing them would rewrite what existing stock is.
            if "uom" in payload and payload["uom"] != product.uom:
                raise ValidationError(
                    f"product {product.sku}: the base unit is part of the stock identity "
                    "and cannot be changed")
            if "owner_id" in payload and payload["owner_id"] not in (None, product.owner_id):
                raise ValidationError(
                    f"product {product.sku}: the owner is part of the stock identity "
                    "and cannot be changed")
            if payload.get("name") is not None:
                product.name = str(payload["name"]).strip() or product.name
            from factoryflow.services import config_guard

            # Physical facts and the category participate in storage limits: they are applied
            # through the same guard as the console's impact preview.
            protected = config_guard.protected_fields("product", payload)
            if protected:
                config_guard.apply_change(
                    session, scope=scope, entity="product", entity_id=product.id,
                    changes=protected, expected_digest=payload.get("impact_digest") or "",
                    actor=_actor(), expected_version=payload.get("expected_version"))
            audit_business(session, action="product.updated", entity="product",
                           entity_id=product.id, actor=_actor(),
                           metadata={"fields": sorted(
                               key for key in ("name", "category", "unit_net_weight_kg",
                                               "unit_volume_l") if key in payload)})
            session.flush()
            return {"action": action, "product": {
                "id": product.id, "sku": product.sku, "name": product.name,
                "category": getattr(product, "category", None)}}
        if action == "disable":
            if payload.get("sku") is not None:
                raise ValidationError("disable identifies the product by product_id only")
            masterdata_service.deactivate(session, product)
            audit_business(session, action="product.disabled", entity="product",
                           entity_id=product.id, actor=_actor(),
                           metadata={"sku": product.sku})
            session.flush()
            return {"action": action, "product": {"id": product.id,
                                                  "active": product.active}}
        # set_flags: tracking flags are facts about how the product is handled; changing
        # them is allowed only while the product has no stock (history must stay true).
        if masterdata_service.referenced_by_stock(session, product_id=product.id):
            raise ValidationError(
                f"product {product.sku} already has stock; tracking flags are frozen"
            )
        if "inspection_required" in payload:
            # Inspection policy is master data, not a per-receipt argument: it decides
            # whether a receipt lands in QUARANTINE (P0005.5 A).
            product.inspection_required = bool(payload["inspection_required"])
        if "batch_tracked" in payload:
            product.batch_tracked = bool(payload["batch_tracked"])
        if "serial_controlled" in payload:
            product.serial_controlled = bool(payload["serial_controlled"])
        if product.batch_tracked and product.serial_controlled:
            raise ValidationError("batch and serial tracking are alternatives")
        if product.serial_controlled and product.decimals_allowed:
            raise ValidationError("serial-controlled products cannot allow decimals")
        audit_business(session, action="product.flags_changed", entity="product",
                       entity_id=product.id, actor=_actor(),
                       metadata={"batch_tracked": product.batch_tracked,
                                 "serial_controlled": product.serial_controlled})
        session.flush()
        return {"action": action, "product": {"id": product.id,
                                              "batch_tracked": product.batch_tracked,
                                              "serial_controlled":
                                                  product.serial_controlled}}

    def packing_unit_lifecycle(payload: dict) -> dict:
        """Packing unit lifecycle over the existing HU posting (P0005.2 §3.5)."""
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.domain.outbound import PackingUnit, Shipment
        from factoryflow.services import packing_unit_service

        action = payload["action"]
        scope = _require_scope()

        def _unit(code: str) -> PackingUnit:
            from factoryflow.security.authorization import authorize_object

            unit = session.scalar(select(PackingUnit).where(PackingUnit.code == code))
            if unit is None:
                raise ValidationError(f"unknown packing unit {code!r}")
            # Every unit is authorised through its HU (warehouse + owner), so a unit
            # outside the caller's scope is a 404 - never a silent view of someone else.
            _authorize_hu(_hu(unit))
            authorize_object(session, scope, unit)
            return unit

        def _unit_by_id(unit_id: int) -> PackingUnit:
            from factoryflow.security.authorization import authorize_object

            unit = session.get(PackingUnit, unit_id)
            if unit is None:
                raise ValidationError(f"unknown packing unit {unit_id}")
            _authorize_hu(_hu(unit))
            authorize_object(session, scope, unit)
            return unit

        def _hu(unit: PackingUnit) -> HandlingUnit:
            hu = session.get(HandlingUnit, unit.hu_id) if unit.hu_id else None
            if hu is None:
                raise ValidationError(f"packing unit {unit.code} has no HU")
            return hu

        def _hu_by_id(hu_id: int) -> HandlingUnit:
            hu = session.get(HandlingUnit, hu_id)
            if hu is None:
                raise ValidationError(f"unknown HU {hu_id}")
            _authorize_hu(hu)
            return hu

        if action == "describe":
            return {"action": action,
                    "unit": packing_unit_service.describe(session, _unit(payload["code"]))}
        from factoryflow.services.locks import acquire_scope_lock

        if action in ("pack_staged", "unpack_staged"):
            from factoryflow.services.staging_pack_service import change_staged

            unit = _unit(payload["code"])
            result = change_staged(
                session, scope=scope, unit=unit, order_id=payload["order_id"],
                binding_id=payload["binding_id"], qty=payload["qty"],
                command_ref=payload["command_ref"], actor=_actor(), unload=action == "unpack_staged")
            _audit_unit(f"packing_unit.{action}", unit, result)
            return {"action": action, **result, "unit": packing_unit_service.describe(session, unit)}

        if action in ("open", "seal", "reopen", "unpack", "repack", "link_shipment",
                      "create_repack_task", "cancel"):
            def subject():
                return _hu_by_id(payload["hu_id"]) if action == "open" else _unit(payload["code"])

            warehouse = subject().warehouse_id
            acquire_scope_lock(session, warehouse)
            session.flush()
            session.expire_all()
            if subject().warehouse_id != warehouse:
                raise ValidationError("仓库已改变，请刷新后重试。")
        if action == "open":
            hu = _hu_by_id(payload["hu_id"])
            unit = packing_unit_service.open_unit(
                session, code=payload["code"], hu=hu, actor=_actor(),
                packaging_spec_id=payload.get("packaging_spec_id"),
                note=payload.get("reason"))
            _audit_unit("packing_unit.opened", unit, {"hu_code": hu.code})
            return {"action": action,
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "seal":
            unit = _unit(payload["code"])
            result = packing_unit_service.seal_unit(
                session, unit=unit, actor=_actor(), packages=payload.get("packages"))
            _audit_unit("packing_unit.sealed", unit, result)
            return {"action": action, "content": result["content"],
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "reopen":
            unit = _unit(payload["code"])
            packing_unit_service.reopen_unit(session, unit=unit, actor=_actor(),
                                             reason=payload.get("reason"))
            _audit_unit("packing_unit.reopened", unit, {"reason": payload.get("reason")})
            return {"action": action,
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "unpack":
            unit = _unit(payload["code"])
            target = _hu_by_id(payload["target_hu_id"])
            result = packing_unit_service.unpack_unit(
                session, unit=unit, target_hu=target, actor=_actor(),
                command_ref=payload.get("command_ref")
                or packing_unit_service.payload_ref(unit, "unpack"),
                reason=payload.get("reason"))
            _audit_unit("packing_unit.unpacked", unit, {"moved": result["moved"],
                                                  "target": target.code})
            return {"action": action, "moved": result["moved"],
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "repack":
            unit = _unit(payload["code"])
            result = packing_unit_service.repack_unit(
                session, unit=unit, new_code=payload["new_code"], actor=_actor(),
                hu_type=payload.get("hu_type"),
                packaging_spec_id=payload.get("packaging_spec_id"),
                command_ref=payload.get("command_ref")
                or packing_unit_service.payload_ref(unit, "repack"),
                reason=payload.get("reason"))
            _audit_unit("packing_unit.repacked", unit, {"moved": result["moved"],
                                                  "into": result["replacement"]["hu_code"]})
            return {"action": action, "moved": result["moved"],
                    "replacement": result["replacement"],
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "create_repack_task":
            unit = _unit(payload["code"])
            task = packing_unit_service.create_repack_task(
                session, unit=unit, new_code=payload["new_code"], actor=_actor(),
                hu_type=payload.get("hu_type"),
                packaging_spec_id=payload.get("packaging_spec_id"),
                reason=payload.get("reason"))
            _audit_unit("packing_unit.repack_task_created", unit,
                        {"task_no": task.task_no,
                         "target_code": (task.params or {}).get("target_code")})
            return {"action": action,
                    "task": {"task_id": task.id, "task_no": task.task_no,
                             "kind": task.kind, "state": task.state,
                             "params": task.params},
                    "unit": packing_unit_service.describe(session, unit)}
        if action in ("confirm_repack_task", "cancel_repack_task"):
            from factoryflow.domain.task import WarehouseTask

            task = session.get(WarehouseTask, payload["task_id"])
            if task is None or task.kind != "repack" or task.source_id is None:
                raise ValidationError("unknown repack task")
            unit = _unit_by_id(int(task.source_id))
            if action == "confirm_repack_task":
                result = packing_unit_service.confirm_repack_task(
                    session, task_id=task.id, actor=_actor())
                _audit_unit("packing_unit.repack_task_confirmed", unit,
                            {"task_no": task.task_no, "moved": result["moved"]})
                return {"action": action,
                        "task": {"task_id": task.id, "task_no": task.task_no,
                                 "state": result["state"]},
                        "moved": result["moved"],
                        "replacement": result["replacement"],
                        "unit": packing_unit_service.describe(session, unit)}
            packing_unit_service.cancel_repack_task(
                session, task_id=task.id, reason=payload.get("reason"),
                actor=_actor())
            _audit_unit("packing_unit.repack_task_cancelled", unit,
                        {"task_no": task.task_no, "reason": payload.get("reason")})
            return {"action": action,
                    "task": {"task_id": task.id, "task_no": task.task_no,
                             "state": task.state},
                    "unit": packing_unit_service.describe(session, unit)}
        if action == "link_shipment":
            unit = _unit(payload["code"])
            shipment = session.get(Shipment, payload["shipment_id"])
            if shipment is None:
                raise ValidationError(f"unknown shipment {payload['shipment_id']}")
            from factoryflow.security.authorization import authorize_object

            authorize_object(session, scope, shipment)
            packing_unit_service.link_shipment(session, unit=unit, shipment=shipment,
                                               actor=_actor())
            _audit_unit("packing_unit.linked", unit,
                   {"shipment_no": shipment.shipment_no})
            return {"action": action,
                    "unit": packing_unit_service.describe(session, unit)}
        unit = _unit(payload["code"])
        packing_unit_service.cancel_unit(session, unit=unit, actor=_actor(),
                                         reason=payload.get("reason"))
        _audit_unit("packing_unit.cancelled", unit, {"reason": payload.get("reason")})
        return {"action": action,
                "unit": packing_unit_service.describe(session, unit)}

    def packaging_admin(payload: dict) -> dict:
        """Packaging specs and package→base-unit conversion (P0005.2 §3.4)."""
        from factoryflow.services import packaging_service

        action = payload["action"]
        if action == "list":
            return {"action": action,
                    "specs": packaging_service.list_specs(
                        session, product_id=payload.get("product_id"))}
        if action == "create":
            spec = packaging_service.create_spec(
                session, product_id=payload["product_id"], code=payload["code"],
                qty_per=payload["qty_per"], uom=payload["uom"])
            audit_business(session, action="packaging_spec.created", entity="packaging_spec",
                           entity_id=f"{spec.product_id}:{spec.code}", actor=_actor(),
                           metadata={"qty_per": str(spec.qty_per), "uom": spec.uom})
            session.flush()
            return {"action": action,
                    "spec": {"id": spec.id, "code": spec.code,
                             "qty_per": str(spec.qty_per), "uom": spec.uom}}
        if action == "enable":
            from factoryflow.domain.masterdata import PackagingSpec

            spec = session.scalar(select(PackagingSpec).where(
                PackagingSpec.product_id == payload["product_id"],
                PackagingSpec.code == payload["code"]))
            if spec is None:
                raise ValidationError(f"unknown packaging spec {payload['code']!r}")
            spec.active = True
            audit_business(session, action="packaging_spec.enabled", entity="packaging_spec",
                           entity_id=f"{spec.product_id}:{spec.code}", actor=_actor())
            session.flush()
            return {"action": action, "spec": {"id": spec.id, "code": spec.code,
                                               "qty_per": str(spec.qty_per),
                                               "uom": spec.uom, "active": spec.active}}
        if action == "retire":
            spec = packaging_service.retire_spec(
                session, code=payload["code"], product_id=payload["product_id"])
            audit_business(session, action="packaging_spec.retired", entity="packaging_spec",
                           entity_id=f"{spec.product_id}:{spec.code}", actor=_actor())
            session.flush()
            return {"action": action, "spec": {"id": spec.id, "active": spec.active}}
        amount, uom = packaging_service.packaging_to_base(
            session, product_id=payload["product_id"], code=payload["code"],
            packages=payload["packages"])
        audit_business(session, action="packaging_spec.converted", entity="packaging_spec",
                       entity_id=f"{payload['product_id']}:{payload['code']}",
                       actor=_actor(),
                       metadata={"packages": str(payload["packages"]),
                                 "amount": str(amount), "uom": uom})
        session.flush()
        return {"action": action, "amount": str(amount), "uom": uom}

    def uom_conversion_admin(payload: dict) -> dict:
        """Exact UoM conversions only (P0005.2 §3.4)."""
        from factoryflow.services import packaging_service

        action = payload["action"]
        if action == "list":
            return {"action": action,
                    "conversions": packaging_service.list_conversions(session)}
        row = packaging_service.create_conversion(
            session, from_uom=payload["from_uom"], to_uom=payload["to_uom"],
            factor=payload["factor"])
        audit_business(session, action="uom_conversion.created", entity="uom_conversion",
                       entity_id=f"{row.from_uom}->{row.to_uom}", actor=_actor(),
                       metadata={"factor": str(row.factor)})
        session.flush()
        return {"action": action,
                "conversion": {"from_uom": row.from_uom, "to_uom": row.to_uom,
                               "factor": str(row.factor)}}

    def lot_serial_admin(payload: dict) -> dict:
        """Batch and serial master data (P0005.2 §3.1)."""
        from sqlalchemy import select

        from factoryflow.domain.models import Product
        from factoryflow.security import ScopeViolation
        from factoryflow.services import packaging_service

        action = payload["action"]
        data_scope = _require_scope()
        if action == "list_lots":
            return {"action": action, "lots": packaging_service.list_lots(
                session, product_id=payload.get("product_id"), scope=data_scope)}
        field = "code" if action == "create_lot" else "serial_no"
        if not payload.get("product_id") or not payload.get(field, "").strip():
            raise ValidationError("请选择物料并填写批次或序列号。")
        if payload[field].strip() != payload[field]:
            raise ValidationError("批次或序列号首尾不能含有空格。")
        product = session.scalar(select(Product).where(Product.id == payload["product_id"])
                                 .with_for_update().execution_options(populate_existing=True))
        if not product or (not data_scope.is_global and product.owner_id not in data_scope.owner_ids):
            raise ScopeViolation("未找到可维护的物料。")
        if not product.active:
            raise ValidationError("物料已停用。")
        if action == "create_lot":
            lot = packaging_service.register_lot(
                session, product_id=payload["product_id"], code=payload["code"],
                expiry_date=_date(payload.get("expiry_date")),
                manufactured_on=_date(payload.get("manufactured_on")),
                supplier_lot=payload.get("supplier_lot"))
            audit_business(session, action="lot.created", entity="lot",
                           entity_id=f"{lot.product_id}:{lot.code}", actor=_actor())
            session.flush()
            return {"action": action,
                    "lot": {"id": lot.id, "code": lot.code,
                            "product_id": lot.product_id}}
        serial = packaging_service.register_serial(
            session, product_id=payload["product_id"],
            serial_no=payload["serial_no"])
        audit_business(session, action="serial.created", entity="serial",
                       entity_id=f"{serial.product_id}:{serial.serial_no}", actor=_actor())
        session.flush()
        return {"action": action,
                "serial": {"id": serial.id, "serial_no": serial.serial_no}}

    def hu_type_admin(payload: dict) -> dict:
        """HU type master data (P0005.2 §3.2)."""
        from factoryflow.services import equipment_service
        from factoryflow.security import ScopeViolation

        action = payload["action"]
        if action == "list":
            from factoryflow.domain.hu import HuType

            rows = session.scalars(select(HuType).order_by(HuType.code)).all()
            return {
                "action": action,
                "hu_types": [
                    {"code": row.code, "name": row.name,
                     "mixing_policy": row.mixing_policy, "status": row.status,
                     "can_hold": row.can_hold,
                     "max_weight_kg": None if row.max_weight_kg is None
                     else str(row.max_weight_kg),
                     "capacity_l": None if row.capacity_l is None
                     else str(row.capacity_l),
                     "max_bearing_weight_kg": None
                     if getattr(row, "max_bearing_weight_kg", None) is None
                     else str(row.max_bearing_weight_kg),
                     "tare_weight_kg": None if getattr(row, "tare_weight_kg", None) is None
                     else str(row.tare_weight_kg)}
                    for row in rows
                ],
            }
        if action == "update":
            from factoryflow.domain.hu import HandlingUnit, HuType
            from factoryflow.domain.models import StockBalance

            row = session.scalar(select(HuType).where(HuType.code == payload["code"]))
            if row is None:
                raise ValidationError(f"unknown HU type {payload['code']!r}")
            editing_mixing = ("mixing_policy" in payload
                              and payload["mixing_policy"] != row.mixing_policy)
            if editing_mixing:
                loaded = session.scalar(
                    select(func.count()).select_from(StockBalance)
                    .join(HandlingUnit, HandlingUnit.id == StockBalance.identity_id)
                    .where(HandlingUnit.hu_type_code == row.code,
                           StockBalance.on_hand > 0))
                if loaded:
                    raise ValidationError(
                        f"HU type {row.code} has loaded containers; its mixing policy is frozen")
            from factoryflow.services import config_guard

            protected = config_guard.protected_fields("hu_type", payload)
            if protected:
                # Mixing, nesting and physical limits are shared facts: they apply to containers
                # in every warehouse, including ones created later (P0007 §3.4).
                config_guard.apply_change(
                    session, scope=scope, entity="hu_type", entity_id=row.id,
                    changes=protected, expected_digest=payload.get("impact_digest") or "",
                    actor=_actor())
                payload = {key: value for key, value in payload.items()
                           if key not in protected}
            for field_name in ("name",):
                if field_name in payload:
                    setattr(row, field_name, payload[field_name])
            audit_business(session, action="hu_type.updated", entity="hu_type",
                           entity_id=row.code, actor=_actor(),
                           metadata={"fields": sorted(payload)})
            session.flush()
            return {"action": action, "hu_type": {"code": row.code, "name": row.name,
                                                  "mixing_policy": row.mixing_policy,
                                                  "status": row.status}}
        if action == "create":
            row = equipment_service.create_hu_type(
                session, code=payload["code"], name=payload.get("name", ""),
                mixing_policy=payload.get("mixing_policy", "SINGLE_IDENTITY"),
                max_weight_kg=payload.get("max_weight_kg"),
                capacity_l=payload.get("capacity_l"),
                can_hold=payload.get("can_hold"),
                allowed_carrier_types=payload.get("allowed_carrier_types"),
            )
            for field in ("tare_weight_kg", "max_bearing_weight_kg", "length_cm",
                          "width_cm", "height_cm"):
                if payload.get(field) is not None:
                    value = Decimal(str(payload[field]))
                    if value < 0:
                        raise ValidationError(f"{field} cannot be negative")
                    setattr(row, field, value)
            session.flush()
            audit_business(session, action="hu_type.created", entity="hu_type",
                           entity_id=row.code, actor=_actor(),
                           metadata={"mixing_policy": row.mixing_policy,
                                     "tare_weight_kg": None if row.tare_weight_kg is None
                                     else str(row.tare_weight_kg)})
            session.flush()
            return {"action": action,
                    "hu_type": {"code": row.code, "mixing_policy": row.mixing_policy,
                                "status": row.status}}
        status = "disabled" if action == "disable" else "active"
        row = equipment_service.set_hu_type_status(session, code=payload["code"],
                                                   status=status)
        audit_business(session, action="hu_type.status_changed", entity="hu_type",
                       entity_id=row.code, actor=_actor(), metadata={"status": status})
        session.flush()
        return {"action": action, "hu_type": {"code": row.code, "status": row.status}}

    def carrier_lifecycle(payload: dict) -> dict:
        """Carrier registration, binding, recovery and retirement (P0005.2 §3.3)."""
        from factoryflow.domain.hu import Carrier, HandlingUnit
        from factoryflow.security import ScopeViolation

        from factoryflow.services import equipment_service

        action = payload["action"]
        scope = _require_scope()

        def _carrier(code: str) -> Carrier:
            """A carrier is visible when its load is, or when it belongs to the scope.

            Listing or unbinding "everything in the table" would leak other warehouses'
            equipment, so an unbound carrier is only visible to its owner and a bound one
            only to whoever may see the HU it carries.
            """
            row = session.scalar(select(Carrier).where(Carrier.code == code))
            if row is None:
                raise ScopeViolation("carrier is not available")
            if row.current_hu_id is not None:
                hu = session.get(HandlingUnit, row.current_hu_id)
                if hu is None:
                    raise ScopeViolation("carrier load is not available")
                _authorize_hu(hu)
            elif row.owner_id is not None and not scope.is_global:
                if row.owner_id not in scope.owner_ids:
                    raise ScopeViolation("carrier is not available")
            elif row.owner_id is None and not scope.is_global:
                # An unowned carrier has no owner scope to prove; only a global principal
                # may administer it. Never "no owner means everyone".
                raise ScopeViolation("carrier is not available")
            return row

        if action == "list":
            rows = session.scalars(select(Carrier).order_by(Carrier.code)).all()
            visible = []
            for row in rows:
                try:
                    _carrier(row.code)
                except ScopeViolation:
                    continue
                visible.append(row)
            return {
                "action": action,
                "carriers": [
                    {"code": row.code, "carrier_type": row.carrier_type,
                     "model": row.model, "carrier_status": row.carrier_status,
                     "owner_id": row.owner_id,
                     "current_hu_id": row.current_hu_id,
                     "tare_weight_kg": None if row.tare_weight_kg is None
                     else str(row.tare_weight_kg),
                     "max_weight_kg": None if row.max_weight_kg is None
                     else str(row.max_weight_kg),
                     "max_bearing_weight_kg": None
                     if getattr(row, "max_bearing_weight_kg", None) is None
                     else str(row.max_bearing_weight_kg)}
                    for row in visible
                ],
            }
        if action == "register":
            owner_id = payload.get("owner_id")
            if owner_id is None and not scope.is_global:
                if len(scope.owner_ids) != 1:
                    raise ValidationError(
                        "registering a carrier needs an explicit owner or a single-owner scope"
                    )
                owner_id = next(iter(scope.owner_ids))
            elif owner_id is not None and not scope.is_global and owner_id not in scope.owner_ids:
                raise ScopeViolation("owner is outside the caller's scope")
            row = equipment_service.register_carrier(
                session, code=payload["carrier_code"],
                carrier_type=payload.get("carrier_type", "pallet"),
                model=payload.get("model"), owner_id=owner_id,
            )
            for field in ("tare_weight_kg", "max_weight_kg", "max_capacity_l",
                          "max_bearing_weight_kg"):
                if payload.get(field) is not None:
                    value = Decimal(str(payload[field]))
                    if value < 0:
                        raise ValidationError(f"{field} cannot be negative")
                    setattr(row, field, value)
            session.flush()
            audit_business(session, action="carrier.registered", entity="carrier",
                           entity_id=row.code, actor=_actor(),
                           metadata={"carrier_type": row.carrier_type})
            session.flush()
            return {"action": action, "carrier": {"code": row.code,
                                                  "carrier_status": row.carrier_status}}
        if action == "update":
            row = _carrier(payload["carrier_code"])
            if row.carrier_status == "departed":
                raise ValidationError(
                    f"carrier {row.code} has left the site; recover it before editing")
            if "carrier_type" in payload and payload["carrier_type"] != row.carrier_type \
                    and row.current_hu_id is not None:
                raise ValidationError(
                    f"carrier {row.code} is carrying a load; its type cannot change now")
            for field_name in ("carrier_type", "model", "tare_weight_kg", "max_weight_kg",
                               "max_capacity_l", "max_bearing_weight_kg"):
                if field_name not in payload:
                    continue
                value = payload[field_name]
                if field_name in ("tare_weight_kg", "max_weight_kg", "max_capacity_l",
                                  "max_bearing_weight_kg") and value is not None:
                    value = Decimal(str(value))
                    if value < 0:
                        raise ValidationError(f"{field_name} cannot be negative")
                setattr(row, field_name, value)
            audit_business(session, action="carrier.updated", entity="carrier",
                           entity_id=row.code, actor=_actor(),
                           metadata={"fields": sorted(payload)})
            session.flush()
            return {"action": action, "carrier": {"code": row.code,
                                                  "carrier_type": row.carrier_type,
                                                  "model": row.model,
                                                  "carrier_status": row.carrier_status}}
        if action == "retire":
            row = _carrier(payload["carrier_code"])
            equipment_service.retire_carrier(session, carrier_code=row.code)
            audit_business(session, action="carrier.retired", entity="carrier",
                           entity_id=row.code, actor=_actor())
            session.flush()
            return {"action": action, "carrier": {"code": row.code,
                                                  "carrier_status": row.carrier_status}}
        if action == "unbind":
            row = _carrier(payload["carrier_code"])
            equipment_service.unbind_carrier(
                session, carrier_code=row.code, reason=payload.get("reason"))
            audit_business(session, action="carrier.unbound", entity="carrier",
                           entity_id=row.code, actor=_actor())
            session.flush()
            return {"action": action, "carrier": {"code": row.code,
                                                  "carrier_status": row.carrier_status}}
        if action == "recover":
            row = _carrier(payload["carrier_code"])
            equipment_service.recover_carrier(
                session, carrier_code=row.code, model=payload.get("model"))
            audit_business(session, action="carrier.recovered", entity="carrier",
                           entity_id=row.code, actor=_actor())
            session.flush()
            return {"action": action, "carrier": {"code": row.code,
                                                  "carrier_status": row.carrier_status}}
        # bind
        hu = session.scalar(
            select(HandlingUnit).where(HandlingUnit.code == payload["hu_code"])
        )
        if hu is None:
            raise ScopeViolation("handling unit is not available")
        _authorize_hu(hu)
        row = _carrier(payload["carrier_code"])
        equipment_service.bind_carrier(session, carrier_code=row.code, hu=hu)
        audit_business(session, action="carrier.bound", entity="carrier",
                       entity_id=row.code, actor=_actor(),
                       metadata={"hu": hu.code})
        session.flush()
        return {"action": action,
                "carrier": {"code": row.code, "carrier_status": row.carrier_status,
                            "current_hu_id": row.current_hu_id}}

    def query_hu_contents(payload: dict) -> dict:
        from sqlalchemy import select

        from factoryflow.domain.hu import HandlingUnit

        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        hu = session.execute(
            data_scope.apply(
                select(HandlingUnit).where(HandlingUnit.code == payload["hu_code"]),
                HandlingUnit,
            )
        ).scalar_one_or_none()
        if hu is None:
            # Filtered in SQL: a HU of another owner/warehouse reads as unknown.
            raise ScopeViolation("unknown handling unit")
        return {
            "items": hu_service.contents(
                session, hu, include_nested=bool(payload.get("include_nested"))
            )
        }

    def create_zone(payload: dict) -> dict:
        """Create a zone in an authorised warehouse (RP-01 W4-2A).

        Zones are shared warehouse master data, so only the warehouse scope applies -
        no owner scope is invented for them.
        """
        from factoryflow.domain.models import Warehouse
        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        warehouse = session.get(Warehouse, payload["warehouse_id"])
        if warehouse is None or not _in_scope_warehouse(data_scope, warehouse.id):
            # Absent and out-of-scope stay indistinguishable.
            raise ScopeViolation("warehouse is not available")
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
        data_scope = _require_scope()
        report = reservation_service.rebuild_reserved(
            session, mode="dry_run", warehouse_id=warehouse_id,
            threshold=payload.get("threshold", 0), data_scope=data_scope,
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
            data_scope=_require_scope(),
            grant=payload.get("_approval_grant"),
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


    def query_inbound(payload: dict) -> dict:
        """Inbound reads, authorised per branch (RP-01 W4-1A)."""
        from factoryflow.domain.inbound import InboundOrder
        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        if payload.get("receipt_id") is not None:
            from factoryflow.domain.inbound import Receipt

            receipt = session.get(Receipt, payload["receipt_id"])
            # Absent and out-of-scope are indistinguishable (404 at the edge).
            if receipt is None or not _in_scope(data_scope, receipt.warehouse_id, receipt.owner_id):
                raise ScopeViolation("receipt is not available")
            return {
                "kind": "receipt",
                "document": inbound_service.receipt_view(session, payload["receipt_id"]),
            }
        if payload.get("inbound_order_id") is not None:
            order = session.get(InboundOrder, payload["inbound_order_id"])
            if order is None or not _in_scope(data_scope, order.warehouse_id, order.owner_id):
                raise ScopeViolation("inbound order is not available")
            return {
                "kind": "inbound_order",
                "document": {
                    "id": order.id,
                    "order_no": order.order_no,
                    "owner_id": order.owner_id,
                    "warehouse_id": order.warehouse_id,
                    "state": order.state,
                    "lines": [
                        {
                            "line_no": ln.line_no,
                            "product_id": ln.product_id,
                            "expected_qty": str(ln.expected_qty),
                            "received_qty": str(ln.received_qty),
                            "uom": ln.uom,
                            "state": ln.state,
                        }
                        for ln in order.lines
                    ],
                },
            }
        if payload.get("warehouse_id") is not None:
            data_scope.assert_warehouse(payload["warehouse_id"])
            return {
                "kind": "pending_putaway",
                "document": {
                    "demands": inbound_service.pending_putaway(
                    session,
                        warehouse_id=payload["warehouse_id"],
                        scope=data_scope,
                    ),
                },
            }
        # The contract declares no required fields, so "no identifier at all" used to
        # escape as a 500. It is a request error, not an internal one.
        from factoryflow.domain.errors import ValidationError

        raise ValidationError(
            "give a receipt_id, an inbound_order_id or a warehouse_id"
        )


    def create_inbound_order(payload: dict) -> dict:
        from factoryflow.services import inbound_service
        from factoryflow.services.inbound_service import InboundLineInput

        _require_scope().assert_warehouse(payload["warehouse_id"])
        _require_scope().assert_owner(payload["owner_id"])
        from factoryflow.domain.models import Product
        from factoryflow.security import ScopeViolation

        ids = {line["product_id"] for line in payload["lines"]}
        products = session.scalars(select(Product).where(Product.id.in_(ids))).all()
        if len(products) != len(ids) or any(p.owner_id not in (None, payload["owner_id"]) for p in products):
            raise ScopeViolation("有物料不属于该入库单货主，请核实全部明细。")
        if any(not p.active for p in products):
            raise ValidationError("不能为已停用物料建立入库需求。")
        order = inbound_service.create_inbound_order(
            session, actor=_actor(), responsible=getattr(getattr(context, "delegation", None),
                                                         "delegator_id", None) or _actor(),
            order_no=payload["order_no"],
            owner_id=payload["owner_id"],
            warehouse_id=payload["warehouse_id"],
            kind=payload.get("kind", "supplier"),
            supplier_ref=payload.get("supplier_ref"),
            note=payload.get("note"),
            lines=[
                InboundLineInput(
                    product_id=line["product_id"],
                    expected_qty=Decimal(line["expected_qty"]),
                    uom=line.get("uom"),
                    lot_code=line.get("lot_code"),
                    min_remaining_days=line.get("min_remaining_days", 0),
                    line_no=line.get("line_no"),
                )
                for line in payload["lines"]
            ],
        )
        if payload.get("dispatch"):
            inbound_service.dispatch_inbound_order(session, order.id, actor=_actor(), scope=_require_scope())
        session.flush()
        return {
            "inbound_order_id": order.id,
            "order_no": order.order_no,
            "state": order.state,
            "lines": len(order.lines),
        }

    def register_arrival(payload: dict) -> dict:
        from factoryflow.services import inbound_service

        from factoryflow.domain.inbound import InboundOrder
        from factoryflow.domain.models import Location

        order = session.get(InboundOrder, payload["inbound_order_id"])
        if order is None:
            from factoryflow.security import ScopeViolation

            raise ScopeViolation("inbound order is not available")
        _authorize(order)
        dock = session.get(Location, payload["dock_location_id"])
        if dock is None:
            from factoryflow.security import ScopeViolation

            raise ScopeViolation("dock location is not available")
        _authorize(dock)
        receipt = inbound_service.create_receipt(
            session, actor=_actor(),
            receipt_no=payload["receipt_no"],
            inbound_order_id=payload["inbound_order_id"],
            dock_location_id=payload["dock_location_id"],
            supplier_ref=payload.get("supplier_ref"),
            note=payload.get("note"),
        )
        inbound_service.register_arrival(session, receipt.id, actor=_actor())
        session.flush()
        return {
            "receipt_id": receipt.id,
            "receipt_no": receipt.receipt_no,
            "state": receipt.state,
            "lines": len(receipt.lines),
        }

    def confirm_receipt_line(payload: dict) -> dict:
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.domain.inbound import ReceiptLine
        from factoryflow.services import inbound_service
        from factoryflow.services.inbound_service import HuAllocationInput
        from factoryflow.security import ScopeViolation

        from sqlalchemy import select as _select

        if payload.get("receipt_line_id") is not None:
            line = session.get(ReceiptLine, payload["receipt_line_id"])
        else:
            line = session.execute(
                _select(ReceiptLine).where(
                    ReceiptLine.receipt_id == payload["receipt_id"],
                    ReceiptLine.line_no == payload["line_no"],
                )
            ).scalar_one_or_none()
        if line is None:
            raise ScopeViolation("receipt line is not available")
        _authorize(line)
        for item in payload.get("hu_allocations") or []:
            if item.get("hu_id") is None:
                continue
            hu = session.get(HandlingUnit, int(item["hu_id"]))
            if hu is None:
                raise ScopeViolation("handling unit is not available")
            _authorize(hu)

        allocations = [
            HuAllocationInput(
                hu_id=item.get("hu_id"),
                qty=Decimal(item["qty"]),
                lot_code=item.get("lot_code"),
                quality_status=item.get("quality_status"),
            )
            for item in payload.get("hu_allocations") or []
        ]
        result = inbound_service.confirm_receipt_line(
            session, actor=_actor(), data_scope=_require_scope(),
            receipt_id=payload["receipt_id"],
            line_no=payload["line_no"],
            qty=Decimal(payload["qty"]),
            command_ref=payload["command_ref"],
            hu_allocations=allocations or None,
            lot_code=payload.get("lot_code"),
            # No default here: omitting quality lets the master-data inspection policy
            # decide, so a receipt cannot slip into sellable stock by omission.
            quality_status=payload.get("quality_status"),
            # One scanned serial per piece; the posting core enforces one live piece each.
            serials=payload.get("serials"),
            note=payload.get("note"),
        )
        session.flush()
        return result.as_dict()

    def query_variances(payload: dict) -> dict:
        """Variances scoped through their receipt in SQL (RP-01 W4-1A)."""
        from factoryflow.domain.inbound import Receipt
        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        if payload.get("receipt_id") is not None:
            receipt = session.get(Receipt, payload["receipt_id"])
            if receipt is None or not _in_scope(data_scope, receipt.warehouse_id, receipt.owner_id):
                raise ScopeViolation("receipt is not available")
        return {
            "variances": inbound_service.open_variances(
                session, receipt_id=payload.get("receipt_id"), scope=data_scope
            )
        }


    def decide_variance(payload: dict) -> dict:
        """Decide a receipt variance after proving its real ownership (RP-01 W4-2A).

        The variance is resolved from the database: ReceiptVariance → Receipt →
        InboundOrder, and the variance must belong to that receipt and line. The
        caller's claims are never trusted for ownership.
        """
        from factoryflow.domain.inbound import InboundOrder, Receipt, ReceiptLine, ReceiptVariance
        from factoryflow.services import inbound_service
        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        variance = session.get(ReceiptVariance, payload["variance_id"])
        if variance is None:
            raise ScopeViolation("variance is not available")
        receipt = session.get(Receipt, variance.receipt_id)
        if receipt is None:
            raise ScopeViolation("variance is not available")
        # The variance must actually belong to its receipt and that receipt's line.
        if variance.receipt_line_id is not None:
            receipt_line = session.get(ReceiptLine, variance.receipt_line_id)
            if receipt_line is None or receipt_line.receipt_id != receipt.id:
                raise ScopeViolation("variance is inconsistent with its receipt")
        order = session.get(InboundOrder, receipt.inbound_order_id)
        if order is None:
            raise ScopeViolation("variance is not available")
        if not _in_scope(data_scope, order.warehouse_id, order.owner_id):
            raise ScopeViolation("variance is not available")
        if receipt.warehouse_id != order.warehouse_id or receipt.owner_id != order.owner_id:
            raise ScopeViolation("variance is inconsistent with its order")

        variance = inbound_service.adjudicate_variance(
            session,
            payload["variance_id"],
            accept=False, actor=_actor(), data_scope=_require_scope(),
            grant=None,
            reason_code=payload.get("reason_code"),
            note=payload.get("note"),
        )
        session.flush()
        return {
            "variance_id": variance.id,
            "kind": variance.kind,
            "qty": str(variance.qty),
            "state": variance.state,
        }

    def accept_over_receipt(payload: dict) -> dict:
        from factoryflow.services import inbound_service

        grant = payload.get("_approval_grant")
        variance = inbound_service.adjudicate_variance(
            session,
            payload["variance_id"],
            accept=True, actor=_actor(),
            data_scope=_require_scope(),
            # The verified grant object, injected by CapabilityClient. A payload
            # string is never accepted as proof of authority.
            grant=grant,
            reason_code=payload.get("reason"),
            note=payload.get("note"),
        )
        session.flush()
        return {
            "variance_id": variance.id,
            "kind": variance.kind,
            "qty": str(variance.qty),
            "state": variance.state,
            "approval_grant_id": variance.approval_grant_id or "",
        }


    def create_putaway_task(payload: dict) -> dict:
        from factoryflow.services import task_service

        from factoryflow.security.authorization import authorize_putaway_demands

        authorize_putaway_demands(
            session,
            _require_scope(),
            warehouse_id=payload["warehouse_id"],
            demand_ids=payload.get("demand_ids"),
        )
        tasks = task_service.create_putaway_tasks(
            session,
            actor=_actor(),
            warehouse_id=payload["warehouse_id"],
            demand_ids=payload.get("demand_ids"),
            # The service re-authorises the actual candidate set under its lock, so the
            # authorised set and the claimed set cannot diverge (W4-2B.4).
            scope=_require_scope(),
        )
        session.flush()
        return {
            "tasks": [
                {
                    "task_id": task.id,
                    "task_no": task.task_no,
                    "state": task.state,
                    "lines": len(task.lines),
                }
                for task in tasks
            ]
        }

    def assign_task(payload: dict) -> dict:
        """Assign after authorising the whole task (RP-01 W4-2B)."""
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.services import task_service
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)
        from factoryflow.services.task_roster import validate
        validate(session, _require_scope(), task, context, payload, takeover=False)
        task = task_service.assign_task(
            session,
            actor=_actor(),
            scope=_require_scope(),
            task_id=payload["task_id"],
            assignee=payload["assignee"],
            device=payload.get("device"),
        )
        session.flush()
        return {
            "task_id": task.id,
            "state": task.state,
            "assignee": task.assigned_to or "",
        }

    def confirm_task_line(payload: dict) -> dict:
        """Confirm a line after authorising the task **and** the named target (W4-2B)."""
        from factoryflow.domain.models import Location
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.services import task_service
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)

        to_location_id = payload.get("to_location_id")
        if to_location_id is not None:
            target = session.get(Location, to_location_id)
            if target is None:
                raise ScopeViolation("target location is not available")
            # The new target must be inside the caller's warehouses *and* inside the
            # task's own warehouse: a confirmation cannot redirect stock elsewhere.
            if not _in_scope_warehouse(_require_scope(), target.warehouse_id):
                raise ScopeViolation("target location is outside the authorised scope")
            if task.kind != "transfer" and target.warehouse_id != task.warehouse_id:
                raise ScopeViolation("target location is not in the task's warehouse")

        if task.kind == "transfer":
            # A transfer confirmation is an *arrival*: it must be measured against the
            # in-transit protection, so it goes through the transfer service rather than
            # the generic line confirm.
            from factoryflow.services import transfer_service

            _movement_lock(task, "task.execute")
            selected = next((line for line in task.lines if line.line_no == payload["line_no"]), None)
            if to_location_id is not None and (not selected or to_location_id != (
                    selected.actual_to_location_id or selected.suggested_location_id)):
                raise ScopeViolation("实际到货库位与原调拨不符。")
            result = transfer_service.confirm_transfer_line(
                session, task_id=task.id, line_no=payload["line_no"], actor=_actor(),
                qty=payload.get("qty"),
                evidence=[(item.get("kind", "manual"), str(item.get("value", "")))
                          for item in payload.get("evidence") or []])
            session.flush()
            return result
        result = task_service.confirm_task_line(
            session,
            actor=_actor(),
            scope=_require_scope(),
            task_id=payload["task_id"],
            line_no=payload["line_no"],
            to_location_id=payload.get("to_location_id"),
            qty=payload.get("qty"),
            device=payload.get("device"),
            note=payload.get("note"),
            evidence=[
                (item["kind"], item["value"])
                for item in payload.get("evidence") or []
            ],
        )
        session.flush()
        return result

    def post_putaway_task(payload: dict) -> dict:
        from factoryflow.domain.models import Location
        from factoryflow.domain.task import TaskLine, WarehouseTask
        from factoryflow.services import task_service
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        # Every line's owner, source, determined target and HU is checked (W3-F03).
        _authorize_task(task)
        if task.kind != "putaway":
            raise task_service.TaskStateError("只能过账上架任务，拣货、调拨等任务请从原业务办理。")
        result = task_service.post_task(
            session,
            actor=_actor(),
            scope=_require_scope(),
            task_id=payload["task_id"],
            command_ref=payload.get("command_ref"),
        )
        session.flush()
        return result

    def cancel_task(payload: dict) -> dict:
        """Cancel after authorising the task and the demands it would release (W4-2B)."""
        from factoryflow.domain.inbound import PutawayDemand
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.services import task_service
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        # Authorisation is never skipped, including for an already cancelled task.
        _authorize_task(task)
        if task.kind == "transfer":
            # A dispatched cross-warehouse movement must return its stock; the generic
            # task cancel would release the protection and leave the goods in the bucket.
            from factoryflow.services import transfer_service as _transfer

            _movement_lock(task, "task.write")
            cancelled = _transfer.cancel_transfer_task(
                session, payload["task_id"], reason=payload["reason"], actor=_actor())
            session.flush()
            return {"task_id": cancelled.id, "state": cancelled.state,
                    "cancelled_from_state": cancelled.cancelled_from_state}
        if task.state == "cancelled":
            # Idempotent repeat: the service returns the existing cancellation. Its
            # historical demand may have been re-claimed by a newer task, which
            # nothing is going to release here, so the claim check below would only
            # be a false blocker (W4-2B.3 F01.3).
            task = task_service.cancel_task(
                session,
                actor=_actor(),
                scope=_require_scope(),
                task_id=payload["task_id"],
                reason=payload["reason"],
                release_demand=payload.get("release_demand", True),
            )
            session.flush()
            return {
                "task_id": task.id,
                "state": task.state,
                "cancelled_from_state": task.cancelled_from_state,
            }

        if payload.get("release_demand", True):
            # Cancelling may hand a demand back to the pool: it must be *this* task's
            # demand for *this* line, never another task's claim.
            for line in task.lines:
                if line.putaway_demand_id is None:
                    continue
                demand = session.get(PutawayDemand, line.putaway_demand_id)
                if demand is None:
                    raise ScopeViolation("task line demand does not exist")
                if demand.identity_id != line.identity_id:
                    raise ScopeViolation("task line demand belongs to other stock")
                if demand.warehouse_id != task.warehouse_id:
                    raise ScopeViolation("task line demand belongs to another warehouse")
                # The claim must currently be *this* task's: same warehouse, owner and
                # identity is not proof, because another live task may hold the claim
                # while this line keeps a stale reference (W4-2B.1).
                claimants = [
                    task_id
                    for task_id in task_service.demand_claiming_tasks(session, demand.id)
                    if task_id != task.id
                ]
                if claimants:
                    raise ScopeViolation(
                        "task line demand is currently claimed by another task"
                    )

        task = task_service.cancel_task(
            session,
            actor=_actor(),
            scope=_require_scope(),
            task_id=payload["task_id"],
            reason=payload["reason"],
            release_demand=payload.get("release_demand", True),
        )
        session.flush()
        return {
            "task_id": task.id,
            "state": task.state,
            "cancelled_from_state": task.cancelled_from_state,
        }

    def query_tasks(payload: dict) -> dict:
        """Task reads: whole-task authorisation or SQL-scoped listing (W4-1A)."""
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.security import ScopeViolation

        data_scope = _require_scope()
        if payload.get("task_id") is not None:
            task = session.get(WarehouseTask, payload["task_id"])
            if task is None:
                raise ScopeViolation("task is not available")
            # authorize_task raises ScopeViolation when any line/owner is out of scope,
            # which also makes a mixed-owner task invisible to a partial principal.
            _authorize_task(task, reading=True)
            return {"kind": "task", "document": task_service.task_view(session, payload["task_id"])}
        if payload.get("warehouse_id") is not None:
            data_scope.assert_warehouse(payload["warehouse_id"])
            return {
                "kind": "list",
                "tasks": task_service.open_tasks(
                    session, warehouse_id=payload["warehouse_id"], scope=data_scope
                ),
            }
        raise ValueError("give a task_id or a warehouse_id")


    def create_transfer_task(payload: dict) -> dict:
        from factoryflow.domain.transfer import TransferOrder
        from factoryflow.services import transfer_service
        from factoryflow.security import ScopeViolation

        from factoryflow.security.authorization import authorize_transfer_order

        order = session.get(TransferOrder, payload["order_id"])
        if order is None:
            raise ScopeViolation("transfer order is not available")
        authorize_transfer_order(session, _require_scope(), order)
        task = transfer_service.create_transfer_task(
            session, order_id=payload["order_id"], task_no=payload.get("task_no")
        )
        session.flush()
        return {
            "task_id": task.id,
            "task_no": task.task_no,
            "state": task.state,
            "lines": len(task.lines),
        }

    def start_movement(payload: dict) -> dict:
        """Start a movement only after whole-task authorisation (RP-01 W4-3).

        Starting creates TaskTransit rows that lock stock in place, so the task, its
        lines, HUs, identities and both locations are authorised first.
        """
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.security import ScopeViolation
        from factoryflow.services import transfer_service

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)
        _movement_lock(task, "task.execute")
        result = transfer_service.start_transfer_task(
            session, payload["task_id"], device=payload.get("device"), actor=_actor()
        )
        session.flush()
        return result

    def post_transfer(payload: dict) -> dict:
        from factoryflow.domain.models import Location
        from factoryflow.domain.task import TaskLine, WarehouseTask
        from factoryflow.services import transfer_service
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)
        _movement_lock(task, "task.post")
        result = transfer_service.post_transfer_task(session, payload["task_id"], actor=_actor())
        session.flush()
        return result

    def compensate_movement(payload: dict) -> dict:
        from factoryflow.services import transfer_service

        result = transfer_service.compensate_transfer_task(
            session, payload["task_id"], reason=payload["reason"],
            data_scope=_require_scope(),
            # The verified grant object (never a payload string). The service requires
            # it to cover the compensation facts it re-reads under the lock (W4-5 §4).
            grant=payload.get("_approval_grant"),
        )
        session.flush()
        return result

    def recover_task(payload: dict) -> dict:
        """Recovery actions authorise the task before any state change (W4-2B).

        The service mutates the task, its in-transit rows and execution records for
        every action, so the same whole-task authorisation applies here - a state
        transition never bypasses object authorisation.
        """
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.services import transfer_service
        from factoryflow.security import ScopeViolation

        task_id = payload["task_id"]
        task = session.get(WarehouseTask, task_id)
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)

        action = payload["action"]
        if action == "takeover":
            from factoryflow.services.task_roster import validate
            validate(session, _require_scope(), task, context, payload, takeover=True)
        elif "account_id" in payload or "expected_assignee" in payload:
            raise ValidationError("只有接管时可以指定接班人。")
        elif task.kind == "transfer":
            _movement_lock(task, "task.execute")
        if task.kind == "putaway":
            from factoryflow.services import task_service

            task = task_service.lock_putaway_task(session, task_id, _require_scope())
            if action == "takeover":
                if not (payload.get("to_actor") or "").strip() or not (payload.get("reason") or "").strip():
                    raise ValidationError("接管上架任务需要新的执行人和交接原因。")
                if payload.get("from_actor") and task.assigned_to != payload["from_actor"]:
                    raise task_service.TaskStateError("任务执行人已变化，请刷新并核对原执行人。")
            if action == "recover":
                raise task_service.TaskStateError("上架任务请通过恢复或人工接管处理。")
        if action == "recover":
            # Found again: the protection is released and the movement continues. No stock
            # changes here, so this is a recovery decision, not a loss decision.
            result = transfer_service.recover_lost(
                session, task_id, reason=payload.get("reason") or "recovered",
                actor=_actor())
            return {"task_id": task_id, "state": result["task_state"],
                    "assigned_to": task.assigned_to, "recovered": result["recovered"]}
        if action == "pause":
            task = transfer_service.pause_task(
                session, task_id, reason=payload.get("reason") or "paused", actor=_actor()
            )
        elif action == "resume":
            task = transfer_service.resume_task(
                session, task_id, reason=payload.get("reason"), actor=_actor()
            )
        elif action == "exception":
            task = transfer_service.mark_exception(
                session,
                task_id,
                actor=_actor(),
                reason_code=payload.get("reason_code") or "task_exception",
                note=payload.get("reason"),
            )
        elif action == "takeover":
            task = transfer_service.takeover_task(
                session,
                task_id,
                actor=_actor(),
                from_actor=payload.get("from_actor") or task.assigned_to or "unknown",
                to_actor=payload.get("to_actor") or "unassigned",
                reason=payload.get("reason") or "manual takeover",
            )
        else:  # pragma: no cover - schema restricts the enum
            raise ValueError(f"unknown recovery action {action!r}")
        session.flush()
        return {
            "task_id": task.id,
            "state": task.state,
            "assigned_to": task.assigned_to,
        }

    def diagnose_movement(payload: dict) -> dict:
        """Stall diagnosis after full task authorisation (RP-01 W4-1A)."""
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.security import ScopeViolation

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task, reading=True)
        return transfer_service.diagnose_stalled(session, payload["task_id"])


    def create_outbound_order(payload: dict) -> dict:
        _require_scope().assert_warehouse(payload["warehouse_id"])
        _require_scope().assert_owner(payload["owner_id"])
        from factoryflow.services import outbound_service

        from factoryflow.domain.models import Location, Product
        from factoryflow.security import ScopeViolation

        if payload.get("staging_location_id"):
            location = session.get(Location, payload["staging_location_id"])
            if not location or location.warehouse_id != payload["warehouse_id"]:
                raise ScopeViolation("暂存位不在当前仓库。")
        for line in payload["lines"]:
            product = session.get(Product, line["product_id"])
            if not product or product.owner_id not in (None, payload["owner_id"]):
                raise ScopeViolation("物料不在当前货主范围。")
            if not product.active or (line.get("uom") and line["uom"] != product.uom):
                raise ValidationError("请选择有效物料并使用其基本单位。")
        order = outbound_service.create_outbound_order(
            session, actor=_actor(), responsible=getattr(getattr(context, "delegation", None),
                                                         "delegator_id", None) or _actor(),
            order_no=payload["order_no"],
            warehouse_id=payload["warehouse_id"],
            owner_id=payload["owner_id"],
            customer_ref=payload.get("customer_ref"),
            staging_location_id=payload.get("staging_location_id"),
            promised_at=_parse_moment(payload.get("promised_at")),
            priority=payload.get("priority", "normal"),
            dispatch_mode=payload.get("dispatch_mode", "direct"),
            note=payload.get("note"),
            lines=[
                {
                    "product_id": item["product_id"],
                    "qty": Decimal(item["qty"]),
                    "uom": item.get("uom"),
                    "min_remaining_days": item.get("min_remaining_days", 0),
                    "lot_code": item.get("lot_code"),
                }
                for item in payload["lines"]
            ],
        )
        session.flush()
        return {
            "order_id": order.id,
            "order_no": order.order_no,
            "state": order.state,
            "lines": len(order.lines),
        }

    def allocate_outbound(payload: dict) -> dict:
        from factoryflow.domain.outbound import OutboundOrder
        from factoryflow.services import outbound_service
        from factoryflow.security import ScopeViolation

        order = session.get(OutboundOrder, payload["order_id"])
        if order is None:
            raise ScopeViolation("outbound order is not available")
        _authorize(order)
        result = outbound_service.allocate_order(
            session, actor=_actor(), scope=_require_scope(),
            order_id=payload["order_id"],
            command_ref=payload["command_ref"],
            lines=payload.get("lines"),
            serial_pins=[(item["line_no"], item["serial_no"])
                         for item in payload.get("serial_pins") or []],
        )
        session.flush()
        return result

    def reserve_outbound(payload: dict) -> dict:
        """Reserve after authorising the order and every resource it pins (W4-3.1)."""
        from factoryflow.security.authorization import authorize_outbound_resources
        from factoryflow.services import outbound_service

        result = outbound_service.reserve_order(
            session, order_id=payload["order_id"], command_ref=payload["command_ref"],
            # The service re-reads and authorises under its own lock (W4-3.2).
            scope=_require_scope(),
        )
        session.flush()
        return result

    def pick_outbound(payload: dict) -> dict:
        """Pick after whole-task **and** outbound-resource authorisation (W4-3.1 F02).

        The task, its lines, and the order → line → allocation → reservation chain the
        lines actually operate on are all verified before any confirmation, reservation
        change or posting.
        """
        from factoryflow.domain.task import WarehouseTask
        from factoryflow.security import ScopeViolation
        from factoryflow.security.authorization import authorize_task_outbound_resources
        from factoryflow.services import outbound_service

        task = session.get(WarehouseTask, payload["task_id"])
        if task is None:
            raise ScopeViolation("task is not available")
        _authorize_task(task)

        actor_type = "user" if context and context.principal.principal_type.value == "user" else "service"
        if payload.get("line_no") is None and set(payload) != {"task_id"}:
            raise ValidationError("请指定拣货行再提交确认信息。")
        if payload.get("line_no") is not None:
            result = outbound_service.confirm_pick_line(
                session, actor=_actor(), actor_type=actor_type, short_reason=payload.get("short_reason"),
                task_id=payload["task_id"],
                line_no=payload["line_no"],
                qty=payload.get("qty"),
                note=payload.get("note"),
                evidence=[
                    (item["kind"], item["value"])
                    for item in payload.get("evidence") or []
                ],
                scope=_require_scope(),
            )
        else:
            result = outbound_service.post_pick_task(
                session, payload["task_id"], actor=_actor(), actor_type=actor_type, scope=_require_scope()
            )
        session.flush()
        return result

    def ship_outbound(payload: dict) -> dict:
        from factoryflow.domain.outbound import Shipment, OutboundOrder
        from factoryflow.services import outbound_service
        from factoryflow.security import ScopeViolation

        shipment = session.get(Shipment, payload["shipment_id"])
        if shipment is None:
            raise ScopeViolation("shipment is not available")
        order = session.get(OutboundOrder, shipment.outbound_order_id)
        if order is None:
            raise ScopeViolation("outbound order is not available")
        _authorize(order)
        actor_type = "user" if context and context.principal.principal_type.value == "user" else "service"
        if order.dispatch_mode == "checked" and actor_type == "user":
            from factoryflow.services.locks import acquire_admin_lock
            from factoryflow.services.document_review_service import _author

            acquire_admin_lock(session)
            outbound_service._lock_order(session, order, _require_scope())
            _author(session, _actor(), "outbound.ship", order.warehouse_id, order.owner_id)
            if shipment.outbound_order_id != order.id:
                raise ScopeViolation("发运单归属发生变化。")
        if payload.get("action") == "cancel_draft":
            return outbound_service.cancel_shipment_draft(
                session, shipment.id, reason=payload["reason"], actor=_actor(), scope=_require_scope(),
                actor_type=actor_type, check_revision=payload.get("check_revision"))
        result = outbound_service.ship(
            session, payload["shipment_id"], actor=_actor(), scope=_require_scope(),
            actor_type=actor_type, check_revision=payload.get("check_revision"))
        session.flush()
        return result

    def cancel_outbound(payload: dict) -> dict:
        """Cancel after authorising every resource it would release (W4-3.1 F01).

        Both release paths are covered by the shared check: staged bindings that will be
        posted back, and unpicked allocations whose claims will be released.
        """
        from factoryflow.services import outbound_service

        result = outbound_service.cancel_outbound_order(
            session, payload["order_id"], reason=payload["reason"],
            scope=_require_scope(), actor=_actor(),
        )
        session.flush()
        return result

    def query_outbound(payload: dict) -> dict:
        """Outbound order view: authorised order, consistent related records (W4-1A)."""
        from factoryflow.domain.outbound import (
            OutboundAllocation,
            OutboundLine,
            OutboundOrder,
            StagingBinding,
        )
        from factoryflow.domain.models import InventoryIdentity
        from factoryflow.security import ScopeViolation
        from factoryflow.security.authorization import assert_related_owner

        order = session.get(OutboundOrder, payload["order_id"])
        if order is None or not _in_scope(_require_scope(), order.warehouse_id, order.owner_id):
            raise ScopeViolation("outbound order is not available")
        _authorize(order)
        identity_ids = list(
            session.execute(
                select(OutboundAllocation.identity_id).join(
                    OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id
                ).where(OutboundLine.order_id == order.id)
            ).scalars()
        ) + list(
            session.execute(
                select(StagingBinding.identity_id).join(
                    OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id
                ).where(OutboundLine.order_id == order.id)
            ).scalars()
        )
        # A composite view is not trimmed: any foreign related stock refuses it all.
        assert_related_owner(session, _require_scope(), identity_ids, expected_owner=order.owner_id)
        return {"order": outbound_service.order_view(session, payload["order_id"])}


    def _authorize_plan(plan_id) -> None:
        from factoryflow.security.authorization import authorize_count_plan

        authorize_count_plan(session, _require_scope(), plan_id)

    def _authorize_return(order_id) -> None:
        from factoryflow.security.authorization import authorize_return_resources

        authorize_return_resources(session, _require_scope(), order_id=order_id)

    def open_count_plan(payload: dict) -> dict:
        from factoryflow.services import count_service

        locations = payload.get("locations")
        plan = count_service.create_count_plan(
            session,
            plan_no=payload["plan_no"],
            warehouse_id=payload["warehouse_id"],
            locations=[int(x) for x in locations] if locations is not None else None,
            method=payload.get("method"),
            zone_id=payload.get("zone_id"),
            product_id=payload.get("product_id"),
            scope_kind=payload.get("scope_kind"),
            policy=payload.get("policy", "full"),
            sample_size=payload.get("sample_size"),
            review_threshold=Decimal(payload.get("review_threshold") or "0"),
            note=payload.get("note"),
            actor=_actor(),
            # Whole-range authorisation happens inside the service's lock, before the
            # plan, its scopes and the stock holds exist (RP-01 W4-4).
            scope=_require_scope(),
        )
        session.flush()
        items = len(plan.items) if plan.items is not None else 0
        if not items:
            from sqlalchemy import func as _func, select as _select
            from factoryflow.domain.counting import CountItem as _Item

            items = int(session.scalar(_select(_func.count()).select_from(_Item).where(
                _Item.plan_id == plan.id)) or 0)
        return {
            "plan_id": plan.id,
            "plan_no": plan.plan_no,
            "state": plan.state,
            "scopes": len(plan.scopes),
            "scope_kind": plan.scope_kind,
            "policy": plan.policy,
            "items": items,
        }

    def record_count_result(payload: dict) -> dict:
        from factoryflow.services import count_service

        data_scope = _require_scope()

        # The operator is the verified principal, never a name sent in the payload.
        result = count_service.record_count(
            session,
            plan_id=payload["plan_id"],
            location_id=payload["location_id"],
            identity_id=payload.get("identity_id"),
            counted_qty=Decimal(payload["counted_qty"]),
            command_ref=payload["command_ref"],
            uom=payload.get("uom"),
            counted_by=_actor(),
            evidence_ref=payload.get("evidence_ref"),
            recount=bool(payload.get("recount")),
            # The service re-reads and authorises under its own lock (W4-4.1).
            data_scope=data_scope,
        )
        session.flush()
        # Blind response: the counter learns what they recorded, never the book figure
        # or the difference (those live in CAP-CNT-008 / CAP-CNT-013 for reviewers).
        return {
            "result_id": result.id,
            "counted_qty": str(result.counted_qty),
            "uom": result.uom,
            "round": result.round,
            "state": result.state,
        }

    def review_count_variance(payload: dict) -> dict:
        from factoryflow.services import count_service

        data_scope = _require_scope()

        variance = count_service.review_variance(
            session,
            payload["variance_id"],
            # The reviewer is the authenticated principal, never a payload name.
            reviewed_by=_actor(),
            data_scope=data_scope,
            reason_code=payload.get("reason_code"),
            evidence_ref=payload.get("evidence_ref"),
            accept=payload.get("accept", True),
        )
        session.flush()
        return {
            "variance_id": variance.id,
            "state": variance.state,
            "delta": str(variance.delta),
        }

    def approve_count_adjustment(payload: dict) -> dict:
        from factoryflow.services import count_service

        data_scope = _require_scope()

        adjustment = count_service.approve_adjustment(
            session,
            payload["variance_id"],
            # The verified grant object; a payload string is never authority.
            grant=payload.get("_approval_grant"),
            command_ref=payload["command_ref"],
            reason=payload.get("reason"),
            data_scope=data_scope,
        )
        session.flush()
        return {
            "adjustment_id": adjustment.id,
            "variance_id": adjustment.variance_id,
            "qty_delta": str(adjustment.qty_delta),
            "state": adjustment.state,
            "approval_grant_id": adjustment.approval_grant_id,
        }

    def post_count_adjustment(payload: dict) -> dict:
        from factoryflow.services import count_service

        result = count_service.post_adjustment(
            session, payload["adjustment_id"], scope=_require_scope()
        )
        session.flush()
        return result

    def close_count_plan(payload: dict) -> dict:
        from factoryflow.services import count_service

        if payload.get("close", True):
            result = count_service.close_plan(
                session, payload["plan_id"], scope=_require_scope()
            )
        else:
            result = count_service.cancel_plan(
                session, payload["plan_id"], reason=payload.get("reason") or "cancelled",
                scope=_require_scope(),
            )
        session.flush()
        return result

    def query_count_plan(payload: dict) -> dict:
        from factoryflow.services import count_service

        _authorize_plan(payload["plan_id"])
        return {"plan": count_service.plan_view(session, payload["plan_id"])}

    def count_worklist(payload: dict) -> dict:
        from factoryflow.services import count_service

        if "finding_sku" in payload:
            return count_service.finding_identities(
                session, scope=_require_scope(), actor=_actor(), plan_id=payload.get("plan_id"),
                location_id=payload.get("location_id"), sku=payload["finding_sku"],
                offset=payload.get("finding_offset", 0))
        return count_service.count_worklist(
            session, plan_id=payload.get("plan_id"), scope=_require_scope(),
            location_id=payload.get("location_id"),
            only_pending=bool(payload.get("only_pending", False)), actor=_actor())

    def count_progress(payload: dict) -> dict:
        from factoryflow.services import count_service

        return count_service.count_progress(
            session, plan_id=payload["plan_id"], scope=_require_scope())

    def assign_count_task(payload: dict) -> dict:
        from factoryflow.services import count_service

        plan = count_service.assign_count_task(
            session, payload["plan_id"], assignee=payload["assignee"], actor=_actor(),
            scope=_require_scope())
        session.flush()
        return {"plan_id": plan.id, "assigned_to": plan.assigned_to or "",
                "assigned_by": plan.assigned_by, "state": plan.state}

    def claim_count_task(payload: dict) -> dict:
        from factoryflow.services import count_service

        plan = count_service.claim_count_task(
            session, payload["plan_id"], actor=_actor(), scope=_require_scope())
        session.flush()
        return {"plan_id": plan.id, "assigned_to": plan.assigned_to or "",
                "claimed_at": str(plan.claimed_at) if plan.claimed_at else None,
                "state": plan.state}


    def _return_authority(permission, wh, owner):
        from factoryflow.services import document_review_service as review
        review._lock(session, wh)
        # StaticTokenVerifier has its own sealed grant, not an AppPrincipal role.
        # Never replace its authority with a database account of the same name.
        if (context and not context.delegation and context.principal.principal_type.value == "user"
                and context.principal.issuer != "static-token"):
            review._author(session, _actor(), permission, wh, owner)

    def create_return(payload: dict) -> dict:
        """Create a customer return, authorising every referenced object (W4-2A/A.1).

        Scope checks, the shipment → outbound order chain (including the shipment's own
        warehouse) and every line's stock identity, product and staging binding are
        completed here, before `create_return_order` creates any row.
        """
        from factoryflow.domain.models import InventoryIdentity
        from factoryflow.domain.outbound import (
            OutboundLine,
            OutboundOrder,
            Shipment,
            ShipmentLine,
            StagingBinding,
        )
        from factoryflow.security import ScopeViolation
        from factoryflow.services import return_service

        data_scope = _require_scope()
        if not _in_scope(data_scope, payload["warehouse_id"], payload["owner_id"]):
            raise ScopeViolation("warehouse or owner is outside the authorised scope")

        _return_authority("return.write", payload["warehouse_id"], payload["owner_id"])
        shipment = None
        origin = None
        if payload.get("shipment_id") is not None:
            shipment = session.get(Shipment, payload["shipment_id"])
            if shipment is None:
                raise ScopeViolation("shipment is not available")
            origin = session.get(OutboundOrder, shipment.outbound_order_id)
            if origin is None:
                raise ScopeViolation("shipment is not available")
            if not _in_scope(data_scope, origin.warehouse_id, origin.owner_id):
                raise ScopeViolation("shipment is not available")
            # R01: the shipment's own warehouse must agree with its order and the return.
            if shipment.warehouse_id != origin.warehouse_id:
                raise ScopeViolation("shipment disagrees with its outbound order warehouse")
            if shipment.warehouse_id != payload["warehouse_id"]:
                raise ScopeViolation("shipment belongs to another warehouse")
            if origin.owner_id != payload["owner_id"]:
                raise ScopeViolation("shipment belongs to another owner")

        for item in payload["lines"]:
            index = item.get("shipment_line_id")
            if index is None:
                continue
            if shipment is None or origin is None:
                raise ScopeViolation("a shipment line needs the return's shipment")
            shipment_line = session.get(ShipmentLine, index)
            if shipment_line is None or shipment_line.shipment_id != shipment.id:
                raise ScopeViolation("shipment line belongs to another shipment")

            # R02.2/R02.3: the shipped identity must exist and belong to the origin order.
            shipped_identity = session.get(InventoryIdentity, shipment_line.identity_id)
            if shipped_identity is None:
                raise ScopeViolation("shipment line has no resolvable inventory identity")
            if shipped_identity.owner_id != origin.owner_id:
                raise ScopeViolation("shipment line holds another owner's stock")
            # R02.4: the line's product must match the return line.
            if shipped_identity.product_id != item["product_id"]:
                raise ScopeViolation("shipment line does not match the return line")

            # R02.5/R02.6: the staging binding must belong to this order's line and
            # hold the same identity the shipment line names.
            binding = session.get(StagingBinding, shipment_line.binding_id)
            if binding is None:
                raise ScopeViolation("shipment line has no staging binding")
            out_line = session.get(OutboundLine, binding.outbound_line_id)
            if out_line is None or out_line.order_id != origin.id:
                raise ScopeViolation("shipment line's binding belongs to another order")
            if binding.identity_id != shipment_line.identity_id:
                raise ScopeViolation("shipment line disagrees with its staging binding")

        order = return_service.create_return_order(
            session,
            actor=_actor(),
            order_no=payload["order_no"],
            warehouse_id=payload["warehouse_id"],
            owner_id=payload["owner_id"],
            shipment_id=payload.get("shipment_id"),
            customer_ref=payload.get("customer_ref"),
            note=payload.get("note"),
            lines=[
                {
                    "product_id": item["product_id"],
                    "qty": Decimal(item["qty"]),
                    "uom": item.get("uom"),
                    "shipment_line_id": item.get("shipment_line_id"),
                }
                for item in payload["lines"]
            ],
        )
        session.flush()
        return {"return_order_id": order.id, "order_no": order.order_no, "state": order.state}

    def receive_return(payload: dict) -> dict:
        from factoryflow.services import return_service

        from factoryflow.security.authorization import authorize_return_resources
        origin = authorize_return_resources(session, _require_scope(), order_id=payload["return_order_id"])
        _return_authority("return.receive", origin.warehouse_id, origin.owner_id)
        result = return_service.receive_return(
            session,
            actor=_actor(), return_order_id=payload["return_order_id"],
            receipt_no=payload["receipt_no"],
            location_id=payload["location_id"],
            command_ref=payload.get("command_ref") or f"return:{payload['receipt_no']}",
            scope=_require_scope(),
            lot_code=payload.get("lot_code"),
            evidence_ref=payload.get("evidence_ref"),
            lines=[
                {"line_no": item["line_no"], "qty": Decimal(item["qty"]),
                 "lot_code": item.get("lot_code"),
                 "serial_no": item.get("serial_no")}
                for item in payload["lines"]
            ],
        )
        session.flush()
        return result

    def quality_decision(payload: dict) -> dict:
        from factoryflow.services import return_service

        if "inspection" in payload and "approve" not in payload:
            raise ValidationError("请明确选择本次检验的处置结论。")
        if "inspection" in payload and (not context or context.delegation
                                        or context.principal.principal_type.value != "user"):
            from factoryflow.security import PermissionDenied
            raise PermissionDenied("抽检结论须由检验人员本人登记。")
        result = return_service.release_quarantine(
            session, explicit_decision="approve" in payload,
            actor=_actor(),
            location_id=payload["location_id"],
            identity_id=payload["identity_id"],
            qty=Decimal(payload["qty"]),
            command_ref=payload["command_ref"],
            inspection=payload.get("inspection"),
            actor_type="user" if context and context.principal.principal_type.value == "user" else "service",
            approve=payload.get("approve", True),
            scope=_require_scope(),
            reason=payload.get("reason"),
        )
        session.flush()
        return result

    def _reverse_document(payload: dict, kind: str, capability: str) -> dict:
        from factoryflow.services import return_service

        data_scope = _require_scope()
        # Object authorisation happens inside the service, before anything is written:
        # a refused request leaves no document, no approval and no ledger row.
        from factoryflow.services import incident_service
        if kind == "supplier_return" and payload.get("staged"):
            from factoryflow.domain.inbound import Receipt
            from factoryflow.security import ScopeViolation
            receipt = session.get(Receipt, payload.get("receipt_id")) if payload.get("receipt_id") else None
            if not receipt or receipt.warehouse_id != payload["warehouse_id"]:
                raise ScopeViolation("退供原单不可用。")
            _return_authority("return.supplier", receipt.warehouse_id, receipt.owner_id)
        if kind == "scrap" and payload["doc_no"].startswith("RT-SCRAP-"):
            if not payload.get("post", True) or not context or context.delegation or (
                    context.principal.principal_type.value != "user"):
                raise ValidationError("退货报废须本人凭已批准交接内容现场执行。")
        case = incident_service.begin_scrap(session, data_scope, context, kind, payload)
        document = return_service.create_reverse_document(
            session, actor=_actor(),
            doc_no=payload["doc_no"],
            kind=kind,
            warehouse_id=payload["warehouse_id"],
            receipt_id=payload.get("receipt_id"),
            source_ref=payload.get("source_ref"),
            reason=payload.get("reason"),
            data_scope=data_scope,
            lines=[
                {
                    "identity_id": item["identity_id"],
                    "location_id": item["location_id"],
                    "qty": Decimal(item["qty"]),
                }
                for item in payload["lines"]
            ],
        )
        staged = kind == "supplier_return" and payload.get("staged", False)
        if staged and not payload.get("post", True):
            raise ValidationError("分步发运不能使用仅审批模式。")
        grant = payload.get("_approval_grant")
        return_service.approve_reverse_document(
            session, document.id, grant=grant, actor=_actor(), data_scope=data_scope,
            mode="dispatch" if staged else "post" if payload.get("post", True) else "approve",
        )
        result: dict = {"document_id": document.id, "state": "approved", "lines": []}
        if not staged and payload.get("post", True):
            result = return_service.post_reverse_document(
                session, document.id, actor=_actor(), data_scope=data_scope
            )
        if case is not None:
            incident_service.finish_scrap(session, case, document)
        session.flush()
        return result

    def supplier_return(payload: dict) -> dict:
        return _reverse_document(payload, "supplier_return", "CAP-RET-002")

    def scrap_stock(payload: dict) -> dict:
        return _reverse_document(payload, "scrap", "CAP-RET-004")

    def query_returns(payload: dict) -> dict:
        """Return / reverse-document reads (RP-01 W4-1A.1).

        A reverse document is authorised through **every** line: identity owner,
        location warehouse, HU consistency and, when present, the originating receipt.
        Nothing is trimmed and nothing is skipped when the receipt is absent.
        """
        from factoryflow.domain.returns import ReturnOrder, ReverseDocument, ReverseLine
        from factoryflow.security import ScopeViolation
        from factoryflow.security.authorization import authorize_hu, assert_related_owner

        data_scope = _require_scope()
        if payload.get("return_order_id") is not None:
            order = session.get(ReturnOrder, payload["return_order_id"])
            if order is None or not _in_scope(data_scope, order.warehouse_id, order.owner_id):
                raise ScopeViolation("return order is not available")
            return {
                "kind": "return",
                "document": return_service.return_view(session, payload["return_order_id"]),
            }

        document_id = payload.get("reverse_document_id")
        if document_id is None:
            raise ValueError("give a return_order_id or a reverse_document_id")
        document = session.get(ReverseDocument, document_id)
        if document is None:
            raise ScopeViolation("reverse document is not available")
        data_scope.assert_warehouse(document.warehouse_id)

        from factoryflow.domain.inbound import Receipt
        from factoryflow.domain.models import InventoryIdentity, Location

        lines = session.execute(
            select(ReverseLine).where(ReverseLine.document_id == document.id)
        ).scalars().all()
        # An empty document cannot prove ownership: fail closed.
        if not lines:
            raise ScopeViolation("reverse document has no lines: ownership unprovable")

        receipt = None
        if document.receipt_id is not None:
            receipt = session.get(Receipt, document.receipt_id)
            # A named-but-missing origin cannot be skipped: fail closed.
            if receipt is None:
                raise ScopeViolation("reverse document receipt is not available")
            if not _in_scope(data_scope, receipt.warehouse_id, receipt.owner_id):
                raise ScopeViolation("reverse document receipt is outside the scope")
            if receipt.warehouse_id != document.warehouse_id:
                raise ScopeViolation("reverse document disagrees with its receipt warehouse")

        line_owners: set[int] = set()
        for line in lines:
            identity = (
                session.get(InventoryIdentity, line.identity_id)
                if line.identity_id is not None
                else None
            )
            if identity is None:
                raise ScopeViolation("reverse line has no resolvable inventory identity")
            data_scope.assert_owner(identity.owner_id)
            line_owners.add(identity.owner_id)
            location = (
                session.get(Location, line.location_id)
                if line.location_id is not None
                else None
            )
            if location is None:
                raise ScopeViolation("reverse line location does not exist")
            data_scope.assert_warehouse(location.warehouse_id)
            if location.warehouse_id != document.warehouse_id:
                raise ScopeViolation("reverse line location is outside the document warehouse")
            authorize_hu(
                session,
                data_scope,
                hu_id=line.hu_id,
                expected_owner=identity.owner_id,
                expected_warehouse=document.warehouse_id,
            )
        # A reverse document belongs to exactly one owner. Being authorised for both
        # owners is not proof that a document mixing them is sound (W4-1A.2 R02).
        if len(line_owners) != 1:
            raise ScopeViolation("reverse document mixes owners: ownership unprovable")
        if receipt is not None:
            assert_related_owner(
                session, data_scope, [ln.identity_id for ln in lines],
                expected_owner=receipt.owner_id,
            )
            if line_owners != {receipt.owner_id}:
                raise ScopeViolation("reverse document owner disagrees with its receipt")

        return {
            "kind": "reverse",
            "document": {
                "id": document.id,
                "doc_no": document.doc_no,
                "kind": document.kind,
                "state": document.state,
                "warehouse_id": document.warehouse_id,
                "reason": document.reason,
                "lines": [
                    {
                        "line_no": ln.line_no,
                        "identity_id": ln.identity_id,
                        "location_id": ln.location_id,
                        "qty": str(ln.qty),
                        "uom": ln.uom,
                        "state": ln.state,
                    }
                    for ln in lines
                ],
            },
        }

    # The dispatch table is built once, then extended with the Designer surface below.
    handlers = {
        "CAP-MD-001": query_product_stock,
        "CAP-INV-014": query_available,
        "CAP-HU-007": query_hu_contents,
        "CAP-HU-008": hu_type_admin,
        "CAP-OUT-012": packing_unit_lifecycle,
        "CAP-IE-001": replenishment_admin,
        "CAP-IE-002": freeze_admin,
        "CAP-IE-003": quality_admin,
        "CAP-MD-006": serial_admin,
        "CAP-INV-001": trace_admin,
        "CAP-IE-005": transfer_arrival,
        "CAP-INV-008": reservation_follows_stock,
        "CAP-INV-011": in_transit,
        "CAP-TASK-002": task_lifecycle,
        "CAP-TASK-005": loss_admin,
        "CAP-RPT-001": operations_overview,
        "CAP-AUD-003": audit_history,
        "CAP-AUD-004": compensation_trace,
        "CAP-INV-012": mismatch_admin,
        "CAP-OUT-014": wave_admin,
        "CAP-RES-014": optimization_admin,
        "CAP-RES-012": space_admin,
        "CAP-ANA-001": abc_admin,
        "CAP-RES-013": slotting_admin,
        "CAP-RES-008": resource_admin,
        "CAP-RES-009": location_query,
        "CAP-RES-010": stack_admin,
        "CAP-RES-011": accessibility_admin,
        "CAP-MD-012": warehouse_structure_admin,
        "CAP-MD-013": product_admin,
        "CAP-MD-009": packaging_admin,
        "CAP-MD-010": uom_conversion_admin,
        "CAP-MD-011": lot_serial_admin,
        "CAP-HU-009": carrier_lifecycle,
        "CAP-MD-008": create_zone,
        "CAP-INV-015": rebuild_dry,
        "CAP-INV-016": rebuild_apply,
        "CAP-IN-005": query_inbound,
        "CAP-IN-006": create_inbound_order,
        "CAP-IN-007": register_arrival,
        "CAP-IN-008": confirm_receipt_line,
        "CAP-IN-009": query_variances,
        "CAP-IN-010": decide_variance,
        "CAP-IN-011": accept_over_receipt,
        "CAP-PA-004": create_putaway_task,
        "CAP-PA-005": post_putaway_task,
        "CAP-PA-006": query_tasks,
        "CAP-TASK-008": assign_task,
        "CAP-TASK-009": cancel_task,
        "CAP-TASK-010": confirm_task_line,
        "CAP-MV-001": post_transfer,
        "CAP-MV-002": compensate_movement,
        "CAP-MV-003": create_transfer_task,
        "CAP-TASK-004": recover_task,
        "CAP-TASK-012": diagnose_movement,
        "CAP-TASK-011": start_movement,
        "CAP-OUT-001": create_outbound_order,
        "CAP-OUT-002": allocate_outbound,
        "CAP-OUT-003": reserve_outbound,
        "CAP-OUT-004": pick_outbound,
        "CAP-OUT-005": ship_outbound,
        "CAP-OUT-008": cancel_outbound,
        "CAP-OUT-009": query_outbound,
        "CAP-CNT-001": open_count_plan,
        "CAP-CNT-002": record_count_result,
        "CAP-CNT-003": review_count_variance,
        "CAP-CNT-009": approve_count_adjustment,
        "CAP-CNT-010": post_count_adjustment,
        "CAP-CNT-011": close_count_plan,
        "CAP-RET-001": create_return,
        "CAP-RET-002": supplier_return,
        "CAP-RET-003": receive_return,
        "CAP-RET-004": scrap_stock,
        "CAP-RET-005": quality_decision,
        "CAP-RET-006": query_returns,
        "CAP-CNT-008": query_count_plan,
        "CAP-CNT-012": count_worklist,
        "CAP-CNT-013": count_progress,
        "CAP-CNT-014": assign_count_task,
        "CAP-CNT-015": claim_count_task,
    }
    # Warehouse Designer product surface (P0006.2): its own module, its own contracts, counted
    # separately from the 75 standard business capabilities.
    from factoryflow.capabilities.designer_handlers import build_handlers as _designer_handlers

    handlers.update(_designer_handlers(session, scope=scope, actor=_actor))
    # P0006.3 product query surfaces (read-only console reads, counted separately).
    from factoryflow.capabilities.product_handlers import build_handlers as _product_handlers

    handlers.update(_product_handlers(session, scope=scope, actor=_actor,
                                     permissions=permissions))
    # P0007 foundation configuration surface (definitions, master-data paging, partners,
    # templates, impact preview and import). Counted in its own denominator.
    from factoryflow.capabilities.config_handlers import build_handlers as _config_handlers

    handlers.update(_config_handlers(session, scope=scope, actor=_actor,
                                    permissions=permissions))
    from factoryflow.capabilities.document_review import handlers as review_handlers

    from factoryflow.capabilities.fulfilment import handlers as fulfilment_handlers

    handlers.update(review_handlers(session, scope, context))
    from factoryflow.capabilities.production import handlers as production_handlers
    handlers.update(production_handlers(session, scope, context))
    from factoryflow.capabilities.incidents import handlers as incident_handlers
    handlers.update(incident_handlers(session, scope, context))
    from factoryflow.capabilities.reverse import handlers as reverse_handlers
    handlers.update(reverse_handlers(session, scope, context))
    from factoryflow.capabilities import printing
    handlers.update(printing.handlers(session, context))
    from factoryflow.capabilities import alerts, integration, intelligence
    from factoryflow.capabilities import metrics
    handlers.update(metrics.handlers(session, scope, _actor))
    handlers.update(alerts.handlers(session, context))
    handlers.update(integration.handlers(session, context))
    handlers.update(intelligence.handlers(session, scope))
    from factoryflow.services import task_roster
    handlers["CAP-OPS-003"] = lambda data: task_roster.page(session, scope, context, data)
    from factoryflow.capabilities.protection import handlers as protection_handlers
    handlers.update(protection_handlers(session, scope, context))
    handlers.update(fulfilment_handlers(session, scope, context))
    from factoryflow.capabilities.disposition import handlers as disposition_handlers

    handlers.update(disposition_handlers(session, scope, context))
    from factoryflow.capabilities.dispatch import handlers as dispatch_handlers

    handlers.update(dispatch_handlers(session, scope, context))
    from factoryflow.capabilities.putback import handlers as putback_handlers

    handlers.update(putback_handlers(session, scope, context))
    from factoryflow.capabilities.receipt_close import handlers as close_handlers

    handlers.update(close_handlers(session, scope, context))
    from factoryflow.services import arrival_service

    handlers["CAP-IN-014"] = lambda body: arrival_service.apply(session, _require_scope(), _actor(), body)
    handlers["CAP-IN-015"] = lambda body: arrival_service.page(session, _require_scope(), body)
    return handlers
