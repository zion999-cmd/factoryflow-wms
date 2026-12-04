"""RP-01 W4-1B.1 — shipment pre-validation and posting order (CAP-OUT-005).

Two warehouses, two owners, the same SKU. Each case asserts **facts** - StockLedger,
StockBalance, PostingCommand, ReservationAllocation, StagingBinding and Shipment - not
only exception types. The validation phase must finish before any posting happens.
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
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.outbound import (
    OutboundAllocation,
    OutboundLine,
    OutboundOrder,
    Shipment,
    ShipmentLine,
    StagingBinding,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.security import ScopeViolation
from factoryflow.services import outbound_service
from factoryflow.services.outbound_service import OutboundError
from factoryflow.testing import verified_test_context

D = Decimal


def _world(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    owner_x = Owner(code=f"OX{u}", name="X")
    owner_y = Owner(code=f"OY{u}", name="Y")
    db.add_all([owner_x, owner_y])
    db.flush()
    box = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        stage_zone = Zone(warehouse_id=wh.id, code=f"SZ{wh.id}", name="Stage", kind="staging")
        db.add_all([zone, stage_zone])
        db.flush()
        box[wh.id] = dict(
            bin=Location(warehouse_id=wh.id, code=f"B{wh.id}", name="Bin", kind="bulk",
                         zone_id=zone.id, pick_sequence=1),
            bin2=Location(warehouse_id=wh.id, code=f"B2{wh.id}", name="Bin2", kind="bulk",
                          zone_id=zone.id, pick_sequence=2),
            stage=Location(warehouse_id=wh.id, code=f"ST{wh.id}", name="Stage",
                           kind="staging", zone_id=stage_zone.id, pick_sequence=3),
            dock=Location(warehouse_id=wh.id, code=f"D{wh.id}", name="Dock", kind="dock",
                          zone_id=zone.id, pick_sequence=4),
        )
        db.add_all(list(box[wh.id].values()))
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((owner_x, D(40)), (owner_y, D(30))):
        for wh in (wh_a, wh_b):
            hu = HandlingUnit(
                code=f"HU{u}-{owner.id}-{wh.id}", owner_id=owner.id, warehouse_id=wh.id,
                hu_type="pallet", status="open",
            )
            db.add(hu)
            db.flush()
            lines = [
                PostingLine(location_id=box[wh.id]["bin"].id, product_id=product.id,
                            qty_change=qty, uom="EA", movement_type="receipt",
                            owner_id=owner.id, hu_id=hu.id)
            ]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=owner_x, oy=owner_y,
                product=product, box=box)


@pytest.fixture()
def world(db):
    return _world(db)


def _client(db, world, *, owners):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"outbound.ship"},
            warehouse_ids={world["wh_a"].id, world["wh_b"].id},
            owner_ids=set(owners),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        ledger=count(StockLedger),
        balance=count(StockBalance),
        commands=count(PostingCommand),
        groups=count(ReservationGroup),
        allocations=count(ReservationAllocation),
        bindings=count(StagingBinding),
        shipments=count(Shipment),
        on_hand=D(db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                              ).scalar_one()),
    )


def _order_and_bindings(db, world, *, owner, qty=D(5)):
    """Run the real allocate → reserve → pick → bind loop, returning the shipment."""
    from factoryflow.services import task_service

    order = outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        owner_id=owner.id, lines=[{"product_id": world["product"].id, "qty": qty}],
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=f"c-{uuid4().hex[:8]}")
    outbound_service.reserve_order(db, order_id=order.id, command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    task = outbound_service.create_pick_task(
        db, order_id=order.id,
        staging_location_id=world["box"][world["wh_a"].id]["stage"].id,
    )
    task_service.assign_task(db, task.id, assignee="picker-1")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.commit()
    outbound_service.post_pick_task(db, task.id)
    db.commit()

    binding = db.execute(
        select(StagingBinding).where(
            StagingBinding.staging_location_id == world["box"][world["wh_a"].id]["stage"].id,
            StagingBinding.state == "bound",
        )
    ).scalars().first()
    assert binding is not None, "the real pick flow stages a binding"
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=f"SH-{uuid4().hex[:8]}",
        lines=[{"binding_id": binding.id, "qty": qty}],
    )
    db.commit()
    return order, binding, shipment


# --------------------------------------------------------------- A: 一致性
def test_a1_binding_identity_of_another_owner_is_refused(db, world):
    """Caller holds both owners; the binding still belongs to the wrong one."""
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    binding.identity_id = foreign
    shipment.lines[0].identity_id = foreign
    db.commit()
    # Put the foreign stock on STAGE so the shortage check cannot mask the refusal.
    stage = world["box"][world["wh_a"].id]["stage"]
    lines = [PostingLine(location_id=stage.id, product_id=world["product"].id,
                         qty_change=D(5), uom="EA", movement_type="pick", identity_id=foreign)]
    post(db, command_ref=f"pk-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()

    before = _facts(db)
    client = _client(db, world, owners={world["ox"].id, world["oy"].id})
    with pytest.raises(OutboundError, match="holds stock of owner"):
        client.invoke("CAP-OUT-005", {"shipment_id": shipment.id})
    # Nothing posted yet: the session was not rolled back.
    assert _facts(db) == before
    db.rollback()
    assert _facts(db)["ledger"] == before["ledger"], "no posting survived the refusal"


def test_a2_binding_and_allocation_identity_mismatch_is_refused(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    other_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["ox"].id,
                                           InventoryIdentity.id != binding.identity_id)
    ).scalars().first()
    if other_identity is None:
        # create a second identity for the same owner (different HU)
        hu = HandlingUnit(code=f"HU{uuid4().hex[:6]}", owner_id=world["ox"].id,
                         warehouse_id=world["wh_a"].id, hu_type="pallet", status="open")
        db.add(hu)
        db.flush()
        lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["stage"].id,
                             product_id=world["product"].id, qty_change=D(5), uom="EA",
                             movement_type="pick", owner_id=world["ox"].id, hu_id=hu.id)]
        post(db, command_ref=f"pk-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
        db.commit()
        other_identity = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.hu_id == hu.id)
        ).scalars().first()
    binding.identity_id = other_identity
    shipment.lines[0].identity_id = other_identity
    db.commit()

    before = _facts(db)
    with pytest.raises(OutboundError, match="allocation .* holds identity"):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before


def test_a3_reservation_group_of_another_order_is_refused(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    # Point the group at a different allocation id: not this order's claim.
    allocation = db.get(OutboundAllocation, binding.allocation_id)
    group = db.get(ReservationGroup, allocation.reservation_group_id)
    group.source_id = str(allocation.id + 999)
    db.commit()
    before = _facts(db)
    with pytest.raises(OutboundError, match="is not the claim of allocation"):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before


def test_a4_hu_of_another_owner_or_warehouse_is_refused(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    foreign_hu = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["oy"].id,
                                   HandlingUnit.warehouse_id == world["wh_a"].id)
    ).scalars().first()
    binding.hu_id = foreign_hu.id
    db.commit()
    before = _facts(db)
    with pytest.raises(OutboundError, match="does not belong to order"):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before

    # ...and a HU of this owner but the other warehouse.
    other_wh_hu = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["ox"].id,
                                   HandlingUnit.warehouse_id == world["wh_b"].id)
    ).scalars().first()
    binding.hu_id = other_wh_hu.id
    db.commit()
    before = _facts(db)
    with pytest.raises(OutboundError, match="does not belong to order"):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before


# ------------------------------------------------------ B: 先验证后过账
def _add_second_line(db, world, *, shipment, order, owner_identity=None, stage=None):
    """Attach a second shipment line/binding to the same shipment."""
    out_line = OutboundLine(
        order_id=order.id, line_no=2, product_id=world["product"].id, qty=D(5), uom="EA"
    )
    db.add(out_line)
    db.flush()
    allocation = OutboundAllocation(
        order_line_id=out_line.id, identity_id=owner_identity,
        location_id=world["box"][world["wh_a"].id]["bin"].id, qty=D(5), uom="EA",
        state="allocated", command_ref=f"c-{uuid4().hex[:8]}",
    )
    db.add(allocation)
    db.flush()
    binding = StagingBinding(
        outbound_line_id=out_line.id, allocation_id=allocation.id,
        identity_id=owner_identity, staging_location_id=(stage or world["box"][world["wh_a"].id]["stage"]).id,
        qty=D(5), uom="EA", state="bound",
    )
    db.add(binding)
    db.flush()
    db.add(ShipmentLine(shipment_id=shipment.id, line_no=2, binding_id=binding.id,
                        identity_id=owner_identity, qty=D(5), uom="EA"))
    db.commit()
    return binding, allocation, out_line


def test_b5_second_line_of_another_owner_blocks_the_first_line(db, world):
    """A bad second line must stop the whole shipment: line 1 is not posted."""
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    stage = world["box"][world["wh_a"].id]["stage"]
    lines = [PostingLine(location_id=stage.id, product_id=world["product"].id,
                         qty_change=D(5), uom="EA", movement_type="pick", identity_id=foreign)]
    post(db, command_ref=f"pk-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    _add_second_line(db, world, shipment=shipment, order=order, owner_identity=foreign)

    before = _facts(db)
    client = _client(db, world, owners={world["ox"].id, world["oy"].id})
    with pytest.raises(OutboundError, match="holds stock of owner"):
        client.invoke("CAP-OUT-005", {"shipment_id": shipment.id})
    after = _facts(db)
    assert after["ledger"] == before["ledger"], "line 1 was not posted either"
    assert after["commands"] == before["commands"]
    db.rollback()
    assert _facts(db)["ledger"] == before["ledger"]


def test_b6_two_lines_on_one_binding_cannot_double_count(db, world):
    """Two shipment lines drawing on the same binding/claim: total 10 > 5 staged."""
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"], qty=D(5))
    # A duplicate line referencing the same binding (the shape a bad client sends).
    db.add(ShipmentLine(shipment_id=shipment.id, line_no=2, binding_id=binding.id,
                        identity_id=binding.identity_id, qty=D(5), uom="EA"))
    db.commit()

    before = _facts(db)
    with pytest.raises(OutboundError, match="reservation covers only"):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before, "nothing was posted for either line"
    db.rollback()
    assert _facts(db)["ledger"] == before["ledger"]


def test_b6b_reusing_an_allocation_on_another_line_is_refused(db, world):
    """A binding may only consume the allocation of its own outbound line."""
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"], qty=D(5))
    out_line = OutboundLine(order_id=order.id, line_no=2, product_id=world["product"].id,
                            qty=D(5), uom="EA")
    db.add(out_line)
    db.flush()
    binding2 = StagingBinding(
        outbound_line_id=out_line.id, allocation_id=binding.allocation_id,
        identity_id=binding.identity_id,
        staging_location_id=world["box"][world["wh_a"].id]["stage"].id,
        qty=D(5), uom="EA", state="bound",
    )
    db.add(binding2)
    db.flush()
    db.add(ShipmentLine(shipment_id=shipment.id, line_no=2, binding_id=binding2.id,
                        identity_id=binding.identity_id, qty=D(5), uom="EA"))
    db.commit()

    before = _facts(db)
    with pytest.raises(OutboundError, match="is not for outbound line"):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    assert _facts(db) == before


# ------------------------------------------------------------ C: 合法闭环
def test_c7_legal_flow_ships_and_updates_every_fact(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    allocation = db.get(OutboundAllocation, binding.allocation_id)
    group = db.get(ReservationGroup, allocation.reservation_group_id)
    stage_balance_before = D(
        db.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == binding.staging_location_id
            )
        ).scalar_one()
    )
    ledger_before = _facts(db)["ledger"]

    result = _client(db, world, owners={world["ox"].id}).invoke(
        "CAP-OUT-005", {"shipment_id": shipment.id}
    )
    db.commit()

    assert result["state"] == "shipped" and result["replayed"] is False
    assert _facts(db)["ledger"] == ledger_before + 1, "exactly one posting for one line"
    stage_balance_after = D(
        db.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == binding.staging_location_id
            )
        ).scalar_one()
    )
    assert stage_balance_after == stage_balance_before - D(5)
    db.refresh(binding)
    db.refresh(allocation)
    db.refresh(group)
    db.refresh(shipment)
    assert D(binding.shipped_qty) == D(5) and binding.state == "fulfilled"
    assert D(allocation.shipped_qty) == D(5) and allocation.state == "shipped"
    fulfil = db.execute(
        select(ReservationAllocation.fulfilled_qty).where(
            ReservationAllocation.group_id == group.id
        )
    ).scalars().all()
    assert sum(D(x) for x in fulfil) == D(5), "the reservation was fulfilled once"
    assert shipment.state == "shipped"
    order_after = db.get(OutboundOrder, order.id)
    assert order_after.state in ("shipped", "partially_shipped")


def test_c8_replay_does_not_double_deduct(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    client = _client(db, world, owners={world["ox"].id})
    client.invoke("CAP-OUT-005", {"shipment_id": shipment.id})
    db.commit()
    ledger_after = _facts(db)["ledger"]
    replay = client.invoke("CAP-OUT-005", {"shipment_id": shipment.id})
    db.commit()
    assert replay["replayed"] is True
    assert _facts(db)["ledger"] == ledger_after, "a replayed shipment posts nothing"


def test_c9_refusal_leaves_the_session_unrolled_back_and_facts_intact(db, world):
    order, binding, shipment = _order_and_bindings(db, world, owner=world["ox"])
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    binding.identity_id = foreign
    shipment.lines[0].identity_id = foreign
    db.commit()
    before = _facts(db)
    with pytest.raises(OutboundError):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    # No explicit rollback yet: the validation phase must have posted nothing.
    assert _facts(db) == before, "refusal happened before any posting"
    db.rollback()
    assert _facts(db) == before


def test_c10_admission_and_isolation_still_hold(db, world):
    from factoryflow.security import ADMITTED_CAPABILITIES, CapabilityNotAdmitted

    assert "CAP-OUT-005" in ADMITTED_CAPABILITIES
    assert len(ADMITTED_CAPABILITIES) == 41, "39 + the two admitted in W4-5-ADMIT-1"

    order, binding, shipment = _order_and_bindings(db, world, owner=world["oy"])
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-005", {"shipment_id": shipment.id}
        )
    # An unadmitted capability is still refused by the gate.
    other = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"return.scrap"},
            warehouse_ids={world["wh_a"].id}, owner_ids={world["ox"].id},
        ),
        registry=build_registry(),
    )
    with pytest.raises(CapabilityNotAdmitted):
        # CAP-RET-004 (scrap) is still unadmitted: a real reverse write, not a probe.
        other.invoke(
            "CAP-RET-004",
            {"doc_no": "PROBE-1", "warehouse_id": world["wh_a"].id, "reason": "probe",
             "lines": []},
        )
