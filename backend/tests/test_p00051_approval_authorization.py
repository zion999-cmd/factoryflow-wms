"""P0005.1 rework §1 — approval authorisation is server-side and object-bound."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import ApprovalRequest
from factoryflow.domain.models import StockBalance

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
PASSWORD = "correct horse battery staple"


def _admin(db, scene):
    """An administrator that can also approve, for the management surface."""
    from factoryflow.identity import create_principal, create_role, grant_role, login

    from factoryflow.identity import set_scopes

    code = uniq("adm")
    create_principal(db, code=code, kind="user", password=PASSWORD)
    role = uniq("admin")
    create_role(db, code=role, permissions={"admin.identity", "approval.decide"})
    grant_role(db, code=code, role_code=role)
    # An approver's own scope must cover the business scope it approves.
    set_scopes(db, code=code, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    db.commit()
    token = login(db, code=code, password=PASSWORD)["access_token"]
    db.commit()
    return {"Authorization": f"Bearer {token}"}, code


def _stocked(db, client, headers, scene, qty=10):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine

    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": str(qty)}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    call(client, headers, "CAP-IN-008", {"receipt_id": receipt_id, "line_no": 1,
                                         "qty": str(qty), "command_ref": uniq("arr")})
    task_id = call(client, headers, "CAP-PA-004",
                   {"warehouse_id": scene["wh"].id}).json()["result"]["tasks"][0]["task_id"]
    call(client, headers, "CAP-TASK-008", {"task_id": task_id, "assignee": "clerk"})
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    call(client, headers, "CAP-TASK-010", {"task_id": task_id, "line_no": line_no,
                                           "to_location_id": scene["bin"].id})
    call(client, headers, "CAP-PA-005", {"task_id": task_id})
    db.expire_all()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id))


def _scrap_payload(scene, identity, qty=3):
    return {"doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id, "reason": "broken",
            "lines": [{"identity_id": identity.id,
                       "location_id": scene["bin"].id, "qty": str(qty)}]}


def test_requester_must_hold_the_capability_permission(db, scene):
    client = http(db)
    worker = operator(db, scene)                     # full business permissions
    identity = _stocked(db, client, worker, scene, 4)
    stranger = operator(db, scene, permissions=("stock.read",))
    requested = client.post("/v1/approvals", headers=stranger, json={
        "capability_id": "CAP-RET-004", "payload": _scrap_payload(scene, identity)})
    # 404 keeps "no permission" and "not exists" indistinguishable.
    assert requested.status_code == 404, requested.text


def test_approver_must_hold_the_approval_permission(db, scene):
    client = http(db)
    requester = operator(db, scene)
    identity = _stocked(db, client, requester, scene, 4)
    created = client.post("/v1/approvals", headers=requester, json={
        "capability_id": "CAP-RET-004", "payload": _scrap_payload(scene, identity)})
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]

    # A principal with the business permission but no approval authority cannot decide.
    business_only = operator(db, scene, permissions=("return.scrap",))
    refused = client.post(f"/v1/approvals/{approval_id}/decide",
                          headers=business_only, json={"approve": True})
    assert refused.status_code == 403, refused.text
    db.expire_all()
    assert db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id)).status == "requested"


def test_client_scope_cannot_be_used_as_authority(db, scene):
    client = http(db)
    requester = operator(db, scene)
    identity = _stocked(db, client, requester, scene, 4)
    payload = _scrap_payload(scene, identity)
    # Claiming a scope (even a narrow, truthful one) is refused: the server resolves it.
    claimed = client.post("/v1/approvals", headers=requester, json={
        "capability_id": "CAP-RET-004", "payload": payload,
        "scope": {"doc_no": payload["doc_no"]}})
    assert claimed.status_code == 422, claimed.text
    # And a request without the business payload cannot bind a subject.
    empty = client.post("/v1/approvals", headers=requester,
                        json={"capability_id": "CAP-RET-004"})
    assert empty.status_code == 422, empty.text


def test_approval_is_bound_to_the_executor(db, scene):
    client = http(db)
    _admin_headers, admin_code = _admin(db, scene)
    requester = operator(db, scene)
    identity = _stocked(db, client, requester, scene, 10)
    payload = _scrap_payload(scene, identity)
    created = client.post("/v1/approvals", headers=requester, json={
        "capability_id": "CAP-RET-004", "payload": payload})
    acceptance = created.json()
    assert acceptance["approved_for"] is not None

    decided = client.post(f"/v1/approvals/{acceptance['approval_id']}/decide",
                          headers=_admin_headers, json={"approve": True})
    assert decided.status_code == 200, decided.text

    # Another principal presenting the grant is refused and consumes nothing.
    other = operator(db, scene)
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    denied = call(client, other, "CAP-RET-004", payload,
                  approval=acceptance["approval_id"])
    assert denied.status_code in (400, 403, 404), denied.text
    db.expire_all()
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before
    assert db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == acceptance["approval_id"])).status == "approved"


def test_other_principal_cannot_read_or_revoke_the_approval(db, scene):
    client = http(db)
    requester = operator(db, scene)
    identity = _stocked(db, client, requester, scene, 4)
    created = client.post("/v1/approvals", headers=requester, json={
        "capability_id": "CAP-RET-004", "payload": _scrap_payload(scene, identity)})
    approval_id = created.json()["approval_id"]

    # 注册表包含业务审批后，全能力人员也有强制审批待办权。显式保持无签核权的同域经办人。
    from test_p00051_capability_http_matrix import PERMISSIONS

    stranger = operator(db, scene, permissions=set(PERMISSIONS) - {"approval.decide"})
    assert client.get(f"/v1/approvals/{approval_id}",
                      headers=stranger).status_code == 404
    assert client.post(f"/v1/approvals/{approval_id}/revoke",
                       headers=stranger).status_code in (403, 404)
    approver = operator(db, scene, permissions={"approval.read", "approval.decide"})
    assert client.get(f"/v1/approvals/{approval_id}", headers=approver).status_code == 200
    listing = client.get("/v1/approvals?view=pending&limit=1", headers=approver)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1 and listing.json()["approvals"][0]["approval_id"] == approval_id
    # The requester can still see its own request.
    assert client.get(f"/v1/approvals/{approval_id}",
                      headers=requester).status_code == 200


def test_expired_approval_is_reported_as_not_executable(db, scene):
    from datetime import datetime, timedelta, timezone

    client = http(db)
    _admin_headers, _code = _admin(db, scene)
    requester = operator(db, scene)
    identity = _stocked(db, client, requester, scene, 4)
    created = client.post("/v1/approvals", headers=requester, json={
        "capability_id": "CAP-RET-004", "payload": _scrap_payload(scene, identity)})
    approval_id = created.json()["approval_id"]
    client.post(f"/v1/approvals/{approval_id}/decide", headers=_admin_headers,
                json={"approve": True})
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id))
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    described = client.get(f"/v1/approvals/{approval_id}", headers=requester)
    assert described.status_code == 200
    assert described.json()["status"] == "expired"
    assert described.json()["executable"] is False
