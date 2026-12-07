"""Bootstrap the first administrator and an independent approver (P0006.1).

A fresh product database has no accounts, and the identity API itself requires an authorised
principal - so the *first* principal has to be created by an operator, not through the API.
This tool is that operator step: it creates (idempotently) a platform administrator and a
second, independent approver, each with a role covering the admitted capabilities.

It is not a production user-management path: later principals are created through
`/v1/admin/principals` by an administrator, as the console does.

Credentials come from the environment; nothing is written into the repository:

    FFWMS_DATABASE_URL=postgresql+psycopg://... \
    FFWMS_BOOTSTRAP_PASSWORD=... \
    python tools/wms-ops/bootstrap_admin.py
"""

from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from factoryflow.capabilities.contracts import build_registry
from factoryflow.identity import (
    AppPrincipal,
    AppRole,
    create_principal,
    create_role,
    grant_role,
    set_password,
)
from factoryflow.security import ADMITTED_CAPABILITIES

ADMIN_CODE = os.environ.get("FFWMS_BOOTSTRAP_ADMIN", "admin")
APPROVER_CODE = os.environ.get("FFWMS_BOOTSTRAP_APPROVER", "approver")
PASSWORD = os.environ.get("FFWMS_BOOTSTRAP_PASSWORD")


def _role_permissions() -> set[str]:
    """Every permission the admitted contracts declare, plus the platform ones.

    `*.global` is what makes the scope global (see security.create_context); it is granted
    only to these bootstrap roles, never through the console.
    """
    registry = build_registry()
    permissions = {
        permission
        for contract in registry.all()
        if contract.capability_id in ADMITTED_CAPABILITIES
        for permission in contract.permissions
    }
    permissions.update({
        "admin.identity", "approval.decide", "*.global",
    })
    return permissions


def _ensure_role(session: Session, code: str, name: str, permissions: set[str]) -> AppRole:
    """`create_role` already merges: an existing role gains the missing permissions."""
    return create_role(session, code=code, name=name, permissions=permissions)


def _ensure_principal(session: Session, code: str, password: str) -> AppPrincipal:
    existing = session.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    if existing is not None:
        return existing
    return create_principal(session, code=code, kind="user", password=password)


def main() -> int:
    if not PASSWORD or len(PASSWORD) < 8:
        print("FFWMS_BOOTSTRAP_PASSWORD (>= 8 chars) is required", file=sys.stderr)
        return 2
    url = os.environ.get("FFWMS_DATABASE_URL")
    if not url:
        print("FFWMS_DATABASE_URL is required", file=sys.stderr)
        return 2

    engine = create_engine(url)
    with Session(engine) as session:
        permissions = _role_permissions()
        _ensure_role(session, "platform-admin", "平台管理员", permissions)
        _ensure_role(session, "platform-approver", "独立审批人", permissions)

        admin = _ensure_principal(session, ADMIN_CODE, PASSWORD)
        approver = _ensure_principal(session, APPROVER_CODE, PASSWORD)
        grant_role(session, code=admin.code, role_code="platform-admin")
        grant_role(session, code=approver.code, role_code="platform-approver")
        # A re-run must not leave the accounts locked by an earlier experiment: reset the
        # password (which also clears the failure counter and the lockout).
        for principal in (admin, approver):
            if principal.password_hash is None or principal.locked_until is not None:
                set_password(session, code=principal.code, password=PASSWORD)
        session.commit()
        print(f"bootstrap ok: {admin.code} (admin), {approver.code} (independent approver)")
        print(f"permissions granted: {len(permissions)}")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
