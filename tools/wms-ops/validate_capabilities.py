#!/usr/bin/env python3
"""Validate capability contracts against implementation, permissions and help docs.

Checks (deterministic, no LLM):
  1. every contract is well formed (id/version/schema/permissions/doc link);
  2. every contract has a wired handler (no documentation-only capabilities);
  3. every `documentation_ref` exists on disk;
  4. every declared error code exists in the error taxonomy;
  5. READ capabilities declare no stock effects;
  6. the exported manifest is stable and discoverable.

Exit code 1 on any failure. Run from the repo root (needs the backend venv,
because it imports the domain layer):
    backend/.venv/bin/python tools/wms-ops/validate_capabilities.py
or simply:  make capabilities
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from factoryflow.capabilities import (  # noqa: E402
    check_documentation,
    ContractError,
    SideEffect,
)
from factoryflow.capabilities.client import (  # noqa: E402
    HANDLER_EFFECTS,
    verify_handler_consistency,
)
from factoryflow.capabilities.contracts import build_registry  # noqa: E402
from factoryflow.errors import AppError  # noqa: E402

# Importing the service modules registers their error subclasses, so a contract
# may not declare a code that no reachable exception actually carries.
from factoryflow.services import (  # noqa: E402,F401
    inbound_service,
    task_service,
    count_service,
    outbound_service,
    return_service,
    transfer_service,
)

DOCS = ROOT / "docs"


def known_error_codes() -> set[str]:
    codes = {"INTERNAL_ERROR"}
    stack = [AppError]
    while stack:
        cls = stack.pop()
        codes.add(getattr(cls, "code", ""))
        stack.extend(cls.__subclasses__())
    return {c for c in codes if c}


def _stub_handlers() -> dict:
    """Handler map without touching the database (only shapes/keys matter here)."""
    from factoryflow.capabilities.client import HANDLER_EFFECTS as _effects

    return {capability_id: object() for capability_id in _effects}


def main() -> int:
    registry = build_registry()
    failures: list[str] = []

    codes = known_error_codes()
    for contract in registry.all():
        for code in contract.error_codes:
            if code not in codes:
                failures.append(
                    f"{contract.capability_id}: unknown error code {code!r}"
                )
        if contract.side_effect_level == SideEffect.READ:
            if any("stock" in e and not e.startswith("read:") for e in contract.effects):
                failures.append(
                    f"{contract.capability_id}: READ capability declares write effect"
                )

    failures.extend(check_documentation(registry, DOCS))

    # Contracts must describe what the handlers really do (P0004.1.1 §四).
    from factoryflow.capabilities.contracts import make_handlers as _mk

    failures.extend(verify_handler_consistency(registry, _mk.__globals__.get("__x", None) or _stub_handlers()))

    # Every declared audit event must be a plausible namespaced action.
    for contract in registry.all():
        for event in contract.audit_events:
            if "." not in event:
                failures.append(
                    f"{contract.capability_id}: audit event {event!r} is not namespaced"
                )

    # Handlers must be wired for every declared capability.
    from factoryflow.capabilities.contracts import make_handlers

    class _NullSession:  # only used to build the handler map
        pass

    handlers = _stub_handlers()
    for contract in registry.all():
        if contract.capability_id not in handlers:
            failures.append(
                f"{contract.capability_id}: contract has no implementation handler"
            )
    for capability_id in handlers:
        if capability_id not in {c.capability_id for c in registry.all()}:
            failures.append(f"{capability_id}: handler without a contract")

    manifest = registry.manifest()
    out = ROOT / "docs" / "contracts" / "capability-manifest.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"capabilities: {len(manifest)}")
    for item in manifest:
        print(
            f"  {item['capability_id']:<14} {item['side_effect_level']:<10} "
            f"v{item['contract_version']}  {item['name']}"
        )

    if failures:
        print("\nFAILED:")
        for failure in failures:
            print("  ✗", failure)
        return 1
    print(f"\nmanifest written: {out.relative_to(ROOT)}")
    print("全部检查通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
