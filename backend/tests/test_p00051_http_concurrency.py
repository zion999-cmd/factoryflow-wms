"""P0005.1 — HTTP concurrency and transaction safety with independent connections."""

from __future__ import annotations

import threading
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.approvals import (
    ApprovalRequest,
    DatabaseApprovalVerifier,
    decide as approval_decide,
    request_approval,
    revoke as approval_revoke,
)
from factoryflow.capabilities.approval import ApprovalToken
from factoryflow.config import settings
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.identity import DatabaseCredentialVerifier, login
from factoryflow.services import inbound_service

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
    from factoryflow.domain.task import TaskLine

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


def _scrap_setup(db, client, headers, scene, identity, qty=3):
    """An approved scrap whose subject the service will re-derive under the lock."""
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


# ------------------------------------------------------------------ concurrency
def test_same_approval_executed_concurrently_takes_effect_once(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _scrap_setup(db, client, headers, scene, identity, 3)
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))

    results: list[tuple[int, str]] = []
    lock = threading.Lock()

    def worker() -> None:
        local = TestClient(client.app, raise_server_exceptions=False)
        response = local.post("/v1/capabilities/CAP-RET-004", headers=headers,
                              json={"payload": payload, "approval_token": approval_id})
        with lock:
            results.append((response.status_code, response.text[:80]))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    codes = sorted(code for code, _ in results)
    assert codes.count(200) == 1, results
    assert codes.count(400) + codes.count(409) >= 1, results
    db.expire_all()
    after = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    assert before - after == D(3), "exactly one scrap took effect"
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id))
    assert row.status == "consumed" and row.consumed_at is not None


def test_revocation_racing_execution_is_consistent(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _scrap_setup(db, client, headers, scene, identity, 2)

    # Revoke first, then execute: the execution must be refused and stock untouched.
    approval_revoke(db, approval_id=approval_id, actor="supervisor")
    db.commit()
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))
    response = call(client, headers, "CAP-RET-004", payload, approval=approval_id)
    assert response.status_code in (400, 409), response.text
    db.expire_all()
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before


def test_same_command_concurrently_does_not_double_post(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    command_ref = uniq("cmd")
    payload = {"location_id": scene["bin"].id, "identity_id": identity.id}
    results: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        local = TestClient(client.app, raise_server_exceptions=False)
        response = local.post("/v1/capabilities/CAP-INV-014", headers=headers,
                              json={"payload": payload, "command_ref": command_ref})
        with lock:
            results.append(response.status_code)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(code in (200, 409) for code in results), results
    # One command record, and no business side effect beyond the read itself.
    from factoryflow.approvals import ApiCommand

    db.expire_all()
    rows = db.scalars(select(ApiCommand).where(
        ApiCommand.command_ref == command_ref)).all()
    assert len(rows) == 1, rows


def test_failed_execution_rolls_back_the_consumption_over_http(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _scrap_setup(db, client, headers, scene, identity, 30)
    before = db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))

    # The document asks for more than exists: the execution must fail *and* leave the
    # approval usable (consumption rides the business transaction).
    refused = call(client, headers, "CAP-RET-004", payload, approval=approval_id)
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval_id))
    assert row.status == "approved", "a failed execution must not consume the approval"
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id)) == before


def test_revoked_session_cannot_read_its_old_command_result(db, scene):
    client, headers = http(db), operator(db, scene)
    identity = _stocked(db, client, headers, scene, 4)
    ref = uniq("cmd")
    ok = call(client, headers, "CAP-INV-014",
              {"location_id": scene["bin"].id, "identity_id": identity.id})
    recorded = client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                           json={"payload": {"location_id": scene["bin"].id,
                                             "identity_id": identity.id},
                                 "command_ref": ref})
    assert recorded.status_code == 200
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code == 200

    # Revoke this very session through the API, then the old result is unreachable.
    assert client.post("/v1/auth/logout", headers=headers).status_code == 200
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code == 401
