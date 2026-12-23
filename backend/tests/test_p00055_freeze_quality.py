"""P0005.5 checkpoint A — freeze lifecycle and quality conversions through the trusted API."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.masterdata import QualityTransition
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services import freeze_service, quality_service

from test_p00051_capability_http_matrix import (  # shared fixtures
    approve_via_http,
    call,
    http,
    operator,
    scene,  # noqa: F401  (fixture re-export)
    uniq,
)
from test_p00053_resources import _shelf, _weigh  # noqa: F401  (helpers)
from test_p00052_container_flows import _stock_in  # noqa: F401  (helper)

D = Decimal
PERMS = ("count.write", "return.quality", "stock.read")


def _stocked(db, scene, qty=10):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    _stock_in(db, scene, hu_type="pallet", qty=qty)
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    return identity, balance.location_id


def _held(db, identity_id, location_id) -> Decimal:
    return D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity_id,
        StockBalance.location_id == location_id)) or 0)


def _total_on_hand(db) -> Decimal:
    return sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()), D(0))


# ------------------------------------------------------------------ A
def test_freeze_partial_release_full_release_over_http(db, scene):
    identity, location_id = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)

    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity.id, "location_id": location_id,
        "qty": "10", "reason_code": "hold_for_inspection", "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text
    hold_id = frozen.json()["result"]["result"]["hold_id"]
    db.expire_all()
    assert _held(db, identity.id, location_id) == D(10)
    # On-hand for *this* identity is unchanged: a freeze only affects availability.
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))) == D(10)

    listed = call(client, headers, "CAP-IE-002", {"action": "list",
                                                  "warehouse_id": scene["wh"].id})
    assert listed.status_code == 200
    rows = listed.json()["result"]["rows"]
    assert [row["hold_id"] for row in rows] == [hold_id]
    assert D(rows[0]["remaining"]) == D(10)

    partial = call(client, headers, "CAP-IE-002", {
        "action": "release", "hold_id": hold_id, "qty": "4"})
    assert partial.status_code == 200, partial.text
    assert D(partial.json()["result"]["result"]["remaining"]) == D(6)
    db.expire_all()
    assert _held(db, identity.id, location_id) == D(6), "4 released, 6 still frozen"

    final = call(client, headers, "CAP-IE-002", {"action": "release",
                                                 "hold_id": hold_id})
    assert final.status_code == 200, final.text
    db.expire_all()
    assert _held(db, identity.id, location_id) == D(0)

    # Releasing an already released freeze is refused, not silently accepted.
    again = call(client, headers, "CAP-IE-002", {"action": "release",
                                                 "hold_id": hold_id})
    assert again.status_code in (400, 409, 422), again.text
    # Over-release is refused too.
    with pytest.raises((ConflictError, ValidationError)):
        freeze_service.release_freeze(db, hold_id=hold_id, qty="1")
    db.rollback()


# ------------------------------------------------------------------ B
def test_two_independent_freezes(db, scene):
    identity, location_id = _stocked(db, scene, 12)
    first = freeze_service.create_freeze(
        db, identity_id=identity.id, location_id=location_id, qty="4",
        reason_code="count_freeze", responsible="clerk")
    second = freeze_service.create_freeze(
        db, identity_id=identity.id, location_id=location_id, qty="3",
        reason_code="quality_freeze", responsible="qa")
    db.commit()
    assert _held(db, identity.id, location_id) == D(7)

    freeze_service.release_freeze(db, hold_id=first["hold_id"])
    db.commit()
    db.expire_all()
    assert _held(db, identity.id, location_id) == D(3), \
        "releasing one freeze keeps the other"
    active = freeze_service.list_freezes(db, warehouse_id=scene["wh"].id,
                                        identity_id=identity.id)
    assert [row["hold_id"] for row in active] == [second["hold_id"]]
    assert D(active[0]["remaining"]) == D(3)


# ------------------------------------------------------------------ C
def test_frozen_stock_cannot_be_moved_and_recovers_after_release(db, scene):
    identity, location_id = _stocked(db, scene, 8)
    freeze = freeze_service.create_freeze(
        db, identity_id=identity.id, location_id=location_id, qty="8",
        reason_code="investigation", responsible="clerk")
    db.commit()
    from factoryflow.services import hu_service

    hu = db.get(__import__("factoryflow.domain.hu",
                           fromlist=["HandlingUnit"]).HandlingUnit, identity.hu_id)
    target = db.scalar(select(__import__("factoryflow.domain.models",
                                          fromlist=["Location"]).Location).where(
        __import__("factoryflow.domain.models", fromlist=["Location"]).Location.id
        != location_id, __import__("factoryflow.domain.models",
                                    fromlist=["Location"]).Location.warehouse_id
        == scene["wh"].id))
    with pytest.raises(Exception) as refused:
        hu_service.move(db, hu=hu, to_location_id=target.id, command_ref=uniq("mv"))
    db.rollback()
    assert "frozen" in str(getattr(refused.value, "internal_message",
                                   refused.value)).lower()

    freeze_service.release_freeze(db, hold_id=freeze["hold_id"])
    db.commit()
    hu_service.move(db, hu=db.get(type(hu), hu.id), to_location_id=target.id,
                    command_ref=uniq("mv2"))
    db.commit()
    assert db.get(type(hu), hu.id).location_id == target.id


# ------------------------------------------------------------------ D/E
def test_quarantine_release_requires_real_approval_and_is_consumed_once(db, scene):
    identity, location_id = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    total = D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id)) or 0)

    quarantined = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "4", "to_status": "QUARANTINE", "command_ref": uniq("q"),
        "reason": "inspection"})
    assert quarantined.status_code == 200, quarantined.text
    db.expire_all()
    identity_total = sum((D(row.on_hand) for row in db.scalars(
        select(StockBalance).join(InventoryIdentity,
                                  InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.product_id == scene["product"].id)).all()), D(0))
    assert identity_total == total, "a quality conversion conserves quantity"
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert quarantine is not None and D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id)) or 0) == D(4)

    payload = {"action": "convert", "identity_id": quarantine.id,
               "location_id": location_id, "qty": "4",
               "to_status": "AVAILABLE", "command_ref": uniq("r")}
    refused = call(client, headers, "CAP-IE-003", dict(payload))
    assert refused.status_code in (400, 409, 422), refused.text

    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-IE-003",
                                      payload)
    approved = call(client, headers, "CAP-IE-003", {
        **payload, "approval_token": approval_id})

    assert approved.status_code == 200, approved.text
    db.expire_all()
    assert db.get(InventoryIdentity, quarantine.id).quality_status == "QUARANTINE"
    assert db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id)) == D(0), "the old identity is drained"

    # The same grant cannot be consumed twice.
    replay = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": quarantine.id, "location_id": location_id,
        "qty": "4", "to_status": "AVAILABLE", "command_ref": uniq("r2"),
        "approval_token": approval_id})
    assert replay.status_code in (400, 409, 422), replay.text

    history = call(client, headers, "CAP-IE-003", {
        "action": "history", "warehouse_id": scene["wh"].id,
        "product_id": scene["product"].id})
    assert history.status_code == 200
    rows = history.json()["result"]["rows"]
    assert {row["to"] for row in rows} >= {"QUARANTINE", "AVAILABLE"}
    assert all(row["approval_id"] is None or row["to"] == "AVAILABLE" for row in rows)


def test_illegal_transition_and_reserved_stock_are_refused(db, scene):
    identity, location_id = _stocked(db, scene, 4)
    with pytest.raises((ValidationError, ConflictError)):
        quality_service.convert(db, identity=identity, location_id=location_id,
                                qty=D(1), to_status="AVAILABLE",
                                command_ref=uniq("q"))
    db.rollback()

    # Reserved stock cannot be quarantined behind the order that already holds it.
    from factoryflow.services import reservation_service

    reservation_service.create_reservation(
        db, order_id=None) if False else None
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))
    balance.reserved = D(2)
    db.commit()
    with pytest.raises(ConflictError):
        quality_service.convert(db, identity=identity, location_id=location_id,
                                qty=D(1), to_status="QUARANTINE",
                                command_ref=uniq("q2"))
    db.rollback()


# ------------------------------------------------------------------ F
def test_scope_and_permission_are_enforced(db, scene):
    identity, location_id = _stocked(db, scene, 5)
    client = http(db)
    reader = operator(db, scene, permissions=("stock.read",))
    denied = call(client, reader, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity.id, "location_id": location_id,
        "qty": "1", "reason_code": "x", "responsible": "y"})
    assert denied.status_code in (403, 404), denied.text

    # A different owner cannot freeze this stock.
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    stranger = operator(db, scene, permissions=PERMS, owner=other.id)
    refused = call(client, stranger, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity.id, "location_id": location_id,
        "qty": "1", "reason_code": "x", "responsible": "y"})
    assert refused.status_code in (403, 404), refused.text


# ------------------------------------------------- approvals: negative paths
def _approve(db, scene, client, headers, payload):
    approval_id, _ = approve_via_http(db, client, scene, headers, "CAP-IE-003", payload)
    return approval_id


def test_approval_is_bound_to_the_facts_it_approved(db, scene):
    identity, location_id = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "8", "to_status": "QUARANTINE", "command_ref": uniq("q")})
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    base = {"action": "convert", "identity_id": quarantine.id,
            "location_id": location_id, "to_status": "AVAILABLE",
            "command_ref": uniq("r")}

    approval = _approve(db, scene, client, headers, {**base, "qty": "3"})
    # A different quantity than the one approved is refused.
    wrong_qty = call(client, headers, "CAP-IE-003",
                     {**base, "qty": "5", "approval_token": approval})
    assert wrong_qty.status_code in (400, 409, 422), wrong_qty.text

    # Executing as another principal (the grant was issued to the requester) is refused.
    other = operator(db, scene, permissions=PERMS)
    wrong_principal = call(client, other, "CAP-IE-003",
                           {**base, "qty": "3", "approval_token": approval})
    assert wrong_principal.status_code in (400, 403, 409, 422), wrong_principal.text

    # The approved facts themselves still work.
    ok = call(client, headers, "CAP-IE-003",
              {**base, "qty": "3", "approval_token": approval})
    assert ok.status_code == 200, ok.text
    db.expire_all()
    from factoryflow.approvals import ApprovalRequest

    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval))
    assert row.status == "consumed" and row.consumed_by is not None
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id)) or 0) == D(5)


def test_failed_execution_does_not_burn_the_approval(db, scene):
    identity, location_id = _stocked(db, scene, 6)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "3", "to_status": "QUARANTINE", "command_ref": uniq("q")})
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    payload = {"action": "convert", "identity_id": quarantine.id,
               "location_id": location_id, "qty": "3", "to_status": "AVAILABLE",
               "command_ref": uniq("r")}
    approval = _approve(db, scene, client, headers, payload)

    # Freeze the quarantine stock: the conversion must fail, and the approval must survive.
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == quarantine.id,
        StockBalance.location_id == location_id))
    balance.held = D(3)
    db.commit()
    failed = call(client, headers, "CAP-IE-003", {**payload, "approval_token": approval})
    assert failed.status_code in (409, 422), failed.text
    db.expire_all()
    from factoryflow.approvals import ApprovalRequest

    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == approval))
    assert row.status == "approved", "a failed execution must not consume the approval"
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id)) or 0) == D(3)

    # After releasing the freeze the same approval works.
    held_row = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == quarantine.id,
        StockBalance.location_id == location_id))
    held_row.held = D(0)
    db.commit()
    ok = call(client, headers, "CAP-IE-003", {**payload, "approval_token": approval})
    assert ok.status_code == 200, ok.text


# ---------------------------------------------------- receipt to inspection (D)
def test_receipt_then_inspection_partial_release(db, scene):
    """Receive → putaway → inspect (quarantine) → partial release → remainder stays held."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)   # receiving needs its own permissions
    from test_p00054_acceptance import _receive_task
    from factoryflow.domain.task import TaskLine

    task_id = _receive_task(db, client, headers, scene, 12)
    assert call(client, headers, "CAP-TASK-008",
                {"task_id": task_id, "assignee": "clerk"}).status_code == 200
    line_no = db.scalar(select(TaskLine.line_no).where(TaskLine.task_id == task_id))
    confirmed = call(client, headers, "CAP-TASK-010", {
        "task_id": task_id, "line_no": line_no,
        "to_location_id": scene["bin"].id})
    assert confirmed.status_code == 200, confirmed.text
    assert call(client, headers, "CAP-PA-005",
                {"task_id": task_id}).status_code == 200
    db.expire_all()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id,
        InventoryIdentity.quality_status == "AVAILABLE"))
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == scene["bin"].id)) or 0) == D(12)

    # Inspection: the whole receipt goes on hold.
    inspected = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id,
        "location_id": scene["bin"].id, "qty": "12", "to_status": "QUARANTINE",
        "command_ref": uniq("insp"), "reason": "incoming inspection"})
    assert inspected.status_code == 200, inspected.text
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert quarantine is not None

    # Only part is released; the rest stays in inspection.
    payload = {"action": "convert", "identity_id": quarantine.id,
               "location_id": scene["bin"].id, "qty": "7", "to_status": "AVAILABLE",
               "command_ref": uniq("rel")}
    approval = _approve(db, scene, client, headers, payload)
    released = call(client, headers, "CAP-IE-003", {**payload, "approval_token": approval})
    assert released.status_code == 200, released.text
    db.expire_all()
    remaining_q = D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id,
        StockBalance.location_id == scene["bin"].id)) or 0)
    assert remaining_q == D(5), "the unapproved remainder stays quarantined"
    available = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "AVAILABLE"))
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == available.id,
        StockBalance.location_id == scene["bin"].id)) or 0) == D(7)

    # Quarantined stock is not allocatable: an outbound order cannot take it.
    from test_p00051_http_outbound import _stage as build_stage

    stage = build_stage(db, scene)
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "10"}]})
    assert order.status_code == 200, order.text
    allocated = call(client, headers, "CAP-OUT-002", {
        "order_id": order.json()["result"]["order_id"], "command_ref": uniq("a")})
    assert allocated.status_code == 200, allocated.text
    assert D(allocated.json()["result"]["short"]) >= D(3), \
        "the quarantined remainder cannot be allocated"


def test_freeze_blocks_allocation_pick_and_repack(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)
    from test_p00052_container_flows import _stock_in
    from test_p00051_http_outbound import _stage

    hu = _stock_in(db, scene, hu_type="pallet", qty=10)
    identity = db.scalar(select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id))
    freeze_service.create_freeze(db, identity_id=identity.id,
                                 location_id=hu.location_id, qty="10",
                                 reason_code="investigation", responsible="clerk")
    db.commit()

    stage = _stage(db, scene)
    order = call(client, headers, "CAP-OUT-001", {
        "order_no": uniq("OUT"), "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id, "staging_location_id": stage.id,
        "lines": [{"product_id": scene["product"].id, "qty": "4"}]})
    order_id = order.json()["result"]["order_id"]
    allocated = call(client, headers, "CAP-OUT-002", {
        "order_id": order_id, "command_ref": uniq("a")})
    assert allocated.status_code == 200, allocated.text
    assert D(allocated.json()["result"]["short"]) == D(4), \
        "fully frozen stock cannot be allocated"

    # Repacking out of the frozen pallet is refused while the freeze holds.
    from factoryflow.services import hu_service

    target = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                                  hu_type="carton", warehouse_id=scene["wh"].id)
    target.location_id = hu.location_id
    db.commit()
    with pytest.raises(Exception) as refused:
        hu_service.repack(db, from_hu=hu, to_hu=target, identity_id=identity.id,
                          qty=D(2), command_ref=uniq("rp"))
    db.rollback()
    assert "frozen" in str(getattr(refused.value, "internal_message",
                                   refused.value)).lower()


# ------------------------------------------------- point fixes (round 2)
def test_freeze_query_requires_a_concrete_owner(db, scene):
    """Two owners share the warehouse: a scope with several owners must name one."""
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    identity, location_id = _stocked(db, scene, 5)
    freeze_service.create_freeze(db, identity_id=identity.id, location_id=location_id,
                                 qty="2", reason_code="investigation",
                                 responsible="clerk")
    db.commit()
    client = http(db)
    wide = operator(db, scene, permissions=PERMS, extra_owners=(other.id,))
    ambiguous = call(client, wide, "CAP-IE-002", {"action": "list",
                                                  "warehouse_id": scene["wh"].id})
    assert ambiguous.status_code in (400, 422), ambiguous.text
    scoped = call(client, wide, "CAP-IE-002", {"action": "list",
                                               "warehouse_id": scene["wh"].id,
                                               "owner_id": scene["ox"].id})
    assert scoped.status_code == 200, scoped.text
    assert len(scoped.json()["result"]["rows"]) == 1


def test_quality_history_requires_a_concrete_owner(db, scene):
    identity, location_id = _stocked(db, scene, 4)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "2", "to_status": "QUARANTINE", "command_ref": uniq("q")})
    from factoryflow.domain.masterdata import Owner

    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    wide = operator(db, scene, permissions=PERMS, extra_owners=(other.id,))
    ambiguous = call(client, wide, "CAP-IE-003", {
        "action": "history", "warehouse_id": scene["wh"].id})
    assert ambiguous.status_code in (400, 422), ambiguous.text
    scoped = call(client, wide, "CAP-IE-003", {
        "action": "history", "warehouse_id": scene["wh"].id,
        "owner_id": scene["ox"].id})
    assert scoped.status_code == 200 and scoped.json()["result"]["rows"]


def test_generic_unfreeze_cannot_release_other_protections(db, scene):
    """A count/quality hold has its own lifecycle; the freeze endpoint must not touch it."""
    identity, location_id = _stocked(db, scene, 6)
    from factoryflow.services import reservation_service

    count_hold = reservation_service.create_hold(
        db, scope="location", scope_ref=str(location_id), qty="2", uom="EA",
        reason_code="count_freeze", responsible="counter", location_id=location_id)
    db.commit()
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    refused = call(client, headers, "CAP-IE-002", {
        "action": "release", "hold_id": count_hold.id})
    assert refused.status_code in (400, 409, 422), refused.text
    db.expire_all()
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))) == D(2), \
        "the count protection is untouched"
    reservation_service.release_hold(db, hold_id=count_hold.id)
    db.commit()


def test_range_freeze_over_hu_and_location(db, scene):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    from test_p00052_container_flows import _stock_in

    hu = _stock_in(db, scene, hu_type="pallet", qty=8)
    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "hu", "hu_id": hu.id,
        "reason_code": "hu_audit", "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text
    holds = frozen.json()["result"]["rows"]
    assert holds and sum(D(row["qty"]) for row in holds) == D(8)

    # Releasing one of the range holds leaves the rest frozen.
    partial = call(client, headers, "CAP-IE-002", {"action": "release",
                                                   "hold_id": holds[0]["hold_id"]})
    assert partial.status_code == 200, partial.text
    listed = call(client, headers, "CAP-IE-002", {"action": "list",
                                                  "warehouse_id": scene["wh"].id,
                                                  "owner_id": scene["ox"].id})
    rows = listed.json()["result"]["rows"]
    assert len(rows) == len(holds) - 1

    # A location-range freeze takes everything free there.
    location_freeze = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": hu.location_id, "reason_code": "area_audit",
        "responsible": "clerk"})
    assert location_freeze.status_code == 200, location_freeze.text


def test_quality_rules_may_narrow_but_not_widen(db, scene):
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    got = call(client, headers, "CAP-IE-003", {
        "action": "get_rules", "warehouse_id": scene["wh"].id})
    assert got.status_code == 200, got.text
    assert got.json()["result"]["approval_required"], "approval requirements stay visible"

    widened = call(client, headers, "CAP-IE-003", {
        "action": "set_rule", "warehouse_id": scene["wh"].id,
        "transitions": {"AVAILABLE": ["AVAILABLE", "AVAILABLE"]}})
    assert widened.status_code in (400, 422), widened.text

    narrowed = call(client, headers, "CAP-IE-003", {
        "action": "set_rule", "warehouse_id": scene["wh"].id,
        "transitions": {"AVAILABLE": ["QUARANTINE"]}})
    assert narrowed.status_code == 200, narrowed.text
    rules = narrowed.json()["result"]
    # HTTP/JSON 传输会把 tuple 序列化为数组；断言实际传输形态（语义不变）
    assert rules["transitions"]["AVAILABLE"] == ["QUARANTINE"]
    # Blocking sellable stock is still a high-risk move after the narrowing.
    assert ["AVAILABLE", "BLOCKED"] in rules["approval_required"]


# ------------------------------------------------- checkpoint A remainder
def test_quality_command_ref_replays_the_same_effect_over_http(db, scene):
    """One command_ref, one business effect: a real HTTP replay answers, it does not re-run."""
    identity, location_id = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    # 真实 HTTP 幂等重放由**请求信封**的 command_ref 驱动（payload 内字段只作用于业务层）
    ref = uniq("replay")
    payload = {"action": "convert", "identity_id": identity.id,
               "location_id": location_id, "qty": "4",
               "to_status": "QUARANTINE", "command_ref": ref}
    first = client.post("/v1/capabilities/CAP-IE-003", headers=headers,
                        json={"payload": payload, "command_ref": ref})
    assert first.status_code == 200, first.text
    db.expire_all()
    available_qty = D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id)) or 0)
    assert available_qty == D(6)

    replay = client.post("/v1/capabilities/CAP-IE-003", headers=headers,
                         json={"payload": dict(payload), "command_ref": ref})
    assert replay.status_code == 200, replay.text
    assert replay.json().get("replayed") is True, replay.text
    db.expire_all()
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id)) or 0) == D(6), \
        "a replay must not convert a second time"

    conflicting = client.post("/v1/capabilities/CAP-IE-003", headers=headers,
                              json={"payload": {**payload, "qty": "5"}, "command_ref": ref})
    assert conflicting.status_code == 409, conflicting.text


def test_approval_for_another_capability_is_refused(db, scene):
    """E: a *valid* approval issued for a different capability must not authorise this one."""
    identity, location_id = _stocked(db, scene, 6)
    # The requester needs the other capability's own permission to file that request.
    client, headers = http(db), operator(db, scene)
    call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "6", "to_status": "QUARANTINE", "command_ref": uniq("q")})
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    # A genuinely approved CAP-RET-004 (scrap) grant - a real approval, wrong purpose.
    scrap_payload = {"doc_no": uniq("SCR"), "warehouse_id": scene["wh"].id,
                     "reason": "wrong-purpose probe",
                     "lines": [{"identity_id": quarantine.id,
                                "location_id": location_id, "qty": "1"}]}
    foreign_grant, _ = approve_via_http(db, client, scene, headers, "CAP-RET-004",
                                        scrap_payload)
    refused = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": quarantine.id, "location_id": location_id,
        "qty": "6", "to_status": "AVAILABLE", "command_ref": uniq("r"),
        "approval_token": foreign_grant})
    assert refused.status_code in (400, 403, 409, 422), refused.text
    db.expire_all()
    assert D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id,
        StockBalance.location_id == location_id)) or 0) == D(6)
    from factoryflow.approvals import ApprovalRequest

    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == foreign_grant))
    assert row.status == "approved", "a misused grant is not consumed by the attempt"


def test_approval_for_another_subject_is_refused(db, scene):
    """An approval binds its subject: a grant for one location cannot release another's stock."""
    identity, location_id = _stocked(db, scene, 6)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "6", "to_status": "QUARANTINE", "command_ref": uniq("q")})
    db.expire_all()
    quarantine = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert quarantine is not None

    approval = _approve(db, scene, client, headers, {
        "action": "convert", "identity_id": quarantine.id, "location_id": location_id,
        "qty": "6", "to_status": "AVAILABLE", "command_ref": uniq("r")})

    # Same identity and quantity, but the grant was issued for another location.
    attempted = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": quarantine.id,
        "location_id": scene["dock"].id, "qty": "6", "to_status": "AVAILABLE",
        "command_ref": uniq("r2"), "approval_token": approval})
    # 服务端按既有映射返回 409 CONFLICT（"approval does not cover location_id"）
    assert attempted.status_code in (400, 403, 404, 409, 422), attempted.text
    assert "approval does not cover" in attempted.text, attempted.text
    db.expire_all()
    still = D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == quarantine.id,
        StockBalance.location_id == location_id)) or 0)
    assert still == D(6), "a grant for another subject must not move this stock"


def test_first_receipt_posting_lands_in_inspection(db, scene):
    """A product that requires inspection is quarantined by its first posting, not by a later fix."""
    from factoryflow.domain.models import Product

    product = db.get(Product, scene["product"].id)
    product.inspection_required = True
    db.commit()

    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene)   # receiving needs its own permissions

    order_id = _open_order(db, client, headers, scene, 5)
    receipt_id = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order_id,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    posted = call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt_id, "line_no": 1, "qty": "5",
        "command_ref": uniq("arr")})
    assert posted.status_code == 200, posted.text
    db.expire_all()
    landed = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))
    assert landed is not None and landed.quality_status == "QUARANTINE", \
        "the first posting of an inspection-required product must land in inspection"

    # An explicit AVAILABLE is refused by the policy, not silently downgraded.
    order2 = _open_order(db, client, headers, scene, 3)
    receipt2 = call(client, headers, "CAP-IN-007", {
        "receipt_no": uniq("RCV"), "inbound_order_id": order2,
        "dock_location_id": scene["dock"].id}).json()["result"]["receipt_id"]
    bypass = call(client, headers, "CAP-IN-008", {
        "receipt_id": receipt2, "line_no": 1, "qty": "3",
        "quality_status": "AVAILABLE", "command_ref": uniq("arr")})
    assert bypass.status_code in (400, 409, 422), bypass.text


def test_range_freeze_is_atomic_when_the_quantity_does_not_fit(db, scene):
    """A range freeze allocates per balance: it either takes everything asked or leaves nothing behind."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    from test_p00052_container_flows import _stock_in
    from factoryflow.domain.reservation import StockHold

    hu = _stock_in(db, scene, hu_type="pallet", qty=4)
    db.expire_all()
    # 用本用例自己创建的库存所在库位，避免选到其它用例的余额（跨作用域会 404）
    location_id = hu.location_id

    reason = uniq("atomic-audit")   # 每个用例独立 reason，避免命中其它用例的同名冻结
    ok = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": location_id, "reason_code": reason,
        "responsible": "clerk"})
    assert ok.status_code == 200, ok.text
    # Baseline *after* the legitimate freeze: the refused call must add nothing on top.
    db.expire_all()
    held_before = D(db.scalar(select(func.sum(StockBalance.held))) or 0)

    held_before = D(db.scalar(select(func.sum(StockBalance.held))) or 0)
    too_much = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": location_id, "qty": "99", "reason_code": reason,
        "responsible": "clerk"})
    assert too_much.status_code in (400, 409, 422), too_much.text
    db.expire_all()
    holds_after = db.scalars(select(StockHold).where(
        StockHold.reason_code == reason,
        StockHold.state != "released")).all()
    assert len(holds_after) == 1, "a refused range freeze must not create partial holds"
    held_after = D(db.scalar(select(func.sum(StockBalance.held))) or 0)
    assert held_after == held_before, "a refused range freeze must not leave partial holds behind"


def _open_order(db, client, headers, scene, qty) -> int:
    """Create and dispatch an inbound order, returning its id (no receipt yet)."""
    from test_p00054_ops import _dispatch

    order_id = call(client, headers, "CAP-IN-006", {
        "order_no": uniq("IN"), "owner_id": scene["ox"].id,
        "warehouse_id": scene["wh"].id,
        "lines": [{"product_id": scene["product"].id, "expected_qty": str(qty)}]}).json()[
            "result"]["inbound_order_id"]
    _dispatch(db, order_id)
    return order_id


# ---------------------------------------------- range freeze scope correctness
def test_location_freeze_does_not_touch_the_same_identity_elsewhere(db, scene):
    """A: one identity in two locations; freezing one must leave the other alone.

    Built from plain (HU-less) stock plus a conserving move, so the *same* identity really does
    carry two balance rows - not from a HU split, which would create two identities.
    """
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    from factoryflow.domain.posting import compute_payload_hash, move, post, PostingLine

    here, there = _shelf(db, scene, storage_mode="random"), _shelf(db, scene, storage_mode="random")
    db.commit()
    receipt = PostingLine(location_id=here.id, product_id=scene["product"].id,
                          qty_change=D(6), uom="EA", movement_type="receipt",
                          owner_id=scene["ox"].id, hu_id=None)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([receipt]),
         lines=[receipt])
    db.commit()
    identity_id = db.scalar(select(StockBalance.identity_id).where(
        StockBalance.location_id == here.id))
    move(db, command_ref=uniq("mv"), from_location_id=here.id, to_location_id=there.id,
         product_id=scene["product"].id, qty=D(2), uom="EA", owner_id=scene["ox"].id)
    db.commit()
    db.expire_all()

    # The premise of the counterexample, asserted before anything is frozen.
    rows = {(row.location_id): (row.identity_id, D(row.on_hand)) for row in db.scalars(
        select(StockBalance).join(InventoryIdentity,
                                  InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.product_id == scene["product"].id)).all()}
    assert rows[here.id] == (identity_id, D(4))
    assert rows[there.id] == (identity_id, D(2)), "same identity, second location"

    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": here.id, "reason_code": uniq("loc"),
        "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text
    db.expire_all()
    assert _held(db, identity_id, here.id) == D(4), "that location's stock is frozen"
    assert _held(db, identity_id, there.id) == D(0), "the same identity elsewhere is untouched"
    # On-hand is never changed by a freeze, at either location.
    assert rows_on_hand(db, identity_id, here.id) == D(4)
    assert rows_on_hand(db, identity_id, there.id) == D(2)


def _new_hu(db, scene, location):
    from factoryflow.services import hu_service

    hu = hu_service.create_hu(db, code=uniq("HU"), owner_id=scene["ox"].id,
                              hu_type="pallet", warehouse_id=scene["wh"].id)
    hu.location_id = location.id
    db.commit()
    return hu


def rows_on_hand(db, identity_id, location_id) -> Decimal:
    return D(db.scalar(select(StockBalance.on_hand).where(
        StockBalance.identity_id == identity_id,
        StockBalance.location_id == location_id)) or 0)


def test_range_freeze_refuses_a_partially_authorised_location(db, scene):
    """B: two owners share a location; a single-owner scope must refuse the whole range."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    from factoryflow.domain.masterdata import Owner
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
    from test_p00052_container_flows import _stock_in

    shared = _shelf(db, scene, storage_mode="random")
    db.commit()
    _stock_in(db, scene, hu_type="pallet", qty=3)
    other = Owner(code=uniq("OW"), name="Other")
    db.add(other)
    db.commit()
    line = PostingLine(location_id=shared.id, product_id=scene["product"].id,
                       qty_change=D(2), uom="EA", movement_type="receipt",
                       owner_id=other.id)
    post(db, command_ref=uniq("rcv"), payload_hash=compute_payload_hash([line]),
         lines=[line])
    mine = PostingLine(location_id=shared.id, product_id=scene["product"].id,
                       qty_change=D(4), uom="EA", movement_type="receipt",
                       owner_id=scene["ox"].id)
    post(db, command_ref=uniq("rcv2"), payload_hash=compute_payload_hash([mine]),
         lines=[mine])
    db.commit()

    client = http(db)
    mine_only = operator(db, scene, permissions=PERMS)
    held_before = sum((D(row.held or 0) for row in db.scalars(select(StockBalance)).all()),
                      D(0))
    refused = call(client, mine_only, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": shared.id, "reason_code": uniq("mixed"),
        "responsible": "clerk"})
    assert refused.status_code in (403, 404), refused.text
    db.expire_all()
    held_after = sum((D(row.held or 0) for row in db.scalars(select(StockBalance)).all()),
                     D(0))
    assert held_after == held_before, "a refused range freeze leaves every balance alone"
    from factoryflow.domain.reservation import StockHold as _Hold

    assert db.scalar(select(_Hold).where(
        _Hold.reason_code == "mixed")) is None

    # With both owners in scope the whole range freezes and releases together.
    both = operator(db, scene, permissions=PERMS, extra_owners=(other.id,))
    ok = call(client, both, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": shared.id, "reason_code": uniq("all"),
        "responsible": "clerk"})
    assert ok.status_code == 200, ok.text
    holds = ok.json()["result"]["rows"]
    assert sum(D(row["qty"]) for row in holds) == D(6)
    for row in holds:
        released = call(client, both, "CAP-IE-002",
                        {"action": "release", "hold_id": row["hold_id"]})
        assert released.status_code == 200, released.text


def test_hu_range_freeze_covers_nested_content_and_units(db, scene):
    """D: nested HU content is frozen; mixed units are never added together."""
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    from factoryflow.services import hu_service
    from test_p00052_container_flows import _stock_in

    parent = _stock_in(db, scene, hu_type="pallet", qty=4)
    child = _new_hu(db, scene, db.scalar(select(__import__(
        "factoryflow.domain.models", fromlist=["Location"]).Location).where(
        __import__("factoryflow.domain.models", fromlist=["Location"]).Location.id
        == parent.location_id)))
    child.hu_type = "carton"
    child.location_id = parent.location_id
    db.commit()
    _stock_in(db, scene, hu_type="carton", qty=3, hu=child)
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()

    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "hu", "hu_id": parent.id,
        "reason_code": uniq("nest"), "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text
    holds = frozen.json()["result"]["rows"]
    assert sum(D(row["qty"]) for row in holds) == D(7), "parent and nested child are covered"

    # Two units in one range: an explicit quantity is refused rather than summed.
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    mixed_location = _shelf(db, scene, storage_mode="random")
    db.commit()
    from factoryflow.domain.models import Product

    kg_product = Product(sku=uniq("SKU"), name="Liquid", uom="KG",
                         owner_id=scene["ox"].id)
    db.add(kg_product)
    db.commit()
    for product, uom, qty in ((scene["product"], "EA", 2), (kg_product, "KG", 3)):
        line = PostingLine(location_id=mixed_location.id,
                           product_id=product.id, qty_change=D(qty),
                           uom=uom, movement_type="receipt", owner_id=scene["ox"].id)
        post(db, command_ref=uniq(f"mix{uom}"), payload_hash=compute_payload_hash([line]),
             lines=[line])
    db.commit()
    refused = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": mixed_location.id, "qty": "5", "reason_code": uniq("mix"),
        "responsible": "clerk"})
    assert refused.status_code in (400, 409, 422), refused.text
    # Without an explicit quantity the range freezes per unit row.
    ok = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "location",
        "location_id": mixed_location.id, "reason_code": uniq("mix2"),
        "responsible": "clerk"})
    assert ok.status_code == 200, ok.text
    assert {row["uom"] for row in ok.json()["result"]["rows"]} == {"EA", "KG"}

    # An unpositioned HU cannot be frozen: the range would have to guess where its stock is.
    loose = _stock_in(db, scene, hu_type="carton", qty=2)
    loose.location_id = None            # deliberate inconsistency: stock booked, HU unplaced
    db.commit()
    refused_unplaced = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "freeze_scope": "hu", "hu_id": loose.id,
        "reason_code": uniq("unplaced"), "responsible": "clerk"})
    assert refused_unplaced.status_code in (400, 409, 422), refused_unplaced.text


def test_quality_commands_have_one_transition_per_posting(db, scene):
    from factoryflow.domain.masterdata import QualityTransition

    identity, location_id = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    payload = dict(action="convert", identity_id=identity.id, location_id=location_id,
                   qty="2", to_status="QUARANTINE", reason="现场复验")
    def send(ref, body):
        return client.post("/v1/capabilities/CAP-IE-003", headers=headers,
                           json={"payload": body, "command_ref": ref})

    refs = [uniq("q"), uniq("q")]
    for ref in refs:
        response = send(ref, payload)
        assert response.status_code == 200, response.text
        assert send(ref, payload).json()["result"] == response.json()["result"]
    db.expire_all()
    rows = db.scalars(select(QualityTransition).filter_by(from_identity_id=identity.id)).all()
    assert len(rows) == 2
    assert {row.command_ref for row in rows} == set(refs)
    assert db.scalar(select(StockBalance.on_hand).filter_by(
        identity_id=identity.id, location_id=location_id)) == D(6)
    # A distinct envelope cannot reuse a spent underlying posting and append more evidence.
    assert send(uniq("another"), dict(payload, command_ref=refs[0])).status_code == 409
    assert send(uniq("bad"), dict(payload, qty="1.5")).status_code == 422
    assert send(uniq("bad"), dict(payload, qty="x")).status_code == 422
    assert len(db.scalars(select(QualityTransition).filter_by(from_identity_id=identity.id)).all()) == 2
