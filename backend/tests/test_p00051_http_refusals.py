"""P0005.1 HTTP evidence — approval refusals and revocation paths (§2 items 6, 7)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from factoryflow.approvals import ApprovalRequest, decide as approval_decide
from factoryflow.approvals import request_approval
from factoryflow.domain.models import StockBalance
from factoryflow.identity import create_delegation, revoke_delegation, revoke_role

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal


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


def _approved_scrap(db, scene, identity, qty=3):
    from factoryflow.services import return_service

    doc_no = uniq("SCR")
    facts = return_service.reverse_document_facts(
        kind="scrap", warehouse_id=scene["wh"].id, receipt_id=None, source_ref=None,
        reason="broken",
        lines=[{"identity_id": identity.id, "location_id": scene["bin"].id,
                "qty": D(qty)}], session=db)
    scope = {"doc_no": doc_no, "action": "scrap", "mode": "post",
             "digest": return_service.reverse_document_digest(facts),
             "warehouse_id": scene["wh"].id}
    approval = request_approval(db, capability_id="CAP-RET-004", scope=scope,
                                requested_by="clerk", warehouse_id=scene["wh"].id,
                                owner_id=scene["ox"].id)
    db.commit()
    approval_decide(db, approval_id=approval.approval_id, approver="supervisor",
                    approve=True, approver_warehouse_ids={scene["wh"].id},
                    approver_owner_ids={scene["ox"].id})
    db.commit()
    payload = {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "broken",
               "lines": [{"identity_id": identity.id,
                          "location_id": scene["bin"].id, "qty": str(qty)}]}
    return approval.approval_id, payload


def test_expired_approval_is_refused_over_http(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _approved_scrap(db, scene, identity, 3)
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id))
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    refused = call(client, headers, "CAP-RET-004", payload, approval=approval_id)
    assert refused.status_code in (400, 409), refused.text
    db.expire_all()
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before
    # The refusal is what matters. The status transition to `expired` is written inside
    # the caller's transaction, so a rolled-back execution leaves the row as approved -
    # the same approval is still refused next time because expiry is re-checked.
    assert db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id)).status in ("approved", "expired")


def test_approval_for_other_facts_is_refused_over_http(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _approved_scrap(db, scene, identity, 3)
    # The document changes after approval: the approved facts no longer describe it.
    altered = {**payload, "lines": [{**payload["lines"][0], "qty": "6"}]}
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    refused = call(client, headers, "CAP-RET-004", altered, approval=approval_id)
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before
    assert db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id)).status == "approved"


def test_revoked_role_makes_the_old_command_unreachable(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 4)
    ref = uniq("cmd")
    ok = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                     json={"payload": {"location_id": scene["bin"].id,
                                       "identity_id": identity.id},
                           "command_ref": ref})
    assert ok.status_code == 200, ok.text
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code == 200

    from factoryflow.identity import AppPrincipal

    principal_code = db.scalar(select(AppPrincipal.code).where(
        AppPrincipal.code.like("op-%")).order_by(AppPrincipal.id.desc()))
    from factoryflow.identity import AppPrincipalRole, AppRole

    role_code = db.scalar(
        select(AppRole.code)
        .join(AppPrincipalRole, AppPrincipalRole.role_id == AppRole.id)
        .join(AppPrincipal, AppPrincipal.id == AppPrincipalRole.principal_id)
        .where(AppPrincipal.code == principal_code)
        .order_by(AppRole.id.desc()))
    revoke_role(db, code=principal_code, role_code=role_code)
    db.commit()
    # Permission revoked: the capability call is refused (404/403) even though the
    # command succeeded before.
    denied = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                         json={"payload": {"location_id": scene["bin"].id,
                                           "identity_id": identity.id}})
    assert denied.status_code in (403, 404), denied.text


def test_revoked_delegation_stops_the_agent(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 4)
    from factoryflow.identity import create_principal, login

    user_code = db.scalar(select(__import__("factoryflow.identity",
                                           fromlist=["AppPrincipal"]).AppPrincipal.code)
                          .where(__import__("factoryflow.identity",
                                            fromlist=["AppPrincipal"]).AppPrincipal.kind
                                 == "user").order_by(
                                     __import__("factoryflow.identity",
                                                fromlist=["AppPrincipal"]).AppPrincipal.id.desc()))
    agent = uniq("agent")
    create_principal(db, code=agent, kind="agent", delegator_code=user_code,
                     password="correct horse battery staple")
    from factoryflow.identity import AppRole, create_role, grant_role, set_scopes

    create_role(db, code=uniq("agent-role"), permissions={"stock.read"})
    role = db.scalar(select(AppRole.code).where(AppRole.code.like("agent-role-%")))
    grant_role(db, code=agent, role_code=role)
    set_scopes(db, code=agent, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    create_delegation(db, agent_code=agent, delegator_code=user_code, purpose="assist")
    db.commit()
    token = login(db, code=agent, password="correct horse battery staple")["access_token"]
    db.commit()
    agent_headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/capabilities", headers=agent_headers).status_code == 200

    revoke_delegation(db, agent_code=agent, delegator_code=user_code)
    db.commit()
    assert client.get("/v1/capabilities", headers=agent_headers).status_code == 401
