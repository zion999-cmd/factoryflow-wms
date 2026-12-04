"""P0005.1 — production identity and the unified capability API over real HTTP."""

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
    AppPrincipal,
    DatabaseCredentialVerifier,
    create_principal,
    create_role,
    create_service_principal,
    grant_role,
    login,
    revoke_role,
    revoke_sessions,
    rotate_service_credential,
    set_password,
    set_scopes,
    set_status,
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
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                    zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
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


def principal_with(db, world, *, permissions=("stock.read",), scope=True):
    code = uniq("u")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("r")
    create_role(db, code=role, permissions=set(permissions))
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code,
               warehouse_ids={world["wh"].id} if scope else set(),
               owner_ids={world["ox"].id} if scope else set())
    db.commit()
    return code, role


def token_for(db, code):
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}


def read_body(world):
    return {"location_id": world["bin"].id, "identity_id": world["identity"].id}


# ------------------------------------------------------------------ identity
def test_login_call_then_permission_revoked_is_refused(db, world):
    client = make_client(db)
    code, role = principal_with(db, world)
    headers = token_for(db, code)
    assert client.get("/v1/capabilities", headers=headers).status_code == 200
    first = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                        json={"payload": read_body(world)})
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "succeeded"

    revoke_role(db, code=code, role_code=role)
    db.commit()
    denied = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                         json={"payload": read_body(world)})
    assert denied.status_code in (403, 404), denied.text


def test_anonymous_expired_and_disabled_are_refused(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    headers = token_for(db, code)
    assert client.get("/v1/capabilities").status_code == 401
    assert client.get("/v1/capabilities",
                      headers={"Authorization": "Bearer nope"}).status_code == 401
    revoke_sessions(db, code=code)
    db.commit()
    assert client.get("/v1/capabilities", headers=headers).status_code == 401
    headers2 = token_for(db, code)
    set_status(db, code=code, status="disabled")
    db.commit()
    assert client.get("/v1/capabilities", headers=headers2).status_code == 401


def test_logout_revokes_the_session(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    headers = token_for(db, code)
    assert client.post("/v1/auth/logout", headers=headers).status_code == 200
    assert client.get("/v1/capabilities", headers=headers).status_code == 401


def test_service_principal_rotation_and_no_password_login(db, world):
    client = make_client(db)
    code = uniq("svc")
    _principal, secret = create_service_principal(db, code=code)
    create_role(db, code="sys-batch", permissions={"stock.read"})
    grant_role(db, code=code, role_code="sys-batch")
    set_scopes(db, code=code, warehouse_ids={world["wh"].id},
               owner_ids={world["ox"].id})
    db.commit()
    token = login(db, code=code, password=secret)["access_token"]
    db.commit()
    assert client.get("/v1/capabilities",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 200
    # The old secret stops working once rotated.
    new_secret = rotate_service_credential(db, code=code)
    db.commit()
    assert new_secret != secret
    assert client.post("/v1/auth/login", json={"code": code, "password": secret}
                       ).status_code == 401
    assert client.post("/v1/auth/login", json={"code": code, "password": new_secret}
                       ).status_code == 200


def test_agent_delegation_never_widens_the_user(db, world):
    from factoryflow.identity import set_password as _set  # noqa: F401

    client = make_client(db)
    user, _role = principal_with(db, world, permissions=("stock.read",))
    agent = uniq("ag")
    create_principal(db, code=agent, kind="agent", delegator_code=user, password=PASSWORD)
    create_role(db, code="agent-role", permissions={"stock.read", "stock.reconcile"})
    grant_role(db, code=agent, role_code="agent-role")
    set_scopes(db, code=agent, warehouse_ids={world["wh"].id},
               owner_ids={world["ox"].id})
    db.commit()
    from factoryflow.identity import create_delegation

    create_delegation(db, agent_code=agent, delegator_code=user, purpose="assist")
    db.commit()
    headers = token_for(db, agent)
    context = client.get("/v1/capabilities", headers=headers)
    assert context.status_code == 200, context.text
    visible = {c["capability_id"] for c in context.json()["capabilities"]}
    # The agent's own role also grants stock.reconcile, but the user's does not:
    # effective authority is the intersection.
    assert "CAP-INV-014" in visible
    assert "CAP-INV-015" not in visible


def test_password_is_argon2id_and_never_stored_plain(db, world):
    code = uniq("u")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    db.commit()
    principal = db.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    assert principal.password_hash.startswith("$argon2id$")
    assert PASSWORD not in principal.password_hash


def test_locked_after_repeated_failures(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    for _ in range(5):
        assert client.post("/v1/auth/login",
                           json={"code": code, "password": "wrong-pass"}).status_code == 401
    # Even the right password is refused while locked.
    assert client.post("/v1/auth/login",
                       json={"code": code, "password": PASSWORD}).status_code == 401


# ------------------------------------------------------------------- the API
def test_reserved_fields_are_rejected(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    headers = token_for(db, code)
    for field in ("actor_id", "permissions", "authorized_by", "_approval_grant"):
        response = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                               json={"payload": {**read_body(world), field: "x"}})
        assert response.status_code == 422, (field, response.text)


def test_unknown_capability_is_404_without_leaking(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    headers = token_for(db, code)
    unknown = client.post("/v1/capabilities/CAP-NOPE-001", headers=headers,
                          json={"payload": {}})
    assert unknown.status_code == 404
    assert "CAP-NOPE" not in unknown.text
    # A capability the principal cannot use is deliberately indistinguishable.
    forbidden = client.post("/v1/capabilities/CAP-INV-016", headers=headers,
                            json={"payload": {}})
    assert forbidden.status_code == 404


def test_out_of_scope_object_is_404_not_leaked(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world, scope=False)
    headers = token_for(db, code)
    response = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                           json={"payload": read_body(world)})
    assert response.status_code in (403, 404), response.text
    assert str(world["identity"].id) not in response.text


def test_command_ref_replays_and_conflicts(db, world):
    client = make_client(db)
    code, _role = principal_with(db, world)
    headers = token_for(db, code)
    body = {"payload": read_body(world), "command_ref": uniq("cmd")}
    first = client.post("/v1/capabilities/CAP-INV-014", headers=headers, json=body)
    assert first.status_code == 200 and not first.json().get("replayed")
    second = client.post("/v1/capabilities/CAP-INV-014", headers=headers, json=body)
    assert second.status_code == 200 and second.json()["replayed"] is True
    assert second.json()["result"] == first.json()["result"]
    conflict = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                           json={"payload": {**read_body(world), "extra": 1},
                                 "command_ref": body["command_ref"]})
    assert conflict.status_code == 409


def test_discovery_is_filtered_by_permission_and_admission(db, world):
    client = make_client(db)
    reader, _r1 = principal_with(db, world, permissions=("stock.read",))
    reader_headers = token_for(db, reader)
    visible = {c["capability_id"] for c in client.get(
        "/v1/capabilities", headers=reader_headers).json()["capabilities"]}
    assert "CAP-INV-014" in visible
    assert "CAP-INV-016" not in visible
    manager, _r2 = principal_with(db, world,
                                  permissions=("stock.reconcile", "stock.reconcile.apply"))
    manager_headers = token_for(db, manager)
    manager_visible = {c["capability_id"] for c in client.get(
        "/v1/capabilities", headers=manager_headers).json()["capabilities"]}
    assert "CAP-INV-016" in manager_visible
    for item in client.get("/v1/capabilities",
                           headers=reader_headers).json()["capabilities"]:
        assert item["capability_id"] in visible
        assert "input_schema" in item and "side_effect_level" in item
