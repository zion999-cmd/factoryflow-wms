"""Historical combined roles for browser regressions only. Never an installer."""
import os
import re
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from factoryflow.identity import AppPrincipal, create_principal, create_role, grant_role
from factoryflow.identity.permissions import contract_permissions

url = os.environ["FFWMS_TEST_DATABASE_URL"]
if url != os.environ["FFWMS_DATABASE_URL"]:
    raise SystemExit("E2E URL mismatch")
with Session(create_engine(url)) as db, db.begin():
    name = db.scalar(text("select current_database()"))
    local = (name == "factoryflow_test"
             and os.environ.get("FFWMS_E2E_DB") == name
             and db.scalar(text("select current_user")) == "ff_test"
             and os.environ.get("FFWMS_LOCAL_INSTANCE") == db.scalar(text("show cluster_name")))
    if not (local or re.fullmatch("factoryflow_e2e(_[a-z0-9_]+)?", name)) or db.scalar(select(AppPrincipal.id)):
        raise SystemExit("Requires a fresh E2E database")
    for name in ("admin", "approver"):
        code = os.environ.get("FFWMS_BOOTSTRAP_" + name.upper(), name)
        role = create_role(db, code="platform-" + name,
                           permissions=contract_permissions() | {"admin.identity", "approval.decide", "*.global"})
        create_principal(db, code=code, password=os.environ["FFWMS_BOOTSTRAP_PASSWORD"], actor="e2e")
        grant_role(db, code=code, role_code=role.code, actor="e2e")
    for code, permissions in (("e2e-reviewer", {"admin.authorize"}),
                              ("e2e-issuer", {"admin.identity", "*.global", "masterdata.read"})):
        role = create_role(db, code=code, permissions=permissions)
        create_principal(db, code=code, password=os.environ["FFWMS_BOOTSTRAP_PASSWORD"], actor="e2e")
        grant_role(db, code=code, role_code=role.code, actor="e2e")
