"""Deterministic capability client — the acceptance test for §6.4 item 7.

It exercises the same path an AI Copilot or MCP server would use, but with a
fixed script instead of a model:

    discover → validate input → authorise → invoke → check output

No LLM, no network, no second inventory code path.
"""

from __future__ import annotations

from contextlib import contextmanager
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
)
from factoryflow.capabilities.contracts import build_registry, make_handlers


class CapabilityClient:
    """Invoke registered capabilities under explicit permissions."""

    def __init__(self, session: Session, *, granted: set[str], registry: CapabilityRegistry | None = None):
        self.session = session
        self.granted = set(granted)
        self.registry = registry or build_registry()
        self.handlers = make_handlers(session)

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
    def invoke(self, capability_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        contract = self.registry.get(capability_id)
        validate_input(contract, payload)
        authorise(contract, self.granted)

        handler = self.handlers.get(capability_id)
        if handler is None:
            raise ContractError(
                f"{capability_id}: contract declared but no implementation is wired"
            )

        result = handler(payload)
        # Every declared output key must be present: a contract that lies about
        # its shape is worse than no contract.
        for key in contract.output_schema.get("required", []):
            if key not in result:
                raise ContractError(
                    f"{capability_id}: implementation omitted declared output {key!r}"
                )
        return result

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
        """HIGH_RISK capabilities must be confirmed by a human principal."""
        contract: CapabilityContract = self.registry.get(capability_id)
        return contract.side_effect_level == SideEffect.HIGH_RISK

    def completion_of(self, capability_id: str) -> Completion:
        return self.registry.get(capability_id).completion_semantics


@contextmanager
def capability_client(session: Session, *, granted: set[str]) -> Iterator[CapabilityClient]:
    yield CapabilityClient(session, granted=granted)
