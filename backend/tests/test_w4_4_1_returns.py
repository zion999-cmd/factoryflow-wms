"""RP-01 W4-4.1 F04/F05 — return receipt and quarantine release authorisation.

Real PostgreSQL, controlled test admission, facts compared field by field.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.returns import ReturnOrder, ReturnReceipt
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
PAIR = ("CAP-RET-003", "CAP-RET-005")


@pytest.fixture()
def world(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    box = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        box[wh.id] = dict(
            zone=zone,
            bin=Location(warehouse_id=wh.id, code=f"B{wh.id}", name="Bin", kind="bulk",
                         zone_id=zone.id, pick_sequence=1),
            dock=Location(warehouse_id=wh.id, code=f"D{wh.id}", name="Dock", kind="dock",
                          zone_id=zone.id, pick_sequence=2),
        )
        db.add_all(list(box[wh.id].values()))
        db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA")
    db.add(product)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=ox, oy=oy, product=product, box=box)


def _client(db, world, *, warehouses=None, owners=None,
            permissions=("return.write", "return.receive", "return.quality")):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses or {world["wh_a"].id}),
            owner_ids=set(owners or {world["ox"].id}),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    from factoryflow.domain.reservation import StockHold, StockHoldAllocation
    from factoryflow.domain.returns import ReturnLine

    return dict(
        receipts=[(r.id, r.return_order_id, r.warehouse_id, r.location_id, r.state)
                  for r in db.execute(select(ReturnReceipt).order_by(ReturnReceipt.id)).scalars()],
        return_lines=[(ln.id, ln.order_id, ln.line_no, str(ln.expected_qty),
                       str(ln.received_qty), ln.state)
                      for ln in db.execute(select(ReturnLine).order_by(ReturnLine.id)).scalars()],
        identities=[(i.id, i.owner_id, i.product_id, i.quality_status, i.lot_id, i.hu_id)
                    for i in db.execute(select(InventoryIdentity).order_by(InventoryIdentity.id)).scalars()],
        ledger=[(row.id, row.identity_id, row.location_id, str(row.qty_change),
                 row.movement_type)
                for row in db.execute(select(StockLedger).order_by(StockLedger.id)).scalars()],
        balances=[
            (row.location_id, row.identity_id, str(row.on_hand), str(row.reserved),
             str(row.held))
            for row in db.execute(
                select(StockBalance).order_by(StockBalance.location_id,
                                              StockBalance.identity_id)
            ).scalars()
        ],
        holds=[(h.id, h.state, h.location_id, h.identity_id, h.count_scope_id,
                str(h.qty), h.reason_code)
               for h in db.execute(select(StockHold).order_by(StockHold.id)).scalars()],
        hold_slices=[(sl.id, sl.hold_id, sl.location_id, sl.identity_id, str(sl.qty))
                     for sl in db.execute(
                         select(StockHoldAllocation).order_by(StockHoldAllocation.id)
                     ).scalars()],
        orders=[
            (o.id, o.state) for o in db.execute(select(ReturnOrder).order_by(ReturnOrder.id)).scalars()
        ],
    )


class SimpleRow:
    def __init__(self, balance, quality):
        self.location_id = balance.location_id
        self.identity_id = balance.identity_id
        self.quality_status = quality
        self.on_hand = balance.on_hand


def _return_order(db, world, *, owner, warehouse=None, linked=True):
    if linked:
        return _return_for_shipment(db, world, owner=owner,
            facts=_shipped_facts(db, world, owner=owner, qty=D(5)), qty=D(5))
    from factoryflow.services import return_service

    wh = warehouse or world["wh_a"]
    order = return_service.create_return_order(
        db, order_no=f"RT-{uuid4().hex[:6]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )
    db.commit()
    return order


def test_f04_legal_receipt_enters_quarantine(db, world):
    order = _return_order(db, world, owner=world["ox"])
    client = _client(db, world)
    result = client.invoke("CAP-RET-003", {
        "return_order_id": order.id,
        "receipt_no": f"RR-{uuid4().hex[:6]}",
        "location_id": world["box"][world["wh_a"].id]["dock"].id,
        "lines": [{"line_no": 1, "qty": "5"}],
    })
    db.commit()
    quarantined = db.execute(
        select(func.count()).select_from(InventoryIdentity).where(
            InventoryIdentity.quality_status == "QUARANTINE",
            InventoryIdentity.owner_id == world["ox"].id,
        )
    ).scalar_one()
    assert quarantined >= 1, "returned goods are stocked into quarantine"
    assert result is not None


def test_f04_return_order_without_shipment_still_legal(db, world):
    from factoryflow.services.return_service import ReturnError
    order = _return_order(db, world, owner=world["ox"], linked=False)
    assert order.shipment_id is None
    # 0067 preserves unlinked registration, but it is no longer receipt authority.
    with pytest.raises(ReturnError, match="发运行"):
        _client(db, world).invoke("CAP-RET-003", _receipt_args(world, order, "RR-"+uuid4().hex))
    db.rollback()
    assert not db.scalar(select(ReturnReceipt.id).where(ReturnReceipt.return_order_id == order.id))
    db.commit()


def test_f04_other_owner_order_is_refused(db, world):
    order = _return_order(db, world, owner=world["oy"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke("CAP-RET-003", {
            "return_order_id": order.id,
            "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_a"].id]["dock"].id,
            "lines": [{"line_no": 1, "qty": "2"}],
        })
    assert _facts(db) == before, "no receipt, no identity, no ledger"


def test_f04_location_of_another_warehouse_is_refused(db, world):
    order = _return_order(db, world, owner=world["ox"])
    before = _facts(db)
    # The service's own location/warehouse rule refuses this; both layers protect it.
    with pytest.raises(Exception):
        _client(db, world).invoke("CAP-RET-003", {
            "return_order_id": order.id,
            "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_b"].id]["dock"].id,
            "lines": [{"line_no": 1, "qty": "2"}],
        })
    assert _facts(db) == before


def test_f04_line_of_another_order_is_refused(db, world):
    order = _return_order(db, world, owner=world["ox"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-RET-003", {
            "return_order_id": order.id,
            "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_a"].id]["dock"].id,
            "lines": [{"line_no": 99, "qty": "1"}],
        })
    assert _facts(db) == before


def _quarantine_identity(db, world, *, owner, qty=D(5)):
    lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                         product_id=world["product"].id, qty_change=qty, uom="EA",
                         movement_type="receipt", owner_id=owner.id,
                         quality_status="QUARANTINE")]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return db.execute(
        select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == owner.id,
            InventoryIdentity.quality_status == "QUARANTINE",
        )
    ).scalars().first()


def test_f05_legal_release_changes_only_the_quality_status(db, world):
    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    before = db.get(InventoryIdentity, identity_id)
    before_owner, before_product, before_lot = before.owner_id, before.product_id, before.lot_id
    client = _client(db, world)
    result = client.invoke("CAP-RET-005", {
        "location_id": world["box"][world["wh_a"].id]["bin"].id,
        "identity_id": identity_id, "qty": "5",
        "command_ref": f"q-{uuid4().hex[:8]}", "approve": True,
    })
    db.commit()
    after = db.get(InventoryIdentity, identity_id)
    assert after.quality_status == "QUARANTINE", "the source identity keeps its history"
    # The returned target identity is what the transition actually created.
    target_id = result["to_identity_id"]
    assert result["from_identity_id"] == identity_id
    assert result["quality_status"] == "AVAILABLE"
    assert D(result["qty"]) == D(5)
    target = db.get(InventoryIdentity, target_id)
    assert target.quality_status == "AVAILABLE"
    assert (target.owner_id, target.product_id, target.lot_id, target.hu_id, target.uom) == (
        before.owner_id, before.product_id, before.lot_id, before.hu_id, before.uom
    ), "owner, product, lot, HU and unit are inherited"

    def _at_location(identity):
        row = db.execute(
            select(StockBalance).where(
                StockBalance.location_id == world["box"][world["wh_a"].id]["bin"].id,
                StockBalance.identity_id == identity,
            )
        ).scalars().first()
        return D(row.on_hand) if row else D(0)

    assert _at_location(identity_id) == D(0), "the source balance drops to zero"
    assert _at_location(target_id) == D(5), "the target balance receives the quantity"


def test_f05_quality_rejection_goes_to_blocked(db, world):
    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    _client(db, world).invoke("CAP-RET-005", {
        "location_id": world["box"][world["wh_a"].id]["bin"].id,
        "identity_id": identity_id, "qty": "5",
        "command_ref": f"q-{uuid4().hex[:8]}", "approve": False,
    })
    db.commit()
    blocked = db.execute(
        select(func.count()).select_from(InventoryIdentity).where(
            InventoryIdentity.quality_status == "BLOCKED",
            InventoryIdentity.owner_id == world["ox"].id,
        )
    ).scalar_one()
    assert blocked >= 1


def test_f05_other_owner_identity_is_refused(db, world):
    identity_id = _quarantine_identity(db, world, owner=world["oy"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke("CAP-RET-005", {
            "location_id": world["box"][world["wh_a"].id]["bin"].id,
            "identity_id": identity_id, "qty": "1",
            "command_ref": f"q-{uuid4().hex[:8]}",
        })
    assert _facts(db) == before


def test_f05_location_of_another_warehouse_is_refused(db, world):
    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_b"].id}).invoke("CAP-RET-005", {
            "location_id": world["box"][world["wh_a"].id]["bin"].id,
            "identity_id": identity_id, "qty": "1",
            "command_ref": f"q-{uuid4().hex[:8]}",
        })
    assert _facts(db) == before


def test_f05_hu_of_another_owner_is_refused(db, world):
    hu = HandlingUnit(code=f"HU{uuid4().hex[:8]}", owner_id=world["oy"].id,
                     warehouse_id=world["wh_a"].id, hu_type="pallet", status="open")
    db.add(hu)
    db.flush()
    lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                         product_id=world["product"].id, qty_change=D(3), uom="EA",
                         movement_type="receipt", owner_id=world["ox"].id, hu_id=hu.id,
                         quality_status="QUARANTINE")]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    identity_id = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.hu_id == hu.id)
    ).scalars().first()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-RET-005", {
                "location_id": world["box"][world["wh_a"].id]["bin"].id,
                "identity_id": identity_id, "qty": "1",
                "command_ref": f"q-{uuid4().hex[:8]}",
            }
        )
    assert _facts(db) == before


def test_f05_non_quarantine_identity_is_refused(db, world):
    lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                         product_id=world["product"].id, qty_change=D(4), uom="EA",
                         movement_type="receipt", owner_id=world["ox"].id)]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    identity_id = db.execute(
        select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == world["ox"].id,
            InventoryIdentity.quality_status == "AVAILABLE",
        )
    ).scalars().first()
    before = _facts(db)
    with pytest.raises(Exception):
        _client(db, world).invoke("CAP-RET-005", {
            "location_id": world["box"][world["wh_a"].id]["bin"].id,
            "identity_id": identity_id, "qty": "1",
            "command_ref": f"q-{uuid4().hex[:8]}",
        })
    assert _facts(db) == before


def test_pair_is_formally_admitted(db, world):
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in PAIR:
        assert capability_id in ADMITTED_CAPABILITIES


# ============ W4-4.1 final: idempotent replay and lock-time re-judging ======
def _receipt_args(world, order, receipt_no, qty="3"):
    return {
        "return_order_id": order.id,
        "receipt_no": receipt_no,
        "location_id": world["box"][world["wh_a"].id]["dock"].id,
        "lines": [{"line_no": 1, "qty": qty}],
    }


def test_f04_idempotent_replay_of_a_receipt(db, world):
    order = _return_order(db, world, owner=world["ox"])
    client = _client(db, world)
    receipt_no = f"RR-{uuid4().hex[:6]}"
    first = client.invoke("CAP-RET-003", _receipt_args(world, order, receipt_no))
    db.commit()
    before = _facts(db)
    replay = client.invoke("CAP-RET-003", _receipt_args(world, order, receipt_no))
    db.commit()
    assert replay["receipt_id"] == first["receipt_id"] and replay["replayed"] is True
    assert _facts(db) == before, "a replay posts nothing again"


def test_f04_replay_from_an_outsider_is_refused(db, world):
    from factoryflow.security import ScopeViolation

    order = _return_order(db, world, owner=world["ox"])
    client = _client(db, world)
    receipt_no = f"RR-{uuid4().hex[:6]}"
    client.invoke("CAP-RET-003", _receipt_args(world, order, receipt_no))
    db.commit()
    before = _facts(db)
    outsider = _client(db, world, owners={world["oy"].id})
    with pytest.raises(ScopeViolation):
        outsider.invoke("CAP-RET-003", _receipt_args(world, order, receipt_no))
    assert _facts(db) == before


def test_f05_freeze_appearing_while_waiting_stops_the_transition(db, world, monkeypatch):
    import factoryflow.services.return_service as rs
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from factoryflow.config import settings
    from factoryflow.domain.reservation import StockHold

    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    engine = create_engine(settings.database_url)
    real = rs.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = sessionmaker(bind=engine)()
            try:
                from factoryflow.domain.models import StockBalance

                row = other.execute(
                    select(StockBalance).where(StockBalance.identity_id == identity_id)
                ).scalars().first()
                row.held = D(1)  # a freeze appears while we wait
                other.commit()
            finally:
                other.close()
            snap = sessionmaker(bind=engine)()
            try:
                state["snapshot"] = _facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(rs, "acquire_scope_lock", hook)
    with pytest.raises(rs.ReturnError, match="held or reserved"):
        _client(db, world).invoke("CAP-RET-005", {
            "location_id": world["box"][world["wh_a"].id]["bin"].id,
            "identity_id": identity_id, "qty": "5",
            "command_ref": f"q-{uuid4().hex[:8]}",
        })
    db.rollback()
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert _facts(db) == state["snapshot"], "the refused call wrote nothing"


def test_f05_quantity_dropping_while_waiting_stops_the_transition(db, world, monkeypatch):
    import factoryflow.services.return_service as rs
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from factoryflow.config import settings

    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    engine = create_engine(settings.database_url)
    real = rs.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = sessionmaker(bind=engine)()
            try:
                from factoryflow.domain.models import StockBalance

                row = other.execute(
                    select(StockBalance).where(StockBalance.identity_id == identity_id)
                ).scalars().first()
                row.on_hand = D(1)  # less than the requested 5
                other.commit()
            finally:
                other.close()
            snap = sessionmaker(bind=engine)()
            try:
                state["snapshot"] = _facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(rs, "acquire_scope_lock", hook)
    with pytest.raises(rs.ReturnError, match="cannot release"):
        _client(db, world).invoke("CAP-RET-005", {
            "location_id": world["box"][world["wh_a"].id]["bin"].id,
            "identity_id": identity_id, "qty": "5",
            "command_ref": f"q-{uuid4().hex[:8]}",
        })
    db.rollback()
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert _facts(db) == state["snapshot"], "the refused call wrote nothing"


# ============ W4-4.1 final: internal calls and binding lineage ==============
def _release_internally(db, world, *, identity_id, qty="5"):
    """Call the service without a scope: the lock and the re-checks must still run."""
    from factoryflow.services import return_service

    return return_service.release_quarantine(
        db,
        location_id=world["box"][world["wh_a"].id]["bin"].id,
        identity_id=identity_id, qty=qty,
        command_ref=f"q-{uuid4().hex[:8]}",
    )


def test_f05_internal_call_without_scope_still_refuses_a_frozen_identity(db, world):
    from factoryflow.domain.models import StockBalance
    from factoryflow.services.return_service import ReturnError

    identity_id = _quarantine_identity(db, world, owner=world["ox"])
    row = db.execute(
        select(StockBalance).where(StockBalance.identity_id == identity_id)
    ).scalars().first()
    row.held = D(1)
    db.commit()
    before = _facts(db)
    with pytest.raises(ReturnError, match="held or reserved"):
        _release_internally(db, world, identity_id=identity_id)
    db.rollback()
    assert _facts(db) == before


def test_f05_internal_call_without_scope_still_refuses_insufficient_stock(db, world):
    from factoryflow.domain.models import StockBalance
    from factoryflow.services.return_service import ReturnError

    identity_id = _quarantine_identity(db, world, owner=world["ox"], qty=D(3))
    before = _facts(db)
    with pytest.raises(ReturnError, match="cannot release"):
        _release_internally(db, world, identity_id=identity_id, qty="5")
    db.rollback()
    assert _facts(db) == before


# NOTE (W4-4.1 final): the "binding of another order" reverse case is NOT covered by a
# passing test yet. Building a real shipped consignment inside this module's fixture hit
# `create_pick_task: order has nothing to pick`, i.e. the harness, not the production path.
# The lineage checks added to authorize_return_receipt_resources (binding.outbound_line_id
# → OutboundLine.order_id, allocation → same line, identity agreement, staging warehouse)
# are therefore in place in the code but not demonstrated by a passing case here. Recorded
# as an open verification gap instead of asserting something unproven.


# ======== W4-4.1 final: direct shipped facts, three listed cases ============
def _shipped_facts(db, world, *, owner, qty=D(4)):
    """Persist a shipped consignment directly (no outbound life-cycle replay).

    The target of these tests is RET-003, not the outbound module, so the rows are
    built to satisfy the real constraints and business links directly.
    """
    from factoryflow.domain.outbound import (
        OutboundAllocation,
        OutboundLine,
        OutboundOrder,
        Shipment,
        ShipmentLine,
        StagingBinding,
    )

    u = uuid4().hex[:6]
    identity_id = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
    ).scalars().first()
    if identity_id is None:
        # This fixture has no stock yet; create the identity the consignment moved.
        lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                             product_id=world["product"].id, qty_change=qty, uom="EA",
                             movement_type="receipt", owner_id=owner.id)]
        post(db, command_ref=f"rcv-{u}",
             payload_hash=compute_payload_hash(lines), lines=lines)
        db.flush()
        identity_id = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
        ).scalars().first()
    stage_zone = Zone(warehouse_id=world["wh_a"].id, code=f"SF{u}", name="Stage",
                      kind="staging")
    db.add(stage_zone)
    db.flush()
    stage = Location(warehouse_id=world["wh_a"].id, code=f"SF{u}", name="Stage",
                     kind="staging", zone_id=stage_zone.id, pick_sequence=9)
    db.add(stage)
    db.flush()

    order = OutboundOrder(order_no=f"OUT-{u}", warehouse_id=world["wh_a"].id,
                          owner_id=owner.id, state="shipped")
    db.add(order)
    db.flush()
    line = OutboundLine(order_id=order.id, line_no=1, product_id=world["product"].id,
                        qty=qty, uom="EA", state="shipped", allocated_qty=qty,
                        picked_qty=qty, shipped_qty=qty)
    db.add(line)
    db.flush()
    allocation = OutboundAllocation(
        order_line_id=line.id, identity_id=identity_id,
        location_id=world["box"][world["wh_a"].id]["bin"].id, qty=qty, uom="EA",
        state="shipped", command_ref=f"c-{u}", shipped_qty=qty, picked_qty=qty,
    )
    db.add(allocation)
    db.flush()
    binding = StagingBinding(
        outbound_line_id=line.id, allocation_id=allocation.id,
        identity_id=identity_id, staging_location_id=stage.id, qty=qty, uom="EA",
        shipped_qty=qty, state="fulfilled",
    )
    db.add(binding)
    db.flush()
    shipment = Shipment(shipment_no=f"SH-{u}", outbound_order_id=order.id,
                        warehouse_id=world["wh_a"].id, state="shipped")
    db.add(shipment)
    db.flush()
    shipment_line = ShipmentLine(shipment_id=shipment.id, line_no=1,
                                binding_id=binding.id, identity_id=identity_id,
                                qty=qty, uom="EA", state="shipped")
    db.add(shipment_line)
    db.commit()
    return dict(order=order, line=line, allocation=allocation, binding=binding,
                shipment=shipment, shipment_line=shipment_line, identity=identity_id)


def _return_for_shipment(db, world, *, owner, facts, qty=D(2), with_line=True):
    from factoryflow.domain.returns import ReturnLine, ReturnOrder

    order = ReturnOrder(order_no=f"RT-{uuid4().hex[:6]}", warehouse_id=world["wh_a"].id,
                        owner_id=owner.id, shipment_id=facts["shipment"].id,
                        state="open")
    db.add(order)
    db.flush()
    db.add(ReturnLine(order_id=order.id, line_no=1, product_id=world["product"].id,
                      shipment_line_id=facts["shipment_line"].id if with_line else None,
                      expected_qty=qty, received_qty=D(0), uom="EA", state="open"))
    db.commit()
    return order


def test_f04_legal_lineage_receipt_succeeds(db, world):
    from factoryflow.domain.returns import ReturnReceipt

    facts = _shipped_facts(db, world, owner=world["ox"])
    ret = _return_for_shipment(db, world, owner=world["ox"], facts=facts)
    client = _client(db, world)
    result = client.invoke("CAP-RET-003", {
        "return_order_id": ret.id, "receipt_no": f"RR-{uuid4().hex[:6]}",
        "location_id": world["box"][world["wh_a"].id]["dock"].id,
        "lines": [{"line_no": 1, "qty": "2"}],
    })
    db.commit()
    receipt = db.get(ReturnReceipt, result["receipt_id"])
    assert receipt is not None and receipt.return_order_id == ret.id
    quarantined = db.execute(
        select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == world["ox"].id,
            InventoryIdentity.quality_status == "QUARANTINE",
            InventoryIdentity.product_id == world["product"].id,
        )
    ).scalars().first()
    assert quarantined is not None, "the returned stock exists as a quarantine identity"
    moved = db.execute(
        select(StockLedger.qty_change, StockLedger.location_id).where(
            StockLedger.identity_id == quarantined
        )
    ).all()
    assert moved and sum(D(q) for q, _ in moved) == D(2)
    assert moved[-1][1] == world["box"][world["wh_a"].id]["dock"].id


def test_f04_binding_of_another_order_is_refused(db, world):
    facts = _shipped_facts(db, world, owner=world["ox"])
    other = _shipped_facts(db, world, owner=world["ox"])
    ret = _return_for_shipment(db, world, owner=world["ox"], facts=facts)
    facts["binding"].outbound_line_id = other["line"].id
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world).invoke("CAP-RET-003", {
            "return_order_id": ret.id, "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_a"].id]["dock"].id,
            "lines": [{"line_no": 1, "qty": "2"}],
        })
    assert "another outbound order" in refusal.value.internal_message
    assert _facts(db) == before


def test_f04_mixed_lines_reject_the_whole_receipt(db, world):
    from factoryflow.domain.returns import ReturnLine

    facts = _shipped_facts(db, world, owner=world["ox"])
    other = _shipped_facts(db, world, owner=world["ox"])
    ret = _return_for_shipment(db, world, owner=world["ox"], facts=facts)
    db.add(ReturnLine(order_id=ret.id, line_no=2, product_id=world["product"].id,
                      shipment_line_id=other["shipment_line"].id,
                      expected_qty=D(1), received_qty=D(0), uom="EA", state="open"))
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-RET-003", {
            "return_order_id": ret.id, "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_a"].id]["dock"].id,
            "lines": [{"line_no": 1, "qty": "1"}, {"line_no": 2, "qty": "1"}],
        })
    assert _facts(db) == before
    assert _facts(db)["receipts"] == before["receipts"], "no receipt was created"


# ===== W4-4.1 final: allocation HU may legitimately be empty ===============
def test_f04_hu_mismatch_between_allocation_and_binding_is_refused(db, world):
    """A real HU difference between allocation and binding is refused.

    The life-cycle chain is Identity → Allocation → TaskLine → Binding → ShipmentLine,
    so allocation and binding must carry the same HU; there is no picking re-pack step
    that would make them differ legitimately.
    """
    facts = _shipped_facts(db, world, owner=world["ox"])
    hu = HandlingUnit(code=f"HU{uuid4().hex[:8]}", owner_id=world["ox"].id,
                     warehouse_id=world["wh_a"].id, hu_type="pallet", status="open")
    db.add(hu)
    db.flush()
    # Assert the fixture really carries the difference before invoking.
    facts["binding"].hu_id = hu.id
    facts["shipment_line"].hu_id = hu.id
    facts["allocation"].hu_id = None
    db.commit()
    db.refresh(facts["allocation"])
    db.refresh(facts["binding"])
    assert facts["allocation"].hu_id is None
    assert facts["binding"].hu_id == hu.id

    ret = _return_for_shipment(db, world, owner=world["ox"], facts=facts)
    before = _facts(db)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world).invoke("CAP-RET-003", {
            "return_order_id": ret.id, "receipt_no": f"RR-{uuid4().hex[:6]}",
            "location_id": world["box"][world["wh_a"].id]["dock"].id,
            "lines": [{"line_no": 1, "qty": "1"}],
        })
    assert "HU" in refusal.value.internal_message
    assert _facts(db) == before
