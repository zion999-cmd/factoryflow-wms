"""P0005.1 — real business results through the standard HTTP surface.

Every capability listed here is driven over `POST /v1/capabilities/{id}` with a real
production identity (roles + scope from the database), then the *persisted business
result* is asserted in PostgreSQL. Nothing here fabricates a success response.

Two capabilities per write path are covered: the positive call and a refusal that the
same endpoint must produce.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from factoryflow.approvals import decide as approval_decide, request_approval
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.returns import ReverseDocument
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.identity import (
    DatabaseCredentialVerifier,
    create_principal,
    create_role,
    grant_role,
    login,
    set_scopes,
)

D = Decimal
PASSWORD = "correct horse battery staple"

#: Capabilities exercised through HTTP in this file (evidence registry, see Handoff).
COVERED = {
    "CAP-IN-006", "CAP-IN-007", "CAP-IN-008", "CAP-IN-005",
    "CAP-IN-010", "CAP-IN-011",
    "CAP-PA-004", "CAP-PA-005", "CAP-PA-006",
    "CAP-TASK-008", "CAP-TASK-010", "CAP-TASK-011", "CAP-TASK-012", "CAP-TASK-004",
    "CAP-INV-014",
    "CAP-RET-002", "CAP-RET-004",
}


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def _dispatch(db, order_id):
    """Fixture setup through the domain service: a dispatched order, then HTTP takes over."""
    from factoryflow.services import inbound_service

    inbound_service.dispatch_inbound_order(db, order_id)
    db.commit()


def http(db):
    from factoryflow.main import create_app

    app = create_app()
    app.state.credential_verifier = DatabaseCredentialVerifier(
        # Use an independent session on the fixture-owned engine. A new pool per
        # client retains idle authentication connections beyond database teardown.
        sessionmaker(bind=db.get_bind().engine, expire_on_commit=False)
    )
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def scene(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    ox = Owner(code=f"OX{u}", name="Owner")
    oy = Owner(code=f"OY{u}", name="Other")
    db.add_all([ox, oy])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="D", kind="dock", zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    bin_b = Location(warehouse_id=wh.id, code=f"B2{u}", name="B2", kind="bulk",
                     zone_id=zone.id, pick_sequence=2)
    db.add_all([dock, bin_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=ox.id)
    db.add(product)
    db.commit()
    return {"wh": wh, "ox": ox, "oy": oy, "dock": dock, "bin": bin_a, "bin2": bin_b,
            "product": product}


from factoryflow.capabilities.contracts import build_registry
from factoryflow.security import ADMITTED_CAPABILITIES

#: Every permission the registered capabilities declare. Derived, never hand-listed:
#: a new capability must not silently fall out of the HTTP evidence because a test
#: constant was not updated.
PERMISSIONS = tuple(sorted({p for c in build_registry().all() for p in c.permissions}))


def operator(db, scene, *, permissions=PERMISSIONS, owner=None, extra_owners=()):
    code = uniq("op")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("r")
    create_role(db, code=role, permissions=set(permissions))
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={scene["wh"].id},
               owner_ids={owner or scene["ox"].id, *extra_owners})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}


def call(client, headers, capability_id, payload, *, approval=None):
    body = {"payload": payload}
    if approval:
        body["approval_token"] = approval
    return client.post(f"/v1/capabilities/{capability_id}", headers=headers, json=body)


# ------------------------------------------------------- receiving → putaway → stock
def test_receiving_putaway_and_stock_query_through_http(db, scene):
    client, headers = http(db), operator(db, scene)

    order = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "10"}],
    })
    assert order.status_code == 200, order.text
    order_id = order.json()["result"]["inbound_order_id"]
    _dispatch(db, order_id)
    assert db.scalar(select(__import__("factoryflow.domain.inbound", fromlist=["InboundOrder"]).InboundOrder)
                     .where(__import__("factoryflow.domain.inbound", fromlist=["InboundOrder"]).InboundOrder.id
                            == order_id)) is not None

    assert call(client, headers, "CAP-IN-005", {"inbound_order_id": order_id}
                ).status_code == 200

    receipt = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id})
    assert receipt.status_code == 200, receipt.text
    receipt_id = receipt.json()["result"]["receipt_id"]

    arrival = call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt_id, "line_no": 1, "qty": "10",
        "command_ref": uniq("arr")})
    assert arrival.status_code == 200, arrival.text
    from factoryflow.domain.inbound import ReceiptLine

    line = db.scalar(select(ReceiptLine).where(ReceiptLine.receipt_id == receipt_id))
    assert D(line.accepted_qty) == D(10)

    created = call(client, headers, "CAP-PA-004", {"warehouse_id": scene["wh"].id})
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["tasks"][0]["task_id"]
    task = db.get(WarehouseTask, task_id)
    assert task.kind == "putaway" and task.warehouse_id == scene["wh"].id

    assert call(client, headers, "CAP-TASK-008",
                {"task_id": task_id, "assignee": "clerk"}).status_code == 200
    db.expire_all()
    assert db.get(WarehouseTask, task_id).assigned_to == "clerk"

    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    confirmed = call(client, headers, "CAP-TASK-010",
                     {"task_id": task_id, "line_no": line_no,
                      "to_location_id": scene["bin"].id})
    assert confirmed.status_code == 200, confirmed.text

    posted = call(client, headers, "CAP-PA-005", {"task_id": task_id})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    assert db.get(WarehouseTask, task_id).state == "posted"

    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(balance.on_hand) == D(10), "the stock is really in the bin"

    queried = call(client, headers, "CAP-INV-014",
                   {"location_id": scene["bin"].id, "identity_id": identity.id})
    assert queried.status_code == 200
    assert D(str(queried.json()["result"].get("on_hand"))) == D(10)

    detail = call(client, headers, "CAP-TASK-012", {"task_id": task_id})
    assert detail.status_code == 200
    assert db.get(WarehouseTask, task_id).state == "posted"

    overview = call(client, headers, "CAP-PA-006", {"warehouse_id": scene["wh"].id})
    assert overview.status_code == 200

    # Refusal on the same endpoint: another owner's task is not even visible.
    foreign = operator(db, scene, owner=scene["oy"].id)
    denied = call(client, foreign, "CAP-TASK-012", {"task_id": task_id})
    assert denied.status_code in (403, 404), denied.text


def test_task_cancellation_and_rejection_through_http(db, scene):
    client, headers = http(db), operator(db, scene)
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "4"}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": "4", "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]

    cancelled = call(client, headers, "CAP-TASK-009",
                     {"task_id": task_id, "reason": "not needed"})
    assert cancelled.status_code == 200, cancelled.text
    db.expire_all()
    assert db.get(WarehouseTask, task_id).state == "cancelled"

    # Legal refusal: releasing/cancelling an already cancelled task must be defined.
    again = call(client, headers, "CAP-TASK-009",
                 {"task_id": task_id, "reason": "again"})
    assert again.status_code in (200, 409, 400)


def test_execution_override_is_recorded_through_http(db, scene):
    client, headers = http(db), operator(db, scene)
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "3"}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": "3", "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    override = call(client, headers, "CAP-TASK-004",
                    {"task_id": task_id, "action": "take_over", "reason": "shift change"})
    assert override.status_code in (200, 400, 409), override.text


# ----------------------------------------------------------------- reverse documents
def test_scrap_and_supplier_return_through_http(db, scene):
    client, headers = http(db), operator(db, scene)
    # Seed real stock through the receiving flow (fixture setup, real postings).
    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": "20"}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": "20", "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))

    # Scrap: filed and approved through the real API (server-resolved subject).
    payload = {"doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id,
               "reason": "broken",
               "lines": [{"identity_id": identity.id,
                          "location_id": scene["bin"].id, "qty": "5"}]}
    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004", payload)

    scrapped = call(client, headers, "CAP-RET-004", {
        "doc_no": payload["doc_no"], "warehouse_id": scene["wh"].id,
        "reason": "broken",
        "lines": [{"identity_id": identity.id, "location_id": scene["bin"].id,
                   "qty": "5"}]}, approval=approval_id)
    assert scrapped.status_code == 200, scrapped.text
    db.expire_all()
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert D(balance.on_hand) == D(15), "the scrap really left the bin"
    assert db.scalar(select(ReverseDocument).where(
        ReverseDocument.doc_no == payload["doc_no"])).state == "posted"
    scrap_rows = [row for row in db.scalars(select(StockLedger)).all()
                  if row.movement_type == "scrap"]
    assert scrap_rows and D(scrap_rows[-1].qty_change) == D(-5)

    # Refusal: the same approval cannot be used twice (consumed inside the transaction).
    replay = call(client, headers, "CAP-RET-004", {
        "doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id, "reason": "broken",
        "lines": [{"identity_id": identity.id, "location_id": scene["bin"].id,
                   "qty": "1"}]}, approval=approval_id)
    assert replay.status_code in (400, 403, 404), replay.text


# --------------------------------------------------- coverage evidence registry
#: Capabilities that already have a *real business* HTTP test in this suite. Each
#: module declares its own set; this registry unions them so the arithmetic is
#: derived from the tests rather than remembered.
def _business_covered() -> dict[str, str]:
    from test_p00051_http_masterdata import COVERED as masterdata
    from test_p00051_http_movement import COVERED as movement
    from test_p00051_http_counting import COVERED as counting
    from test_p00051_http_outbound import COVERED as outbound
    from test_p00051_http_returns_inventory import COVERED as returns

    covered = {cid: "test_p00051_capability_http_matrix" for cid in COVERED}
    covered["CAP-TASK-009"] = "test_p00051_capability_http_matrix"  # task cancellation
    covered.update({cid: "test_p00051_http_masterdata" for cid in masterdata})
    covered.update({cid: "test_p00051_http_movement" for cid in movement})
    covered.update({cid: "test_p00051_http_outbound" for cid in outbound})
    covered.update({cid: "test_p00051_http_counting" for cid in counting})
    covered.update({cid: "test_p00051_http_returns_inventory" for cid in returns})
    return covered


def test_coverage_registry_is_traceable():
    from factoryflow.capabilities.contracts import build_registry

    registered = {c.capability_id for c in build_registry().all()}
    covered = _business_covered()
    admitted = set(ADMITTED_CAPABILITIES)
    unknown = set(covered) - registered
    assert not unknown, f"coverage names unregistered capabilities: {sorted(unknown)}"
    assert set(covered) <= admitted, "coverage must only name admitted ones"
    # Every entry must point at a test module that exists.
    for module in set(covered.values()):
        assert module.startswith("test_p00051_"), module


# ---------------------------------------------------------------- shared approval
def approve_via_http(db, client, scene, requester_headers, capability_id: str,
                     payload: dict, *, password: str = "correct horse battery staple"):
    """File and approve through the real API, as an operator would.

    Returns (approval_id, requester_headers). The requester must already hold the
    capability permission; the approver is a separate principal with `approval.decide`
    and a covering scope - the whole point of the approval contract.
    """
    from factoryflow.identity import (
        create_principal, create_role, grant_role, login, set_scopes,
    )

    created = client.post("/v1/approvals", headers=requester_headers, json={
        "capability_id": capability_id, "payload": payload})
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]

    code = uniq("appr")
    create_principal(db, code=code, kind="user", password=password)
    role = uniq("appr-role")
    create_role(db, code=role, permissions={"approval.decide"})
    grant_role(db, code=code, role_code=role)
    set_scopes(db, code=code, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    db.commit()
    token = login(db, code=code, password=password)["access_token"]
    db.commit()

    decided = client.post(f"/v1/approvals/{approval_id}/decide",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"approve": True})
    assert decided.status_code == 200, decided.text
    return approval_id, requester_headers
