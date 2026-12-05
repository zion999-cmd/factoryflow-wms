"""P0005.1 third review — the four targeted gaps, each with its own evidence."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from factoryflow.approvals import ApprovalRequest
from factoryflow.config import settings
from factoryflow.domain.models import StockBalance
from factoryflow.identity import (
    AppPrincipal,
    create_delegation,
    create_principal,
    create_role,
    grant_role,
    login,
    revoke_delegation,
    set_scopes,
)

from test_p00051_capability_http_matrix import (  # shared fixtures
    _dispatch,
    approve_via_http,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)

D = Decimal
PASSWORD = "correct horse battery staple"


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


def _scrap_payload(scene, identity, qty=2):
    return {"doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id, "reason": "broken",
            "lines": [{"identity_id": identity.id,
                       "location_id": scene["bin"].id, "qty": str(qty)}]}


# ------------------------------- A. claim window: B commits before A claims ----------
def test_claim_window_replays_instead_of_executing(db, scene):
    """A finds the command already committed by B and must not run the handler again."""
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    payload = _scrap_payload(scene, identity, 2)
    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004", payload)
    ref = uniq("cmd")
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))

    # B: a complete execution under the same reference, committed first.
    first = client.post("/v1/capabilities/CAP-RET-004", headers=headers,
                        json={"payload": payload, "approval_token": approval_id,
                              "command_ref": ref})
    assert first.status_code == 200, first.text

    # A: same reference and payload. It must be answered as a replay, so the handler
    # never runs a second time - and the stock reflects exactly one scrap.
    second = client.post("/v1/capabilities/CAP-RET-004", headers=headers,
                         json={"payload": payload, "approval_token": approval_id,
                               "command_ref": ref})
    assert second.status_code == 200, second.text
    assert second.json()["replayed"] is True
    assert second.json()["result"] == first.json()["result"]
    db.expire_all()
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before - D(2)


# ------------------------------- B. delegation identity, not the delegator string ----
def _delegated_agent(db, scene, *, user_code: str, permissions=("stock.read",)):
    agent = uniq("agent")
    create_principal(db, code=agent, kind="agent", delegator_code=user_code,
                     password=PASSWORD)
    role = uniq("agent-role")
    create_role(db, code=role, permissions=set(permissions))
    grant_role(db, code=agent, role_code=role)
    set_scopes(db, code=agent, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    create_delegation(db, agent_code=agent, delegator_code=user_code, purpose="assist")
    db.commit()
    token = login(db, code=agent, password=PASSWORD)["access_token"]
    db.commit()
    return agent, {"Authorization": f"Bearer {token}"}


def test_two_agents_of_the_same_user_cannot_approve_each_other(db, scene):
    """Separation of duties compares the human behind the agent."""
    client = http(db)
    identity = _stocked(db, client, operator(db, scene), scene, 6)

    human = uniq("human")
    create_principal(db, code=human, kind="user", password=PASSWORD)
    role = uniq("human-role")
    create_role(db, code=role, permissions={"return.scrap", "approval.decide"})
    grant_role(db, code=human, role_code=role)
    set_scopes(db, code=human, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    db.commit()

    _agent_a, headers_a = _delegated_agent(db, scene, user_code=human,
                                           permissions=("return.scrap", "approval.decide"))
    _agent_b, headers_b = _delegated_agent(db, scene, user_code=human,
                                           permissions=("return.scrap", "approval.decide"))

    created = client.post("/v1/approvals", headers=headers_a, json={
        "capability_id": "CAP-RET-004", "payload": _scrap_payload(scene, identity)})
    assert created.status_code == 200, created.text
    approval_id = created.json()["approval_id"]
    # The agent filed it for the human; the human's other agent cannot approve it.
    refused = client.post(f"/v1/approvals/{approval_id}/decide", headers=headers_b,
                          json={"approve": True})
    assert refused.status_code == 403, refused.text


def test_command_history_does_not_survive_a_changed_delegation(db, scene):
    client = http(db)
    identity = _stocked(db, client, operator(db, scene), scene, 4)
    human = uniq("human")
    create_principal(db, code=human, kind="user", password=PASSWORD)
    role = uniq("human-role")
    create_role(db, code=role, permissions={"stock.read"})
    grant_role(db, code=human, role_code=role)
    set_scopes(db, code=human, warehouse_ids={scene["wh"].id},
               owner_ids={scene["ox"].id})
    db.commit()
    agent, headers = _delegated_agent(db, scene, user_code=human,
                                      permissions=("stock.read",))

    ref = uniq("cmd")
    ok = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                     json={"payload": {"location_id": scene["bin"].id,
                                       "identity_id": identity.id},
                           "command_ref": ref})
    assert ok.status_code == 200, ok.text
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code == 200

    # The delegation is replaced by a different row: the old history is not inherited.
    revoke_delegation(db, agent_code=agent, delegator_code=human)
    db.commit()
    create_delegation(db, agent_code=agent, delegator_code=human, purpose="re-issued")
    db.commit()
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code in (401, 403, 404)


# ------------------------------- C. consumption conditions --------------------------
def test_consumption_requires_the_bound_executor_and_a_live_approval(db, scene):
    from factoryflow.approvals import DatabaseApprovalVerifier
    from factoryflow.capabilities.approval import ApprovalError

    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 6)
    approval_id, payload = _scrap_payload(scene, identity), None
    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004",
                                      approval_id)
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id))
    grant = DatabaseApprovalVerifier(db).verify(approval_id)

    # No executor: refused.
    with pytest_raises(ApprovalError):
        DatabaseApprovalVerifier(db).consume(grant)
    # Wrong executor: refused by the conditional UPDATE.
    with pytest_raises(ApprovalError):
        DatabaseApprovalVerifier(db).consume(grant, executor="somebody-else")
    # Expired: refused.
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    with pytest_raises(ApprovalError):
        DatabaseApprovalVerifier(db).consume(grant, executor=row.approved_for)
    db.rollback()


def pytest_raises(exc):
    import contextlib

    import pytest

    @contextlib.contextmanager
    def _ctx():
        with pytest.raises(exc):
            yield

    return _ctx()
