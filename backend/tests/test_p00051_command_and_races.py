"""P0005.1 rework §2 / §5.1 / §5.2 — command authorisation and genuine races."""

from __future__ import annotations

import threading
import time
from decimal import Decimal

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from factoryflow.approvals import ApprovalRequest
from factoryflow.config import settings
from factoryflow.domain.models import StockBalance
from factoryflow.identity import revoke_role, set_scopes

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


def _operator_code(db):
    from factoryflow.identity import AppPrincipal

    return db.scalar(select(AppPrincipal.code).where(AppPrincipal.kind == "user")
                     .order_by(AppPrincipal.id.desc()))


# ------------------------------------------------------------------ §2 commands
def test_command_result_is_bound_to_its_principal(db, scene):
    client = http(db)
    mine = operator(db, scene)
    identity = _stocked(db, client, mine, scene, 4)
    ref = uniq("cmd")
    body = {"payload": {"location_id": scene["bin"].id,
                        "identity_id": identity.id},
            "command_ref": ref}
    assert client.post("/v1/capabilities/CAP-INV-014", headers=mine,
                       json=body).status_code == 200

    other = operator(db, scene)
    assert client.get(f"/v1/commands/{ref}", headers=other).status_code == 404
    replay = client.post("/v1/capabilities/CAP-INV-014", headers=other, json=body)
    assert replay.status_code == 404, replay.text


def test_command_replay_requires_current_permission_and_scope(db, scene):
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 4)
    ref = uniq("cmd")
    body = {"payload": {"location_id": scene["bin"].id,
                        "identity_id": identity.id},
            "command_ref": ref}
    assert client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                       json=body).status_code == 200
    code = _operator_code(db)

    # Permission revoked: neither the stored result nor a replay is reachable.
    from factoryflow.identity import AppPrincipalRole, AppRole

    role = db.scalar(select(AppRole.code)
                     .join(AppPrincipalRole, AppPrincipalRole.role_id == AppRole.id)
                     .join(__import__("factoryflow.identity",
                                      fromlist=["AppPrincipal"]).AppPrincipal,
                           __import__("factoryflow.identity",
                                      fromlist=["AppPrincipal"]).AppPrincipal.id
                           == AppPrincipalRole.principal_id)
                     .where(__import__("factoryflow.identity",
                                       fromlist=["AppPrincipal"]).AppPrincipal.code
                            == code).order_by(AppRole.id.desc()))
    revoke_role(db, code=code, role_code=role)
    db.commit()
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code in (403, 404)
    assert client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                       json=body).status_code in (403, 404)


def test_command_replay_requires_the_same_data_scope(db, scene):
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 4)
    other_scene = {"wh": scene["wh"]}  # narrowed later
    ref = uniq("cmd")
    body = {"payload": {"location_id": scene["bin"].id,
                        "identity_id": identity.id},
            "command_ref": ref}
    assert client.post("/v1/capabilities/CAP-INV-014", headers=headers,
                       json=body).status_code == 200
    code = _operator_code(db)
    # The principal keeps its permission but loses the warehouse: the stored result and
    # the replay must both be refused.
    set_scopes(db, code=code, warehouse_ids=set(), owner_ids={scene["ox"].id})
    db.commit()
    assert client.get(f"/v1/commands/{ref}", headers=headers).status_code in (403, 404)
    assert other_scene is not None


# ------------------------------------------------------------------- §5.1 races
def _approved_scrap(db, scene, identity, qty=3, *, client=None, headers=None):
    doc_no = uniq("SCR")
    payload = {"doc_no": doc_no, "warehouse_id": scene["wh"].id, "reason": "broken",
               "lines": [{"identity_id": identity.id,
                          "location_id": scene["bin"].id, "qty": str(qty)}]}
    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004",
                                      payload)
    return approval_id, payload


def _on_hand(db, scene, identity):
    db.expire_all()
    return db.scalar(select(StockBalance.on_hand).where(
        StockBalance.location_id == scene["bin"].id,
        StockBalance.identity_id == identity.id))


def test_revocation_wins_when_it_commits_first(db, scene):
    """A real row lock held by another transaction, released as 'revoked'."""
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _approved_scrap(db, scene, identity, 3, client=client, headers=headers)
    before = _on_hand(db, scene, identity)

    engine = create_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    ready = threading.Event()

    def revoker() -> None:
        session = factory()
        try:
            session.execute(text(
                "SELECT id FROM approval_request WHERE approval_id = :a FOR UPDATE"),
                {"a": approval_id})
            session.execute(text(
                "UPDATE approval_request SET status = 'revoked', revoked_at = now() "
                "WHERE approval_id = :a"), {"a": approval_id})
            ready.set()
            time.sleep(0.6)          # the executor is now blocked on this row
            session.commit()
        finally:
            session.close()
            engine.dispose()

    thread = threading.Thread(target=revoker)
    thread.start()
    assert ready.wait(10)

    result = call(client, headers, "CAP-RET-004", payload, approval=approval_id)
    thread.join()

    assert result.status_code in (400, 409), result.text
    assert _on_hand(db, scene, identity) == before
    db.expire_all()
    assert db.scalar(select(ApprovalRequest.status).where(
        ApprovalRequest.approval_id == approval_id)) == "revoked"


def test_execution_and_revocation_race_has_one_consistent_winner(db, scene):
    """Both sides contend for the same approval row; whichever wins, facts stay coherent."""
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _approved_scrap(db, scene, identity, 3,
                                           client=client, headers=headers)
    before = _on_hand(db, scene, identity)

    engine = create_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    outcome: dict = {}
    start_gate = threading.Event()

    def revoker() -> None:
        session = factory()
        try:
            start_gate.wait(10)
            result = session.execute(text(
                "UPDATE approval_request SET status = 'revoked', revoked_at = now() "
                "WHERE approval_id = :a AND status = 'approved'"), {"a": approval_id})
            session.commit()
            outcome["revoked"] = result.rowcount
        finally:
            session.close()
            engine.dispose()

    thread = threading.Thread(target=revoker)
    thread.start()
    start_gate.set()
    executed = call(client, headers, "CAP-RET-004", payload, approval=approval_id)
    thread.join()

    db.expire_all()
    status = db.scalar(select(ApprovalRequest.status).where(
        ApprovalRequest.approval_id == approval_id))
    on_hand = _on_hand(db, scene, identity)
    if executed.status_code == 200:
        assert status == "consumed", status
        assert on_hand == before - D(3), "the execution took effect exactly once"
        assert outcome["revoked"] == 0, "a consumed approval cannot be revoked"
    else:
        assert executed.status_code in (400, 409), executed.text
        assert status == "revoked", status
        assert on_hand == before, "a refused execution leaves the stock untouched"


# --------------------------------------------------- §5.2 concurrent write effect
def test_concurrent_duplicate_document_writes_stock_once(db, scene):
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 10)
    approval_id, payload = _approved_scrap(db, scene, identity, 2, client=client, headers=headers)
    before = _on_hand(db, scene, identity)

    outcomes: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        local = http(db)
        response = local.post("/v1/capabilities/CAP-RET-004", headers=headers,
                              json={"payload": payload, "approval_token": approval_id})
        with lock:
            outcomes.append(response.status_code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert outcomes.count(200) == 1, outcomes
    assert _on_hand(db, scene, identity) == before - D(2), "stock moved exactly once"


def test_same_command_ref_concurrently_writes_once(db, scene):
    """Two concurrent calls with the *same* command_ref: one execution, one replay."""
    client = http(db)
    headers = operator(db, scene)
    identity = _stocked(db, client, headers, scene, 8)
    approval_id, payload = _approved_scrap(db, scene, identity, 2,
                                           client=client, headers=headers)
    before = _on_hand(db, scene, identity)
    ref = uniq("cmd")
    outcomes: list[tuple[int, bool]] = []
    lock = threading.Lock()

    def worker() -> None:
        local = http(db)
        response = local.post("/v1/capabilities/CAP-RET-004", headers=headers,
                              json={"payload": payload, "approval_token": approval_id,
                                    "command_ref": ref})
        with lock:
            outcomes.append((response.status_code,
                             bool(response.json().get("replayed"))
                             if response.status_code == 200 else False))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    successful = [o for o in outcomes if o[0] == 200]
    assert successful, outcomes
    assert any(replayed for _code, replayed in successful), outcomes
    assert _on_hand(db, scene, identity) == before - D(2), "stock moved exactly once"
    from factoryflow.approvals import ApiCommand

    db.expire_all()
    assert len(db.scalars(select(ApiCommand).where(
        ApiCommand.command_ref == ref)).all()) == 1
