"""P0005.1 — principal, credential, session and delegation lifecycle over HTTP."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Warehouse
from factoryflow.identity import (
    AppPrincipal,
    DatabaseCredentialVerifier,
    create_role,
    grant_role,
    login,
)

PASSWORD = "correct horse battery staple"


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


@pytest.fixture()
def scene(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    owner = Owner(code=f"O{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    db.add(bin_a)
    db.commit()
    return {"wh": wh, "owner": owner, "bin": bin_a}


def client_for(db):
    from factoryflow.main import create_app

    app = create_app()
    app.state.credential_verifier = DatabaseCredentialVerifier(
        sessionmaker(bind=create_engine(settings.database_url), expire_on_commit=False)
    )
    return TestClient(app, raise_server_exceptions=False)


def headers_of(db, code, password=PASSWORD):
    token = login(db, code=code, password=password)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def admin(db, scene):
    client = client_for(db)
    code = uniq("adm")
    role = uniq("admin")
    create_role(db, code=role, permissions={"admin.identity"})
    from factoryflow.identity import create_principal

    create_principal(db, code=code, kind="user", password=PASSWORD)
    grant_role(db, code=code, role_code=role)
    db.commit()
    return client, headers_of(db, code), code


def test_user_lifecycle_through_the_admin_api(db, scene, admin):
    client, admin_headers, _admin_code = admin
    user = uniq("u")
    assert client.post("/v1/admin/principals", headers=admin_headers,
                       json={"code": user, "kind": "user",
                             "password": PASSWORD}).status_code == 200
    role = uniq("ops")
    client.post("/v1/admin/roles", headers=admin_headers,
                json={"code": role, "permissions": ["stock.read"]})
    client.post(f"/v1/admin/principals/{user}/roles", headers=admin_headers,
                json={"role_code": role})
    client.post(f"/v1/admin/principals/{user}/scopes", headers=admin_headers,
                json={"warehouse_ids": [scene["wh"].id],
                      "owner_ids": [scene["owner"].id]})
    listed = client.get("/v1/admin/principals", headers=admin_headers).json()
    assert user in {row["code"] for row in listed["principals"]}

    # Password change is real: the old password stops working, the new one starts.
    assert client.post(f"/v1/admin/principals/{user}/password", headers=admin_headers,
                       json={"password": "another-long-password"}).status_code == 200
    assert client.post("/v1/auth/login",
                       json={"code": user, "password": PASSWORD}).status_code == 401
    new_headers = headers_of(db, user, password="another-long-password")
    assert client.get("/v1/capabilities", headers=new_headers).status_code == 200

    # Disable → immediate 401; re-enable → the old session stays revoked.
    client.post(f"/v1/admin/principals/{user}/status", headers=admin_headers,
                json={"status": "disabled"})
    assert client.get("/v1/capabilities", headers=new_headers).status_code == 401
    client.post(f"/v1/admin/principals/{user}/status", headers=admin_headers,
                json={"status": "active"})
    assert client.get("/v1/capabilities", headers=new_headers).status_code == 401
    assert client.get("/v1/capabilities", headers=headers_of(db, user,
                                                             "another-long-password")).status_code == 200


def test_service_principal_secret_is_returned_once_and_rotates(db, scene, admin):
    client, admin_headers, _c = admin
    code = uniq("svc")
    created = client.post("/v1/admin/service-principals", headers=admin_headers,
                          json={"code": code, "kind": "service",
                                "display_name": "WCS bridge"})
    assert created.status_code == 200, created.text
    secret = created.json()["secret"]
    assert secret and len(secret) > 20

    role = uniq("batch")
    client.post("/v1/admin/roles", headers=admin_headers,
                json={"code": role, "permissions": ["stock.read"]})
    client.post(f"/v1/admin/principals/{code}/roles", headers=admin_headers,
                json={"role_code": role})
    client.post(f"/v1/admin/principals/{code}/scopes", headers=admin_headers,
                json={"warehouse_ids": [scene["wh"].id],
                      "owner_ids": [scene["owner"].id]})
    token = login(db, code=code, password=secret)["access_token"]
    db.commit()
    assert client.get("/v1/capabilities", headers={
        "Authorization": f"Bearer {token}"}).status_code == 200

    rotated = client.post(f"/v1/admin/principals/{code}/rotate", headers=admin_headers)
    assert rotated.status_code == 200
    new_secret = rotated.json()["secret"]
    assert new_secret != secret
    assert client.post("/v1/auth/login",
                       json={"code": code, "password": secret}).status_code == 401
    assert client.post("/v1/auth/login",
                       json={"code": code, "password": new_secret}).status_code == 200
    # No endpoint ever returns the stored secret again.
    described = client.get(f"/v1/admin/principals/{code}", headers=admin_headers)
    assert new_secret not in described.text and secret not in described.text


def test_session_listing_and_revocation(db, scene, admin):
    client, admin_headers, _c = admin
    user = uniq("u")
    client.post("/v1/admin/principals", headers=admin_headers,
                json={"code": user, "kind": "user", "password": PASSWORD})
    headers = headers_of(db, user)
    sessions = client.get(f"/v1/admin/sessions?code={user}",
                          headers=admin_headers).json()
    assert sessions["count"] == 1
    session_id = sessions["sessions"][0]["session_id"]
    assert sessions["sessions"][0]["revoked_at"] is None

    assert client.delete(f"/v1/admin/sessions/{session_id}",
                         headers=admin_headers).status_code == 200
    assert client.get("/v1/capabilities", headers=headers).status_code == 401


def test_delegation_lifecycle_and_intersection(db, scene, admin):
    client, admin_headers, _c = admin
    user, agent = uniq("u"), uniq("ag")
    client.post("/v1/admin/principals", headers=admin_headers,
                json={"code": user, "kind": "user", "password": PASSWORD})
    client.post("/v1/admin/principals", headers=admin_headers,
                json={"code": agent, "kind": "agent", "password": PASSWORD,
                      "delegator_code": user})
    user_role, agent_role = uniq("ur"), uniq("ar")
    client.post("/v1/admin/roles", headers=admin_headers,
                json={"code": user_role, "permissions": ["stock.read"]})
    client.post("/v1/admin/roles", headers=admin_headers,
                json={"code": agent_role,
                      "permissions": ["stock.read", "stock.reconcile"]})
    client.post(f"/v1/admin/principals/{user}/roles", headers=admin_headers,
                json={"role_code": user_role})
    client.post(f"/v1/admin/principals/{agent}/roles", headers=admin_headers,
                json={"role_code": agent_role})
    for code in (user, agent):
        client.post(f"/v1/admin/principals/{code}/scopes", headers=admin_headers,
                    json={"warehouse_ids": [scene["wh"].id],
                          "owner_ids": [scene["owner"].id]})

    # Without a delegation fact the agent is not usable at all.
    agent_headers = headers_of(db, agent)
    assert client.get("/v1/capabilities", headers=agent_headers).status_code == 401

    created = client.post("/v1/admin/delegations", headers=admin_headers,
                          json={"agent_code": agent, "delegator_code": user,
                                "purpose": "assist"})
    assert created.status_code == 200, created.text
    listed = client.get(f"/v1/admin/delegations?agent_code={agent}",
                        headers=admin_headers).json()
    assert listed["count"] == 1 and listed["delegations"][0]["status"] == "active"

    agent_headers = headers_of(db, agent)
    visible = {c["capability_id"] for c in client.get(
        "/v1/capabilities", headers=agent_headers).json()["capabilities"]}
    # Intersection: the user has stock.read only, so the agent cannot see reconcile.
    assert "CAP-INV-014" in visible
    assert "CAP-INV-015" not in visible

    assert client.delete(f"/v1/admin/delegations?agent_code={agent}"
                         f"&delegator_code={user}", headers=admin_headers).status_code == 200
    assert client.get("/v1/capabilities", headers=agent_headers).status_code == 401


def test_admin_actions_leave_audit_rows(db, scene, admin):
    client, admin_headers, _code = admin
    from factoryflow.audit.models import AuditEvent

    before = len(db.scalars(select(AuditEvent)).all())
    user = uniq("u")
    client.post("/v1/admin/principals", headers=admin_headers,
                json={"code": user, "kind": "user", "password": PASSWORD})
    client.post(f"/v1/admin/principals/{user}/status", headers=admin_headers,
                json={"status": "disabled"})
    db.expire_all()
    actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
    assert "identity.principal_created" in actions
    assert "identity.status_changed" in actions
    assert len(db.scalars(select(AuditEvent)).all()) >= before + 2
    # Secrets never reach the audit trail.
    for row in db.scalars(select(AuditEvent)).all():
        assert PASSWORD not in str(row.sanitized_metadata)
