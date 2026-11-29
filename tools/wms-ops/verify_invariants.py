#!/usr/bin/env python3
"""Verify the stock invariants (INV-A1..A7, INV-R1) and print every violation.

Read-only. Exit code 1 when any violation is found, so it can gate a migration
step or run in CI.
    backend/.venv/bin/python tools/wms-ops/verify_invariants.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.services import inventory_service  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


def main() -> int:
    with Session(get_engine()) as session:
        violations = inventory_service.invariant_violations(session)
    print(json.dumps({"violations": violations, "count": len(violations)}, indent=2, default=str))
    if violations:
        print(f"\nFAILED: {len(violations)} invariant violation(s)")
        return 1
    print("\nall invariants hold ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
