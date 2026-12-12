#!/usr/bin/env python3
"""Install a FactoryFlow deployment: standard definitions, role templates, the first
administrator and an independent approver (P0007 foundation §6.1).

This is the operator step, not a user-management screen: a database with no principal cannot be
administered through the API. It is idempotent — running it twice changes nothing — and it never
invents a warehouse, product, partner or stock.

    FFWMS_DATABASE_URL=postgresql+psycopg://... \
    FFWMS_BOOTSTRAP_PASSWORD=... \
    backend/.venv/bin/python tools/wms-ops/system_init.py [--admin admin] [--approver approver]

Differences from the P0006.1 trial bootstrap, both required by the foundation rules (§2.2):

* the administrator gets `admin.identity`, `*.global` and read-only master data — **not** every
  business permission;
* the independent approver gets `approval.read`, `approval.decide` and read-only master data — it
  is a reviewer, not a warehouse operator. Separation of duty now rests on grants, not on habit.

Credentials come from the environment or an interactive prompt and are never written to Git,
logs or the database in clear text.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from factoryflow.identity import (  # noqa: E402
    AppPrincipal,
    create_principal,
    grant_role,
    set_password,
)
from factoryflow.identity.permissions import ROLE_TEMPLATES, assert_known  # noqa: E402
from factoryflow.services import standard_seed  # noqa: E402

#: The two roles an installation starts with, and the template each one takes.
INSTALL_ROLES = {
    "platform-admin": "platform-admin",
    "independent-approver": "independent-approver",
}


def _password(explicit: str | None) -> str:
    value = explicit or os.environ.get("FFWMS_BOOTSTRAP_PASSWORD")
    if value:
        if len(value) < 8:
            raise SystemExit("the bootstrap password must be at least 8 characters")
        return value
    if not sys.stdin.isatty():
        raise SystemExit("FFWMS_BOOTSTRAP_PASSWORD (>= 8 characters) is required")
    first = getpass.getpass("administrator password: ")
    second = getpass.getpass("repeat: ")
    if first != second:
        raise SystemExit("the passwords do not match")
    if len(first) < 8:
        raise SystemExit("the bootstrap password must be at least 8 characters")
    return first


def _ensure_principal(session: Session, code: str, password: str) -> AppPrincipal:
    existing = session.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    if existing is not None:
        return existing
    return create_principal(session, code=code, kind="user", password=password,
                            display_name=code)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="install standard definitions and accounts")
    parser.add_argument("--admin", default=os.environ.get("FFWMS_BOOTSTRAP_ADMIN", "admin"))
    parser.add_argument("--approver",
                        default=os.environ.get("FFWMS_BOOTSTRAP_APPROVER", "approver"))
    parser.add_argument("--password", default=None,
                        help="prefer FFWMS_BOOTSTRAP_PASSWORD or the interactive prompt")
    parser.add_argument("--skip-seed", action="store_true",
                        help="accounts only (definitions were seeded by a migration or earlier run)")
    args = parser.parse_args(argv)

    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        print("FFWMS_DATABASE_URL is required", file=sys.stderr)
        return 2
    password = _password(args.password)

    for template in ROLE_TEMPLATES:
        assert_known(template.permissions)

    engine = create_engine(url)
    with Session(engine) as session:
        report: dict[str, object] = {}
        if not args.skip_seed:
            seeded = standard_seed.seed_all(session)
            report["seeded"] = {key: len(value) for key, value in seeded.items()}

        admin = _ensure_principal(session, args.admin, password)
        approver = _ensure_principal(session, args.approver, password)
        grant_role(session, code=admin.code, role_code=INSTALL_ROLES["platform-admin"],
                   actor="system_init")
        grant_role(session, code=approver.code,
                   role_code=INSTALL_ROLES["independent-approver"], actor="system_init")
        # A re-run must not leave an account locked by an earlier experiment.
        for principal in (admin, approver):
            if principal.password_hash is None or principal.locked_until is not None:
                set_password(session, code=principal.code, password=password,
                             actor="system_init")
        session.commit()
        report["accounts"] = {admin.code: "platform-admin",
                              approver.code: "independent-approver"}
        report["note"] = ("roles are templates; grant business permissions and a data scope "
                          "for each real岗位 through the console")
    engine.dispose()
    for key, value in report.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
