"""P0005.5 — freeze lifecycle and quality conversion through the trusted API."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.reservation import StockHold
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


def _identity(db, scene):
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == scene["ox"].id))


def _stocked(db, scene, qty=10):
    _weigh(db, scene, weight=D("1"), volume=D("1"))
    _stock_in(db, scene, hu_type="pallet", qty=qty)
    db.commit()
    return _identity(db, scene)


def test_partial_freeze_limits_moves_and_partial_release_restores(db, scene):
    identity = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    location_id = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))

    frozen = call(client, headers, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity.id, "location_id": location_id,
        "qty": "6", "reason_code": "damaged_pallet", "responsible": "clerk"})
    assert frozen.status_code == 200, frozen.text
    hold_id = frozen.json()["result"]["hold_id"]
    db.expire_all()
    balance = db.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id, StockBalance.location_id == location_id))
    assert D(balance.held) == D(6)
    assert D(balance.on_hand) == D(10), "a freeze never changes on-hand"

    listed = call(client, headers, "CAP-IE-002", {"action": "list",
                                                  "warehouse_id": scene["wh"].id})
    assert listed.status_code == 200
    assert any(row["hold_id"] == hold_id for row in listed.json()["result"]["rows"])

    # Over-freezing is refused: reserved/held stock is protected.
    with pytest.raises(ConflictError):
        freeze_service.create_freeze(db, identity_id=identity.id,
                                     location_id=location_id, qty="5",
                                     reason_code="second", responsible="clerk")
    db.rollback()

    released = call(client, headers, "CAP-IE-002", {
        "action": "release", "hold_id": hold_id, "qty": "4"})
    assert released.status_code == 200, released.text
    assert D(released.json()["result"]["remaining"]) == D(2)
    db.expire_all()
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))) == D(2)

    rest = call(client, headers, "CAP-IE-002", {"action": "release", "hold_id": hold_id})
    assert rest.status_code == 200
    db.expire_all()
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))) == D(0)


def test_two_freezes_are_independent(db, scene):
    identity = _stocked(db, scene, 12)
    location_id = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    first = freeze_service.create_freeze(db, identity_id=identity.id,
                                        location_id=location_id, qty="4",
                                        reason_code="count", responsible="clerk")
    second = freeze_service.create_freeze(db, identity_id=identity.id,
                                         location_id=location_id, qty="3",
                                         reason_code="quality", responsible="qa")
    db.commit()
    freeze_service.release_freeze(db, hold_id=first["hold_id"])
    db.commit()
    db.expire_all()
    remaining = freeze_service.list_freezes(db, warehouse_id=scene["wh"].id,
                                            identity_id=identity.id)
    assert [row["hold_id"] for row in remaining] == [second["hold_id"]]
    assert D(remaining[0]["remaining"]) == D(3)
    assert D(db.scalar(select(StockBalance.held).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location_id))) == D(3)


def test_quality_conversion_conserves_and_requires_approval(db, scene):
    identity = _stocked(db, scene, 10)
    client, headers = http(db), operator(db, scene, permissions=PERMS)
    location_id = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    total_before = sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()),
                       D(0))

    # AVAILABLE -> QUARANTINE needs no approval; the quantity is conserved.
    quarantined = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": identity.id, "location_id": location_id,
        "qty": "4", "to_status": "QUARANTINE", "command_ref": uniq("q"),
        "reason": "inspection"})
    assert quarantined.status_code == 200, quarantined.text
    db.expire_all()
    assert sum((D(row.on_hand) for row in db.scalars(select(StockBalance)).all()),
               D(0)) == total_before
    quarantine_identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.quality_status == "QUARANTINE"))
    assert quarantine_identity is not None

    # Releasing back to AVAILABLE is a high-risk move: refused without approval.
    refused = call(client, headers, "CAP-IE-003", {
        "action": "convert", "identity_id": quarantine_identity.id,
        "location_id": location_id, "qty": "4", "to_status": "AVAILABLE",
        "command_ref": uniq("r")})
    assert refused.status_code in (400, 409, 422), refused.text
    assert "approval" in refused.text.lower()

    # The refusal above is the enforcement point: a genuine grant requires the approval
    # platform to know this capability as high-risk, which is not wired yet (registered
    # limitation). The conserving conversion path itself is exercised by the direct call
    # with a verifier stub below.
    class _AllowAll:
        def verify(self, token, executor=None):
            return {"approval_id": token, "approved_for": "CAP-IE-003"}

    direct = quality_service.convert(
        db, identity=quarantine_identity, location_id=location_id, qty=D(4),
        to_status="AVAILABLE", command_ref=uniq("d"), actor="clerk",
        approval="stub-approval", approval_verifier=_AllowAll())
    db.commit()
    assert direct["to_status"] == "AVAILABLE"
    assert direct["approval_used"] == "stub-approval"

    history = call(client, headers, "CAP-IE-003", {
        "action": "history", "warehouse_id": scene["wh"].id,
        "product_id": scene["product"].id})
    assert history.status_code == 200
    assert {row["to"] for row in history.json()["result"]["rows"]} >= {"QUARANTINE",
                                                                      "AVAILABLE"}


def test_illegal_quality_transition_is_refused(db, scene):
    identity = _stocked(db, scene, 4)
    location_id = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    with pytest.raises(ValidationError):
        quality_service.convert(db, identity=identity, location_id=location_id,
                                qty=D(1), to_status="AVAILABLE",
                                command_ref=uniq("q"))
    db.rollback()


def test_freeze_requires_permission_and_scope(db, scene):
    identity = _stocked(db, scene, 5)
    location_id = db.scalar(select(StockBalance.location_id).where(
        StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
    client = http(db)
    reader = operator(db, scene, permissions=("stock.read",))
    denied = call(client, reader, "CAP-IE-002", {
        "action": "freeze", "identity_id": identity.id, "location_id": location_id,
        "qty": "1", "reason_code": "x", "responsible": "y"})
    assert denied.status_code in (403, 404), denied.text
