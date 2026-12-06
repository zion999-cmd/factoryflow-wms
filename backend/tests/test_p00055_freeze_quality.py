"""P0005.5 checkpoint A — freeze lifecycle and quality conversions through the trusted API."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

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
from test_p00053_resources import _weigh  # noqa: F401  (helper)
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
    assert _total_on_hand(db) == D(10), "a freeze never changes on-hand"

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
    total = _total_on_hand(db)

    quarantined = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "4", "to_status": "QUARANTINE", "command_ref": uniq("q"),
        "reason": "inspection"})
    assert quarantined.status_code == 200, quarantined.text
    db.expire_all()
    assert _total_on_hand(db) == total, "a quality conversion conserves quantity"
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
