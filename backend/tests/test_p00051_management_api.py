"""P0005.1 — management, approval and result-lookup HTTP endpoints.

Management is a separate authority from business execution: the admin permission is a
platform permission, not a capability permission, so holding it never widens a business
data scope by itself.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, Warehouse
from factoryflow.identity import (
    DatabaseCredentialVerifier,
    create_principal,
    create_role,
    grant_role,
    login,
)
from factoryflow.services import inbound_service, task_service
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal
PASSWORD = "correct horse battery staple"


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


@pytest.fixture()
def world(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    ox = Owner(code=f"OX{u}", name="Owner")
    db.add(ox)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="D", kind="dock", zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    db.add_all([dock, bin_a])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=ox.id)
    db.add(product)
    db.commit()
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=ox.id, warehouse_id=wh.id,
        lines=[InboundLineInput(product_id=product.id, expected_qty=D(10))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=dock.id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=uniq("c"))
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=bin_a.id)
    task_service.post_task(db, task.id)
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product.id))
    return {"wh": wh, "ox": ox, "bin": bin_a, "identity": identity}


def make_client(db):
    from factoryflow.main import create_app

    engine = create_engine(settings.database_url)
    app = create_app()
    app.state.credential_verifier = DatabaseCredentialVerifier(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    return TestClient(app, raise_server_exceptions=False)


def headers_for(db, code):
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()          # the HTTP side uses its own session and must see the row
    return {"Authorization": f"Bearer {token}"}


def admin_headers(db, world):
    code = uniq("adm")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    create_role(db, code=uniq("admin"), permissions={"admin.identity"})
    role = db.scalar(select(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole)
                     .where(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole.code
                            .like("admin-%")))
    grant_role(db, code=code, role_code=role.code)
    db.commit()
    return code, headers_for(db, code)


# ------------------------------------------------------------------- admin API
def test_admin_creates_a_user_and_the_user_can_call(db, world):
    client = make_client(db)
    _admin, admin_headers_ = admin_headers(db, world)
    user = uniq("u")
    created = client.post("/v1/admin/principals", headers=admin_headers_,
                          json={"code": user, "kind": "user", "password": PASSWORD})
    assert created.status_code == 200, created.text
    role = uniq("r")
    assert client.post("/v1/admin/roles", headers=admin_headers_,
                       json={"code": role, "permissions": ["stock.read"]}).status_code == 200
    assert client.post(f"/v1/admin/principals/{user}/roles", headers=admin_headers_,
                       json={"role_code": role}).status_code == 200
    assert client.post(f"/v1/admin/principals/{user}/scopes", headers=admin_headers_,
                       json={"warehouse_ids": [world["wh"].id],
                             "owner_ids": [world["ox"].id]}).status_code == 200
    described = client.get(f"/v1/admin/principals/{user}", headers=admin_headers_)
    assert described.json()["permissions"] == ["stock.read"]
    assert described.json()["warehouse_ids"] == [world["wh"].id]

    user_headers = headers_for(db, user)
    call = client.post("/v1/capabilities/CAP-INV-014", headers=user_headers,
                       json={"payload": {"location_id": world["bin"].id,
                                         "identity_id": world["identity"].id}})
    assert call.status_code == 200, call.text


def test_business_permission_does_not_grant_management(db, world):
    client = make_client(db)
    user = uniq("u")
    create_principal(db, code=user, kind="user", password=PASSWORD)
    create_role(db, code=uniq("ops"), permissions={"stock.read"})
    role = db.scalar(select(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole)
                     .where(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole.code
                            .like("ops-%")))
    grant_role(db, code=user, role_code=role.code)
    db.commit()
    headers = headers_for(db, user)
    response = client.post("/v1/admin/principals", headers=headers,
                           json={"code": uniq("x"), "kind": "user", "password": PASSWORD})
    assert response.status_code == 403, response.text


def test_user_cannot_promote_itself(db, world):
    client = make_client(db)
    user = uniq("u")
    create_principal(db, code=user, kind="user", password=PASSWORD)
    create_role(db, code=uniq("ops"), permissions={"stock.read"})
    role = db.scalar(select(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole)
                     .where(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole.code
                            .like("ops-%")))
    grant_role(db, code=user, role_code=role.code)
    db.commit()
    headers = headers_for(db, user)
    for path, body in (
        (f"/v1/admin/principals/{user}/roles", {"role_code": "admin"}),
        ("/v1/admin/roles", {"code": uniq("r2"), "permissions": ["admin.identity"]}),
    ):
        assert client.post(path, headers=headers, json=body).status_code == 403


def test_disabled_principal_loses_access_immediately(db, world):
    client = make_client(db)
    _admin, admin_headers_ = admin_headers(db, world)
    user = uniq("u")
    client.post("/v1/admin/principals", headers=admin_headers_,
                json={"code": user, "kind": "user", "password": PASSWORD})
    role = uniq("r")
    client.post("/v1/admin/roles", headers=admin_headers_,
                json={"code": role, "permissions": ["stock.read"]})
    client.post(f"/v1/admin/principals/{user}/roles", headers=admin_headers_,
                json={"role_code": role})
    client.post(f"/v1/admin/principals/{user}/scopes", headers=admin_headers_,
                json={"warehouse_ids": [world["wh"].id], "owner_ids": [world["ox"].id]})
    headers = headers_for(db, user)
    assert client.get("/v1/capabilities", headers=headers).status_code == 200
    assert client.post(f"/v1/admin/principals/{user}/status", headers=admin_headers_,
                       json={"status": "disabled"}).status_code == 200
    assert client.get("/v1/capabilities", headers=headers).status_code == 401


# --------------------------------------------------------------- approval REST
def test_approval_lifecycle_over_http_with_separation_of_duties(db, world):
    client = make_client(db)
    _admin, admin_headers_ = admin_headers(db, world)
    requester, approver = uniq("u"), uniq("u")
    for code in (requester, approver):
        client.post("/v1/admin/principals", headers=admin_headers_,
                    json={"code": code, "kind": "user", "password": PASSWORD})
        client.post(f"/v1/admin/principals/{code}/scopes", headers=admin_headers_,
                    json={"warehouse_ids": [world["wh"].id],
                          "owner_ids": [world["ox"].id]})
    requester_role = uniq("req")
    client.post("/v1/admin/roles", headers=admin_headers_,
                json={"code": requester_role, "permissions": ["task.compensate"]})
    client.post(f"/v1/admin/principals/{requester}/roles", headers=admin_headers_,
                json={"role_code": requester_role})
    requester_headers = headers_for(db, requester)
    approver_headers = headers_for(db, approver)

    # The approver needs the approval authority (a platform permission, not a business one).
    approval_role = uniq("appr")
    client.post("/v1/admin/roles", headers=admin_headers_,
                json={"code": approval_role, "permissions": ["approval.decide"]})
    client.post(f"/v1/admin/principals/{approver}/roles", headers=admin_headers_,
                json={"role_code": approval_role})
    approver_headers = headers_for(db, approver)

    # The subject is resolved server-side from the business payload.
    created = client.post("/v1/approvals", headers=requester_headers, json={
        "capability_id": "CAP-MV-002",
        "payload": {"task_id": 999_999, "reason": "compensate"},
    })
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]

    # The requester cannot approve its own request, even before the SoD check runs it
    # lacks the approval authority (403 either way, and nothing is approved).
    self_approve = client.post(f"/v1/approvals/{approval_id}/decide",
                               headers=requester_headers, json={"approve": True})
    assert self_approve.status_code == 403, self_approve.text

    approved = client.post(f"/v1/approvals/{approval_id}/decide",
                           headers=approver_headers, json={"approve": True})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    described = client.get(f"/v1/approvals/{approval_id}", headers=approver_headers)
    assert described.json()["status"] == "approved"
    assert described.json()["decided_by"] == approver

    revoked = client.post(f"/v1/approvals/{approval_id}/revoke", headers=approver_headers)
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"


def test_command_result_lookup_is_scoped_to_the_caller(db, world):
    client = make_client(db)
    _admin, admin_headers_ = admin_headers(db, world)
    owner, other = uniq("u"), uniq("u")
    for code in (owner, other):
        client.post("/v1/admin/principals", headers=admin_headers_,
                    json={"code": code, "kind": "user", "password": PASSWORD})
        client.post(f"/v1/admin/principals/{code}/roles", headers=admin_headers_,
                    json={"role_code": "noop"}) if False else None
    create_role(db, code=uniq("r"), permissions={"stock.read"})
    role = db.scalar(select(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole)
                     .where(__import__("factoryflow.identity", fromlist=["AppRole"]).AppRole.code
                            .like("r-%")))
    for code in (owner, other):
        client.post(f"/v1/admin/principals/{code}/roles", headers=admin_headers_,
                    json={"role_code": role.code})
        client.post(f"/v1/admin/principals/{code}/scopes", headers=admin_headers_,
                    json={"warehouse_ids": [world["wh"].id],
                          "owner_ids": [world["ox"].id]})
    headers = headers_for(db, owner)
    ref = uniq("cmd")
    called = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                         json={"payload": {"location_id": world["bin"].id,
                                           "identity_id": world["identity"].id},
                               "command_ref": ref})
    assert called.status_code == 200, called.text
    mine = client.get(f"/v1/commands/{ref}", headers=headers)
    assert mine.status_code == 200 and mine.json()["status"] == "succeeded"
    # Another principal cannot read my command evidence.
    other_headers = headers_for(db, other)
    assert client.get(f"/v1/commands/{ref}", headers=other_headers).status_code == 404
