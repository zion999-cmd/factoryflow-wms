#!/usr/bin/env python3
"""Apply the standard master-data seed (idempotent, never overwrites).

    backend/.venv/bin/python tools/wms-ops/seed_standard.py [--dry-run]

Creates only missing vocabulary rows: location types (physical forms) and unit
codes. Existing rows are left untouched, so a deployed warehouse keeps its own
configuration (P0004.2-A intake D-5). Zones, locations, owners and products are
site data and are deliberately not seeded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from factoryflow.db import get_engine  # noqa: E402
from factoryflow.services import standard_seed  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    with Session(get_engine()) as session:
        report = standard_seed.seed_all(session)
        if dry_run:
            session.rollback()
            report = {k: [f"{c} (would be created)" for c in v] for k, v in report.items()}
        else:
            session.commit()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
