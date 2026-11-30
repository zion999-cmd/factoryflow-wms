"""AI-Ready capability contracts (P0004.1 §六).

A capability contract is a machine-readable description of one callable WMS
business capability: inputs, outputs, preconditions, permissions, effects, risk
level, idempotency, completion semantics, error codes, audit events and the
help document that explains it.

Deliberately *not* implemented here (per §6.4): any LLM provider, RAG service,
MCP server, agent runtime or AI dialogue. The contract layer is plain data plus
deterministic validation, so a Copilot/Agent can be added later without a second
inventory code path.

Design notes:
  * schemas use JSON Schema (no bespoke type system);
  * `contract_version` is semver; breaking changes bump the major;
  * `side_effect_level` is the risk gate used by authorisation;
  * `completion_semantics` distinguishes "accepted" from "completed".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError as JsonSchemaError

#: `CAP-<DOMAIN>-<NNN>` — the same identifier space used by the coverage matrix.
CAPABILITY_ID = re.compile(r"^CAP-[A-Z]{2,5}-[0-9]{3}$")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class SideEffect(StrEnum):
    """Risk level of a capability, used for authorisation and AI gating."""

    READ = "read"            # no writes at all
    DRAFT = "draft"          # writes staging data, no stock effect
    WRITE = "write"          # writes business data, stock effect via posting
    HIGH_RISK = "high_risk"  # irreversible or bulk effect; needs approval


class Completion(StrEnum):
    """What "success" means. AI callers must not conflate these (§6.3)."""

    SYNC = "sync"                    # the response is the business result
    ACCEPTED = "accepted"            # a task was created; execution pending
    EVENTUAL = "eventual"            # completed later, confirmed by polling/event


@dataclass(frozen=True, slots=True)
class CapabilityContract:
    capability_id: str
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    preconditions: tuple[str, ...]
    permissions: tuple[str, ...]
    effects: tuple[str, ...]
    side_effect_level: SideEffect
    idempotency: str
    completion_semantics: Completion
    error_codes: tuple[str, ...]
    audit_events: tuple[str, ...]
    documentation_ref: str
    contract_version: str = "1.0.0"
    owner_scope: str = "standard"
    #: Fields an approval grant **must** bind for this capability to be callable.
    #: Empty for everything except HIGH_RISK capabilities: an approval that names
    #: no subject is not an approval of anything in particular.
    approval_scope_fields: tuple[str, ...] = ()
    #: Callable used by the deterministic test client. Not part of the wire format.
    handler: Callable[..., Any] | None = field(default=None, compare=False, repr=False)

    def to_manifest(self) -> dict[str, Any]:
        """Serialise for discovery. Never includes the handler."""
        return {
            "capability_id": self.capability_id,
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "preconditions": list(self.preconditions),
            "permissions": list(self.permissions),
            "effects": list(self.effects),
            "side_effect_level": str(self.side_effect_level),
            "idempotency": self.idempotency,
            "completion_semantics": str(self.completion_semantics),
            "error_codes": list(self.error_codes),
            "audit_events": list(self.audit_events),
            "documentation_ref": self.documentation_ref,
            "contract_version": self.contract_version,
            "owner_scope": self.owner_scope,
            "approval_scope_fields": list(self.approval_scope_fields),
        }


class ContractError(ValueError):
    """A contract is malformed or inconsistent with the implementation."""


class CapabilityRegistry:
    """In-memory registry with discovery, lookup and validation."""

    def __init__(self) -> None:
        self._items: dict[str, CapabilityContract] = {}

    def register(self, contract: CapabilityContract) -> CapabilityContract:
        self._validate(contract)
        if contract.capability_id in self._items:
            raise ContractError(f"duplicate capability_id {contract.capability_id}")
        self._items[contract.capability_id] = contract
        return contract

    def get(self, capability_id: str) -> CapabilityContract:
        try:
            return self._items[capability_id]
        except KeyError:
            raise ContractError(f"unknown capability {capability_id!r}") from None

    def all(self) -> list[CapabilityContract]:
        return sorted(self._items.values(), key=lambda c: c.capability_id)

    def manifest(self) -> list[dict[str, Any]]:
        return [c.to_manifest() for c in self.all()]

    def by_side_effect(self, level: SideEffect) -> list[CapabilityContract]:
        return [c for c in self.all() if c.side_effect_level == level]

    # -- validation -------------------------------------------------------
    def _validate(self, contract: CapabilityContract) -> None:
        if not CAPABILITY_ID.match(contract.capability_id):
            raise ContractError(
                f"capability_id {contract.capability_id!r} must match CAP-<DOMAIN>-<NNN>"
            )
        match = SEMVER.match(contract.contract_version)
        if not match:
            raise ContractError(
                f"contract_version {contract.contract_version!r} must be semver"
            )
        if not contract.name or not contract.description:
            raise ContractError(f"{contract.capability_id}: name and description required")
        for schema_name in ("input_schema", "output_schema"):
            schema = getattr(contract, schema_name)
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ContractError(
                    f"{contract.capability_id}: {schema_name} must be a JSON Schema object"
                )
        if not contract.permissions:
            raise ContractError(f"{contract.capability_id}: permissions required")
        if not contract.documentation_ref:
            raise ContractError(f"{contract.capability_id}: documentation_ref required")
        # Effects are namespaced: "read:stock" is an observation, "write:stock"
        # is a change. Only the latter carry the audit obligation.
        write_effects = [e for e in contract.effects if not e.startswith("read:")]
        if contract.side_effect_level == SideEffect.READ and write_effects:
            raise ContractError(
                f"{contract.capability_id}: READ capability declares write effects {write_effects}"
            )
        if any(e.startswith("write:stock") for e in write_effects) and not contract.audit_events:
            raise ContractError(
                f"{contract.capability_id}: stock write effect without audit event"
            )


# ------------------------------------------------------------------ helpers
def validate_input(contract: CapabilityContract, payload: dict[str, Any]) -> None:
    """Validate input with the mature `jsonschema` Draft 2020-12 validator.

    P0004.1.1 §四 requires reusing an established validator instead of
    maintaining a second rule interpreter.
    """
    _validate_against(contract.input_schema, payload, f"{contract.capability_id} input")


def validate_output(contract: CapabilityContract, result: dict[str, Any]) -> None:
    """Validate the handler result against the declared output schema."""
    _validate_against(contract.output_schema, result, f"{contract.capability_id} output")


def _validate_against(schema: dict[str, Any], payload: Any, label: str) -> None:
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:  # pragma: no cover - developer error
        raise ContractError(f"{label}: schema itself is invalid: {exc.message}") from exc
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "<root>"
        raise ContractError(f"{label}: {where}: {first.message}")


def authorise(contract: CapabilityContract, granted: set[str]) -> None:
    """Every declared permission must be held by the caller (§6.3)."""
    missing = set(contract.permissions) - granted
    if missing:
        raise ContractError(
            f"{contract.capability_id}: missing permissions {sorted(missing)}"
        )


def check_documentation(registry: CapabilityRegistry, docs_root: Path) -> list[str]:
    """Every contract must point at an existing help document (docs link)."""
    problems: list[str] = []
    for contract in registry.all():
        path = docs_root / contract.documentation_ref
        if not path.exists():
            problems.append(
                f"{contract.capability_id}: documentation_ref missing on disk: {contract.documentation_ref}"
            )
    return problems


def export_manifest(registry: CapabilityRegistry, path: Path) -> Path:
    path.write_text(
        json.dumps(registry.manifest(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return path
