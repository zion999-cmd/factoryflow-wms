"""P0004.3-D — verification of the two scenarios the matrix had left open.

S-07 (freeze blocks allocation, release restores it) is executed exactly as the
scenario table states. S-03 is checked for what the code actually does today; the
finding is recorded in the D handoff rather than asserted as a requirement.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.domain.hu import HandlingUnit
from factoryflow.services import (
    hu_service,
    inbound_service,
    inventory_service,
    outbound_service,
    reservation_service,
    task_service,
)
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput

D = Decimal


def uniq(p="x"):
    return f"{p}-{uuid4().hex[:10]}"


@pytest.fixture()
def scene(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="WH")
    db.add_all([site, wh]); db.flush(); wh.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner"); db.add(owner); db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    stg = Zone(warehouse_id=wh.id, code=f"ZS{u}", name="St", kind="staging")
    db.add_all([zone, stg]); db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="D", kind="dock")
    bin_a = Location(warehouse_id=wh.id, code=f"BA{u}", name="BA", kind="bulk", zone_id=zone.id)
    stage = Location(warehouse_id=wh.id, code=f"ST{u}", name="ST", kind="staging", zone_id=stg.id)
    db.add_all([dock, bin_a, stage]); db.flush()
    p1 = Product(sku=f"P1{u}", name="P1", uom="EA", owner_id=owner.id)
    p2 = Product(sku=f"P2{u}", name="P2", uom="EA", owner_id=owner.id)
    db.add_all([p1, p2]); db.commit()
    return SimpleNamespace(warehouse=wh, owner=owner, zone=zone, dock=dock,
                           bin_a=bin_a, stage=stage, p1=p1, p2=p2)


def put_stock(db, scene, qty=100):
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[InboundLineInput(product_id=scene.p1.id, expected_qty=D(qty))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene.dock.id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("c"))
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=scene.bin_a.id)
    task_service.post_task(db, task.id); db.commit()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene.p1.id))


def test_s07_freeze_blocks_allocation_and_release_restores_it(db, scene):
    """S-07 truth, step by step (allocation only — no reservation is claimed).

    | step                                   | expected                              |
    |----------------------------------------|---------------------------------------|
    | 100 on hand, freeze 30                 | held 30, allocatable 70               |
    | allocate 80                            | only 70 allocated, shortfall 10       |
    | release the freeze                     | held 0, allocatable 100               |
    | allocate a *new* 80-unit demand        | allocated 80, shortfall 0             |

    The last step uses a fresh order of 80: the scenario asks whether 80 can be
    allocated once the freeze is gone, not whether some other small order can be
    topped up. Allocation is a plan — **no stock is reserved in this test**, so
    nothing here claims `reserved` changed.
    """
    identity = put_stock(db, scene, 100)
    location_id = scene.bin_a.id

    def allocatable_now() -> Decimal:
        return inventory_service.available(
            db, location_id=location_id, identity_id=identity.id
        ).allocatable

    def reserved_now() -> Decimal:
        balance = db.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity.id,
            )
        )
        return D(balance.reserved)

    def allocated_for(order) -> Decimal:
        from factoryflow.domain.outbound import OutboundAllocation

        return D(
            db.scalar(
                select(func.coalesce(func.sum(OutboundAllocation.qty), 0)).where(
                    OutboundAllocation.order_line_id.in_([ln.id for ln in order.lines])
                )
            )
            or 0
        )

    # 1. freeze 30 of 100
    hold = reservation_service.create_hold(
        db, scope="location", qty=D(30), uom="EA", reason_code="quality_check",
        responsible="qa", location_id=location_id, identity_id=identity.id,
    )
    db.commit()
    available = inventory_service.available(
        db, location_id=location_id, identity_id=identity.id)
    assert (available.held, available.allocatable) == (D("30"), D("70"))
    # The freeze reduces availability; it is NOT a reservation.
    assert reserved_now() == D("0")

    # 2. an 80-unit demand can only be covered up to 70 while frozen
    first = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.p1.id, "qty": D(80)}],
        staging_location_id=scene.stage.id)
    db.commit()
    result = outbound_service.allocate_order(
        db, order_id=first.id, command_ref=uniq("a"))
    db.commit()
    assert D(result["short"]) == D("10"), "the frozen 30 are not allocatable"
    assert allocated_for(first) == D("70")
    assert reserved_now() == D("0"), "allocation is a plan, not a reservation"

    # 3. release the freeze
    reservation_service.release_hold(db, hold_id=hold.id)
    db.commit()
    db.expire_all()
    available = inventory_service.available(
        db, location_id=location_id, identity_id=identity.id)
    assert (available.held, available.allocatable) == (D("0"), D("100"))

    # 4. a *new* 80-unit demand is now fully allocatable
    second = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT2"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.p1.id, "qty": D(80)}],
        staging_location_id=scene.stage.id)
    db.commit()
    filled = outbound_service.allocate_order(
        db, order_id=second.id, command_ref=uniq("a2"))
    db.commit()
    assert D(filled["short"]) == D("0")
    assert len(filled["allocations"]) >= 1
    assert allocated_for(second) == D("80")

    # The stock itself never moved: two plans exist, availability for further
    # allocation drops by what the second plan intends to use.
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity.id,
        )
    )
    db.refresh(balance)
    assert D(balance.on_hand) == D("100"), "planning does not move stock"
    assert D(balance.reserved) == D("0"), "no reservation was created"
    assert allocatable_now() == D("100"), (
        "allocatable is unchanged because allocation alone reserves nothing"
    )
    local = [
        problem
        for problem in inventory_service.invariant_violations(db)
        if str(identity.id) in {str(v) for v in problem.values()}
    ]
    assert local == []


def test_s03_current_behaviour_multi_identity_pallet(db, scene):
    """S-03 (partial): one pallet carrying three identities is recorded exactly.

    The successful half of the scenario — three independent identities on one
    HU, three balances, per-identity query — works. The scenario's *exception*
    half (a single-SKU pallet must refuse a second SKU by mixed policy) does not:
    `HandlingUnit` has a free-text `hu_type` but no mixing policy is enforced, so
    this test pins today's behaviour and the D handoff records the gap. When the
    policy lands this test must be updated, not deleted.
    """
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[
            InboundLineInput(product_id=scene.p1.id, expected_qty=D(50), lot_code="L-A"),
            InboundLineInput(product_id=scene.p1.id, expected_qty=D(30), lot_code="L-B"),
            InboundLineInput(product_id=scene.p2.id, expected_qty=D(20)),
        ])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene.dock.id)
    inbound_service.register_arrival(db, receipt.id)
    unit = hu_service.create_hu(
        db, code=uniq("HU-10"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id)
    db.flush()
    for line_no, (product, qty, lot) in enumerate(
        ((scene.p1, 50, "L-A"), (scene.p1, 30, "L-B"), (scene.p2, 20, None)), start=1
    ):
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=line_no, qty=D(qty),
            command_ref=uniq("c"), lot_code=lot,
            hu_allocations=[HuAllocationInput(hu_id=unit.id, qty=D(qty), lot_code=lot)])
    db.commit()

    contents = hu_service.contents(db, unit)
    assert len(contents) == 3, "three identities on one pallet, kept apart"
    assert sum((D(item["qty"]) for item in contents), D(0)) == D("100")
    balances = db.scalars(
        select(StockBalance).where(StockBalance.location_id == scene.dock.id)
    ).all()
    assert len(balances) == 3

    # A single-SKU pallet type is not enforced by the Core today: record it here.
    strict = hu_service.create_hu(
        db, code=uniq("HU-SINGLE"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id, hu_type="pallet")
    db.flush()
    assert strict.hu_type == "pallet"
    assert not hasattr(strict, "mixing_policy"), (
        "no HU-level mixing policy exists — recorded as the S-03 / CAP-HU-002 gap"
    )
