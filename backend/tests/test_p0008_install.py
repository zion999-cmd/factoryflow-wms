"""新站隔离安装、存量预览及密码生命周期，真实 PostgreSQL。"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import Session

from factoryflow.audit.models import AuditEvent
from factoryflow.identity import (
    AppPrincipal, UserSession, active_delegation, create_delegation, create_principal,
    create_role, login, principal_permissions, set_password, set_status,
)
from factoryflow.identity.permissions import TEMPLATE_BY_CODE

BACKEND = Path(__file__).resolve().parents[1]
OPS = BACKEND.parent / "tools" / "wms-ops"


def test_installer_and_parallel_cutover(temp_databases):
    _, url = temp_databases("install")
    # Percent-encode an equivalent unreserved character in the actual test DB name.
    # This exercises ConfigParser interpolation without putting a password in output.
    from sqlalchemy.engine import make_url
    target = make_url(url).database
    assert target.startswith("factoryflow_test_")
    encoded = url.replace("/" + target, "/%66" + target[1:])
    assert encoded != url and make_url(encoded).database == target
    env = {**os.environ, "FFWMS_DATABASE_URL": encoded, "FFWMS_TEST_DATABASE_URL": url}
    for key in ("", "APPROVER_", "REVIEWER_"):
        env["FFWMS_BOOTSTRAP_" + key + "PASSWORD"] = secrets.token_hex(18)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                   env=env, cwd=BACKEND, check=True, timeout=45)

    def run(*args, name="system_init", ok=True):
        out = subprocess.run([sys.executable, str(OPS / (name + ".py")), *args],
                             env=env, cwd=BACKEND, input="", text=True, timeout=20,
                             capture_output=True)
        assert out.returncode == (0 if ok else 1), out.stderr
        for key, value in env.items():
            if "BOOTSTRAP" in key and key.endswith("PASSWORD"):
                assert value not in out.stdout and value not in out.stderr
        return out.stdout

    key = "FFWMS_BOOTSTRAP_APPROVER_PASSWORD"
    password = env[key]
    env[key] = env["FFWMS_BOOTSTRAP_PASSWORD"]
    assert not run(ok=False)
    env[key] = password
    run(name="bootstrap_admin")
    # No pool may keep an idle connection after this temporary installation.
    with Session(create_engine(url, poolclass=NullPool)) as db:
        def get(code):
            return db.scalar(select(AppPrincipal).where(AppPrincipal.code == code))

        def check(prefix=""):
            for code, role in [("admin", "platform-admin"), ("approver", "independent-approver"),
                               ("reviewer", "access-reviewer")]:
                person = get(prefix + code)
                assert principal_permissions(db, person) == set(TEMPLATE_BY_CODE[role].permissions)

        check()
        old = get("admin").password_hash
        set_status(db, code="admin", status="disabled")
        db.commit()
        env["FFWMS_BOOTSTRAP_PASSWORD"] = secrets.token_hex(18)
        run()
        db.expire_all()
        assert get("admin").password_hash == old and get("admin").status == "disabled"
        create_role(db, code="platform-admin", permissions={"outbound.ship"})
        db.commit()
        run(ok=False)
        args = ["--parallel", "--admin", "new-admin", "--approver", "new-approver",
                "--reviewer", "new-reviewer"]
        plan = json.loads(run(*args, "--preview"))
        assert plan["plan"]["roles"]["platform-admin"]["extra"] == ["outbound.ship"]
        assert get("new-admin") is None
        create_role(db, code="platform-admin", permissions={"count.post"})
        db.commit()
        run(*args, "--confirm", plan["digest"], ok=False)
        assert get("new-admin") is None
        updated = json.loads(run(*args, "--preview"))
        run(*args, "--confirm", updated["digest"])
        check("new-")
        assert {"count.post", "outbound.ship"} <= principal_permissions(db, get("admin"))
        assert get("admin").password_hash == old and get("admin").status == "disabled"
        assert len(db.scalars(select(AuditEvent).where(AuditEvent.action == "identity.install")).all()) == 2


@pytest.mark.parametrize("operation", ["disable", "reset"])
def test_old_sessions_and_delegation_do_not_revive(db, operation):
    person, agent, pwd = (secrets.token_hex(12) for _ in range(3))
    create_principal(db, code=person, password=pwd)
    create_principal(db, code=agent, kind="agent", delegator_code=person, password=pwd)
    create_delegation(db, agent_code=agent, delegator_code=person)
    ids = [login(db, code=k, password=pwd)["session_id"] for k in (person, agent)]
    db.commit()

    def change():
        if operation == "disable":
            set_status(db, code=person, status="disabled")
            set_status(db, code=person, status="active")
        else:
            set_password(db, code=person, password=secrets.token_hex(16))

    def sessions():
        return db.scalars(select(UserSession).where(UserSession.session_id.in_(ids),
                                                   UserSession.revoked_at.is_(None))).all()

    change()
    db.rollback()
    assert len(sessions()) == 2
    change()
    db.commit()
    assert not sessions()
    assert not active_delegation(db, agent_code=agent)
    create_delegation(db, agent_code=agent, delegator_code=person)
    assert not sessions()
