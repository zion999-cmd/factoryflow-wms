"""P0004.2-D truth cases: allocation → reservation → pick → staging → shipment.

Written against S-05 / S-06 / S-18 tables, not against the implementation.

S-05: BIN 100, demand 40
    initial 100/0/100/100 → allocate 100/0/100/100 → reserve (available 60)
    → pick (BIN 60, STAGE 40) → ship (STAGE 0, total 60)
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import (
    OutboundAllocation,
    OutboundOrder,
    Shipment,
    StagingBinding,
)
from factoryflow.domain.task import WarehouseTask
from factoryflow.services import (
    hu_service,
    inbound_service,
    inventory_service,
    outbound_service,
    reservation_service,
    task_service,
)
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput
from factoryflow.services.outbound_service import OutboundError
from factoryflow.services.task_service import TaskStateError

D = Decimal


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def wh(db):
    """Warehouse with a bin holding 100 EA, a staging area, a second bin."""
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, warehouse])
    db.flush()
    warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    bulk = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    staging_zone = Zone(
        warehouse_id=warehouse.id, code=f"ZS{u}", name="Staging", kind="staging"
    )
    db.add_all([bulk, staging_zone])
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"DOCK{u}", name="Dock", kind="dock")
    bin_a = Location(
        warehouse_id=warehouse.id, code=f"BIN-01-{u}", name="BIN-01", kind="bulk",
        zone_id=bulk.id, pick_sequence=1,
    )
    bin_b = Location(
        warehouse_id=warehouse.id, code=f"BIN-02-{u}", name="BIN-02", kind="bulk",
        zone_id=bulk.id, pick_sequence=2,
    )
    stage = Location(
        warehouse_id=warehouse.id, code=f"STAGE-{u}", name="STAGE", kind="staging",
        zone_id=staging_zone.id,
    )
    db.add_all([dock, bin_a, bin_b, stage])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=warehouse, owner=owner, bulk=bulk, staging_zone=staging_zone,
        dock=dock, bin_a=bin_a, bin_b=bin_b, stage=stage, product=product,
    )


def stock_into_bin(db, scene, qty=100) -> InventoryIdentity:
    """Receive into the dock, then put away into BIN-01 (real paths only)."""
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[InboundLineInput(product_id=scene.product.id, expected_qty=D(qty))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("cmd")
    )
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=scene.bin_a.id
        )
    task_service.post_task(db, task.id)
    db.commit()
    return db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene.product.id,
            InventoryIdentity.owner_id == scene.owner.id,
        )
    )


def stock_at(db, location_id: int) -> Decimal:
    return D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == location_id
            )
        )
        or 0
    )


def warehouse_total(db, scene) -> Decimal:
    return inbound_service.on_hand(
        db, warehouse_id=scene.warehouse.id, product_id=scene.product.id
    )


def allocatable(db, scene) -> Decimal:
    return outbound_service.available_for_allocation(
        db, warehouse_id=scene.warehouse.id, product_id=scene.product.id
    )


def make_order(db, scene, qty=40, *, lot=None) -> OutboundOrder:
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=scene.warehouse.id,
        owner_id=scene.owner.id,
        lines=[{"product_id": scene.product.id, "qty": D(qty), "lot_code": lot}],
        staging_location_id=scene.stage.id,
        customer_ref=uniq("CUST"),
    )
    db.commit()
    return order


def allocate(db, order, ref=None) -> dict:
    result = outbound_service.allocate_order(
        db, order_id=order.id, command_ref=ref or uniq("alloc")
    )
    db.commit()
    return result


def reserve(db, order) -> dict:
    result = outbound_service.reserve_order(
        db, order_id=order.id, command_ref=uniq("res")
    )
    db.commit()
    return result


def pick_and_post(db, order, scene) -> WarehouseTask:
    task = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=scene.stage.id
    )
    task_service.assign_task(db, task.id, assignee="picker-1")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.commit()
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    return task


# ---------------------------------------------------------------------------
# S-05 — the full loop
# ---------------------------------------------------------------------------


def test_s05_full_outbound_flow(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)

    # initial
    assert stock_at(db, wh.bin_a.id) == D("100")
    assert stock_at(db, wh.stage.id) == D("0")
    assert warehouse_total(db, wh) == D("100")
    assert allocatable(db, wh) == D("100")

    # ① allocation: no stock change at all
    allocation = allocate(db, order)
    assert D(allocation["short"]) == D("0")
    assert stock_at(db, wh.bin_a.id) == D("100"), "allocation is a plan, not a movement"
    assert warehouse_total(db, wh) == D("100")
    assert allocatable(db, wh) == D("100"), "an unclaimed plan changes no availability"

    # ② reservation: availability drops, stock does not
    reserved = reserve(db, order)
    assert D(reserved["reserved"]) == D("40")
    assert stock_at(db, wh.bin_a.id) == D("100")
    assert warehouse_total(db, wh) == D("100")
    assert allocatable(db, wh) == D("60"), "the claim is what reduces availability"

    # ③ pick: conserving BIN → STAGE
    task = pick_and_post(db, order, wh)
    assert stock_at(db, wh.bin_a.id) == D("60")
    assert stock_at(db, wh.stage.id) == D("40")
    assert warehouse_total(db, wh) == D("100"), "a pick conserves"
    assert allocatable(db, wh) == D("60"), "reserved stock is not allocatable"

    db.refresh(task)
    assert task.state == "posted"
    pick_rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "pick",
            StockLedger.location_id.in_((wh.bin_a.id, wh.stage.id)),
        )
    ).all()
    assert len(pick_rows) == 2
    assert sum(r.qty_change for r in pick_rows) == D("0")

    binding = db.scalar(
        select(StagingBinding).where(
            StagingBinding.staging_location_id == wh.stage.id
        )
    )
    assert binding.state == "bound"
    assert (binding.qty, binding.shipped_qty) == (D("40"), D("0"))

    # ④ ship: −q at STAGE only
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(40)}],
    )
    db.commit()
    result = outbound_service.ship(db, shipment.id)
    db.commit()
    assert result["state"] == "shipped"

    assert stock_at(db, wh.bin_a.id) == D("60")
    assert stock_at(db, wh.stage.id) == D("0")
    assert warehouse_total(db, wh) == D("60"), "shipping reduces the warehouse"
    assert allocatable(db, wh) == D("60")

    ship_rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "shipment",
            StockLedger.location_id == wh.stage.id,
        )
    ).all()
    assert len(ship_rows) == 1
    assert ship_rows[0].qty_change == D("-40")

    db.expire_all()
    binding = db.get(StagingBinding, binding.id)
    assert (binding.shipped_qty, binding.state) == (D("40"), "fulfilled")

    # reservation fully consumed
    reserved_rows = db.scalars(
        select(StockBalance).where(
            StockBalance.identity_id
            == db.scalar(
                select(StagingBinding.identity_id).where(
                    StagingBinding.id == binding.id
                )
            )
        )
    ).all()
    assert sum((D(r.reserved) for r in reserved_rows), D(0)) == D("0"), (
        "the claim is settled, not left behind"
    )

    outbound_service.close_outbound_order(db, order.id)
    db.commit()
    db.refresh(order)
    assert order.state == "closed"
    assert outbound_service.outbound_invariant_violations(db) == []
    assert transfer_service_invariants_ok(db)


def transfer_service_invariants_ok(db) -> bool:
    from factoryflow.services import transfer_service

    return transfer_service.transit_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# S-06 — short allocation, idempotency, duplicate scan, contention, stage reuse
# ---------------------------------------------------------------------------


def test_s06_short_allocation_records_the_gap(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 150)

    result = allocate(db, order)
    assert D(result["short"]) == D("50")
    db.refresh(order)
    line = order.lines[0]
    assert (line.allocated_qty, line.short_qty) == (D("100"), D("50"))
    assert line.state == "partially_allocated"
    assert order.state == "partially_allocated"
    assert stock_at(db, wh.bin_a.id) == D("100"), "nothing moved"

    assert outbound_service.outbound_invariant_violations(db) == []


def test_s06_repeated_allocation_does_not_double_claim(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    ref = uniq("alloc")

    first = allocate(db, order, ref=ref)
    assert first["replayed"] is False
    assert len(first["allocations"]) == 1

    # same command again, and a different command for an already-allocated line
    replay = allocate(db, order, ref=ref)
    assert replay["replayed"] is True
    second = allocate(db, order)
    assert second["allocations"] == [], "an allocated line is never allocated twice"
    line_ids = [ln.id for ln in order.lines]
    assert db.scalar(
        select(func.count())
        .select_from(OutboundAllocation)
        .where(OutboundAllocation.order_line_id.in_(line_ids))
    ) == 1

    reserve(db, order)
    assert allocatable(db, wh) == D("60")
    # a second reserve on the same order must not create another claim
    again = reserve(db, order)
    assert again["replayed"] is True
    assert allocatable(db, wh) == D("60")


def test_s06_duplicate_scan_does_not_double_pick(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)

    task = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, task.id, assignee="picker-1")
    outbound_service.confirm_pick_line(
        db, task_id=task.id, line_no=1, evidence=[("scan", "SKU-1")]
    )
    db.commit()
    outbound_service.post_pick_task(db, task.id)
    db.commit()

    rows_before = len(db.scalars(select(StockLedger)).all())
    with pytest.raises(TaskStateError):
        outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.rollback()
    assert len(db.scalars(select(StockLedger)).all()) == rows_before
    assert stock_at(db, wh.stage.id) == D("40"), "a re-scan must not pick again"


def test_s06_two_orders_cannot_oversell(db, wh):
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 80)
    order_b = make_order(db, wh, 80)

    allocate(db, order_a)
    reserve(db, order_a)
    assert allocatable(db, wh) == D("20")

    result_b = allocate(db, order_b)
    assert D(result_b["short"]) == D("60"), "only 20 were genuinely available"
    db.refresh(order_b)
    assert order_b.lines[0].allocated_qty == D("20")

    # B may claim the 20 that are genuinely free — never more.
    reserved_b = reserve(db, order_b)
    assert D(reserved_b["reserved"]) == D("20")
    assert allocatable(db, wh) == D("0"), "the warehouse is fully spoken for"

    # A third order finds nothing at all.
    order_c = make_order(db, wh, 10)
    result_c = allocate(db, order_c)
    assert D(result_c["short"]) == D("10")
    assert result_c["allocations"] == []
    assert outbound_service.outbound_invariant_violations(db) == []


def test_s06_staged_stock_cannot_be_allocated_again(db, wh):
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 40)
    allocate(db, order_a)
    reserve(db, order_a)
    pick_and_post(db, order_a, wh)
    assert stock_at(db, wh.stage.id) == D("40")

    # A second order must not be able to allocate the staged stock: the staging
    # zone is not promisable and the stock is still reserved to order A.
    order_b = make_order(db, wh, 100)
    result = allocate(db, order_b)
    assert D(result["short"]) == D("40")
    db.refresh(order_b)
    assert order_b.lines[0].allocated_qty == D("60")
    assert outbound_service.outbound_invariant_violations(db) == []


def test_s06_staging_location_must_not_be_promisable(db, wh):
    stock_into_bin(db, wh, 100)
    promisable = Zone(
        warehouse_id=wh.warehouse.id, code=uniq("ZP"), name="Promisable", kind="bulk"
    )
    db.add(promisable)
    db.flush()
    bad = Location(
        warehouse_id=wh.warehouse.id, code=uniq("STG"), name="Bad stage",
        kind="staging", zone_id=promisable.id,
    )
    db.add(bad)
    db.commit()
    with pytest.raises(OutboundError, match="promisable"):
        outbound_service.create_outbound_order(
            db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
            owner_id=wh.owner.id,
            lines=[{"product_id": wh.product.id, "qty": D(10)}],
            staging_location_id=bad.id,
        )
    db.rollback()


# ---------------------------------------------------------------------------
# S-18 — partial shipment
# ---------------------------------------------------------------------------


def test_s18_partial_shipment_keeps_the_binding_alive(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    pick_and_post(db, order, wh)
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.staging_location_id == wh.stage.id)
    )

    first = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(25)}],
    )
    db.commit()
    outbound_service.ship(db, first.id)
    db.commit()

    db.expire_all()
    binding = db.get(StagingBinding, binding.id)
    assert (binding.shipped_qty, binding.remaining) == (D("25"), D("15"))
    assert binding.state == "partially_shipped"
    assert stock_at(db, wh.stage.id) == D("15")
    assert warehouse_total(db, wh) == D("75")

    # The unshipped remainder stays bound, not orphaned.
    assert outbound_service.outbound_invariant_violations(db) == []

    # A repeated ship of the first shipment changes nothing.
    replay = outbound_service.ship(db, first.id)
    db.commit()
    assert replay["replayed"] is True
    assert stock_at(db, wh.stage.id) == D("15")

    # The rest can follow.
    second = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(15)}],
    )
    db.commit()
    outbound_service.ship(db, second.id)
    db.commit()
    db.expire_all()
    binding = db.get(StagingBinding, binding.id)
    assert (binding.shipped_qty, binding.state) == (D("40"), "fulfilled")
    assert stock_at(db, wh.stage.id) == D("0")
    assert warehouse_total(db, wh) == D("60")

    ship_rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "shipment",
            StockLedger.identity_id == binding.identity_id,
        )
    ).all()
    assert sum((r.qty_change for r in ship_rows), D(0)) == D("-40")
    assert outbound_service.outbound_invariant_violations(db) == []


def test_s18_cannot_ship_more_than_bound(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    pick_and_post(db, order, wh)
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.staging_location_id == wh.stage.id)
    )

    with pytest.raises(OutboundError, match="left; cannot ship"):
        outbound_service.create_shipment(
            db, order_id=order.id, shipment_no=uniq("SHP"),
            lines=[{"binding_id": binding.id, "qty": D(41)}],
        )
    db.rollback()
    assert stock_at(db, wh.stage.id) == D("40")


# ---------------------------------------------------------------------------
# cancellation and return to bin
# ---------------------------------------------------------------------------


def test_cancel_before_pick_releases_the_claim(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    assert allocatable(db, wh) == D("60")

    before = len(db.scalars(select(StockLedger)).all())
    result = outbound_service.cancel_outbound_order(
        db, order.id, reason="customer cancelled"
    )
    db.commit()
    assert result["released_groups"]
    assert allocatable(db, wh) == D("100")
    assert stock_at(db, wh.bin_a.id) == D("100")
    assert len(db.scalars(select(StockLedger)).all()) == before, "nothing to move yet"
    db.refresh(order)
    assert order.state == "cancelled"
    assert outbound_service.outbound_invariant_violations(db) == []


def test_cancel_after_pick_returns_stock_with_a_movement(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    pick_and_post(db, order, wh)
    assert stock_at(db, wh.stage.id) == D("40")

    result = outbound_service.cancel_outbound_order(
        db, order.id, reason="customer cancelled after picking"
    )
    db.commit()
    assert len(result["returned"]) == 1
    assert stock_at(db, wh.stage.id) == D("0")
    assert stock_at(db, wh.bin_a.id) == D("100")
    assert warehouse_total(db, wh) == D("100")

    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "pick_reverse",
            StockLedger.location_id.in_((wh.stage.id, wh.bin_a.id)),
        )
    ).all()
    assert len(rows) == 2
    assert sum(r.qty_change for r in rows) == D("0"), "history is added to, not edited"
    db.expire_all()
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.staging_location_id == wh.stage.id)
    )
    assert binding.state == "released"
    assert allocatable(db, wh) == D("100"), "the claim came back with the stock"
    assert outbound_service.outbound_invariant_violations(db) == []


def test_cancel_after_shipment_is_refused(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    pick_and_post(db, order, wh)
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.staging_location_id == wh.stage.id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(40)}],
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()

    with pytest.raises(OutboundError, match="shipped quantity"):
        outbound_service.cancel_outbound_order(db, order.id, reason="too late")
    db.rollback()
    assert warehouse_total(db, wh) == D("60"), "a shipment is never cancelled back"


def test_short_pick_is_recorded(db, wh):
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    task = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, task.id, assignee="picker-1")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1, qty=D(30))
    db.commit()
    outbound_service.post_pick_task(db, task.id)
    db.commit()

    assert stock_at(db, wh.stage.id) == D("30")
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.staging_location_id == wh.stage.id)
    )
    assert binding.qty == D("30"), "the binding records what was actually picked"
    db.refresh(order)
    assert order.lines[0].picked_qty == D("30")
    assert order.lines[0].allocated_qty == D("40")
    # The unpicked remainder stays reserved: it is still promised to the order.
    assert allocatable(db, wh) == D("60")
    assert outbound_service.outbound_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# F01 — a reservation belongs to its own order
# ---------------------------------------------------------------------------


def test_f01_pick_and_ship_of_one_order_does_not_consume_another(db, wh):
    """A reserves 30, B reserves 20, same bin and identity; B ships its 20."""
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 30)
    order_b = make_order(db, wh, 20)

    allocate(db, order_a)
    allocate(db, order_b)
    reserve(db, order_a)
    reserve(db, order_b)
    assert allocatable(db, wh) == D("50")

    group_a = db.scalar(
        select(OutboundAllocation.reservation_group_id).where(
            OutboundAllocation.order_line_id == order_a.lines[0].id
        )
    )
    group_b = db.scalar(
        select(OutboundAllocation.reservation_group_id).where(
            OutboundAllocation.order_line_id == order_b.lines[0].id
        )
    )
    assert group_a and group_b and group_a != group_b

    # B picks its 20 and ships it.
    pick_and_post(db, order_b, wh)
    binding_b = db.scalar(
        select(StagingBinding).where(
            StagingBinding.outbound_line_id == order_b.lines[0].id
        )
    )
    shipment_b = outbound_service.create_shipment(
        db, order_id=order_b.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding_b.id, "qty": D(20)}],
    )
    db.commit()
    outbound_service.ship(db, shipment_b.id)
    db.commit()

    # A's claim is untouched: 30 still reserved for A, at the bin.
    def group_remaining(group_id: int) -> Decimal:
        rows = db.scalars(
            select(__import__("factoryflow.domain.reservation", fromlist=["ReservationAllocation"]).ReservationAllocation).where(
                __import__("factoryflow.domain.reservation", fromlist=["ReservationAllocation"]).ReservationAllocation.group_id == group_id
            )
        ).all()
        return sum((_dec_qty(r.remaining) for r in rows), D(0))

    db.expire_all()
    assert group_remaining(group_a) == D("30"), "another order's shipment ate A's claim"
    assert group_remaining(group_b) == D("0"), "B's own claim is settled"

    balances = db.scalars(
        select(StockBalance).where(StockBalance.location_id == wh.bin_a.id)
    ).all()
    assert sum((D(b.reserved) for b in balances), D(0)) == D("30")
    assert sum((D(b.on_hand) for b in balances), D(0)) == D("80")
    assert stock_at(db, wh.stage.id) == D("0")
    assert allocatable(db, wh) == D("50"), "80 on hand - 30 still reserved for A"
    assert outbound_service.outbound_invariant_violations(db) == []


def _dec_qty(value) -> Decimal:
    return Decimal(value)


def test_f01_pick_slice_is_limited_to_its_own_group(db, wh):
    """Both orders reserve the same key; each pick moves only its own slice."""
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 30)
    order_b = make_order(db, wh, 20)
    for order in (order_a, order_b):
        allocate(db, order)
        reserve(db, order)

    pick_and_post(db, order_a, wh)
    db.expire_all()
    rows = db.scalars(
        select(__import__("factoryflow.domain.reservation", fromlist=["ReservationAllocation"]).ReservationAllocation)
    ).all()
    staged = [r for r in rows if r.location_id == wh.stage.id and _dec_qty(r.remaining) > 0]
    assert len(staged) == 1
    assert sum((_dec_qty(r.remaining) for r in staged), D(0)) == D("30")
    at_bin = [r for r in rows if r.location_id == wh.bin_a.id and _dec_qty(r.remaining) > 0]
    assert sum((_dec_qty(r.remaining) for r in at_bin), D(0)) == D("20"), (
        "B's claim must stay at the bin, not be dragged to staging by A's pick"
    )
    assert outbound_service.outbound_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# F02 — one allocation command, several rows
# ---------------------------------------------------------------------------


def test_f02_one_command_allocates_from_two_locations(db, wh):
    """Demand 100 = 60 from BIN-01 + 40 from BIN-02, under one command."""
    # 60 in BIN-01, 40 in BIN-02, same identity.
    stock_into_bin(db, wh, 60)
    identity = db.scalar(
        select(InventoryIdentity).where(InventoryIdentity.product_id == wh.product.id)
    )
    # Move 40 of them to BIN-02 through a real transfer.
    from factoryflow.services import transfer_service

    transfer = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{
            "identity_id": identity.id, "qty": D(40),
            "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id,
        }],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=transfer.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert stock_at(db, wh.bin_a.id) == D("20")
    assert stock_at(db, wh.bin_b.id) == D("40")

    order = make_order(db, wh, 60)
    ref = uniq("alloc")
    result = allocate(db, order, ref=ref)
    assert len(result["allocations"]) == 2, "one command, two allocation rows"
    assert {a["location_id"] for a in result["allocations"]} == {wh.bin_a.id, wh.bin_b.id}
    total = sum((D(a["qty"]) for a in result["allocations"]), D(0))
    assert total == D("60")
    assert D(result["short"]) == D("0")

    # Same command and payload: replays, adds nothing.
    replay = allocate(db, order, ref=ref)
    assert replay["replayed"] is True
    assert db.scalar(
        select(func.count())
        .select_from(OutboundAllocation)
        .where(OutboundAllocation.order_line_id == order.lines[0].id)
    ) == 2

    reserved = reserve(db, order)
    assert D(reserved["reserved"]) == D("60")
    assert allocatable(db, wh) == D("0")
    assert outbound_service.outbound_invariant_violations(db) == []


def test_f02_changed_payload_under_same_command_conflicts(db, wh):
    from factoryflow.domain.errors import IdempotencyConflict

    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    ref = uniq("alloc")
    allocate(db, order, ref=ref)

    # Different payload (a line filter) under the same reference.
    with pytest.raises(IdempotencyConflict):
        outbound_service.allocate_order(
            db, order_id=order.id, command_ref=ref, lines=[1]
        )
    db.rollback()

    assert db.scalar(
        select(func.count())
        .select_from(OutboundAllocation)
        .where(OutboundAllocation.order_line_id == order.lines[0].id)
    ) == 1


# ---------------------------------------------------------------------------
# F03 — a shipment may only consume its own order's bindings
# ---------------------------------------------------------------------------


def test_f03_shipment_cannot_borrow_another_orders_binding(db, wh):
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 30)
    order_b = make_order(db, wh, 20)
    for order in (order_a, order_b):
        allocate(db, order)
        reserve(db, order)
        pick_and_post(db, order, wh)

    binding_b = db.scalar(
        select(StagingBinding).where(
            StagingBinding.outbound_line_id == order_b.lines[0].id
        )
    )
    stage_before = stock_at(db, wh.stage.id)

    with pytest.raises(OutboundError, match="another outbound order|belongs to"):
        outbound_service.create_shipment(
            db, order_id=order_a.id, shipment_no=uniq("SHP"),
            lines=[{"binding_id": binding_b.id, "qty": D(20)}],
        )
    db.rollback()

    assert stock_at(db, wh.stage.id) == stage_before, "a refused shipment moves nothing"
    db.refresh(binding_b)
    assert binding_b.shipped_qty == D("0")
    assert db.scalar(
        select(func.count()).select_from(Shipment).where(
            Shipment.outbound_order_id == order_a.id
        )
    ) == 0


def test_f03_ship_rechecks_ownership(db, wh):
    """Even if a wrong shipment was somehow created, `ship()` refuses it."""
    stock_into_bin(db, wh, 100)
    order_a = make_order(db, wh, 30)
    order_b = make_order(db, wh, 20)
    for order in (order_a, order_b):
        allocate(db, order)
        reserve(db, order)
        pick_and_post(db, order, wh)

    binding_b = db.scalar(
        select(StagingBinding).where(
            StagingBinding.outbound_line_id == order_b.lines[0].id
        )
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order_a.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding_b.id, "qty": D(20)}],
    ) if False else None
    assert shipment is None  # create_shipment already refuses; see the test above

    # Build the foreign row behind the service to prove `ship()` re-checks.
    from factoryflow.domain.outbound import ShipmentLine

    wrong = Shipment(
        shipment_no=uniq("SHP"), outbound_order_id=order_a.id,
        warehouse_id=wh.warehouse.id, state="draft",
    )
    db.add(wrong)
    db.flush()
    db.add(
        ShipmentLine(
            shipment_id=wrong.id, line_no=1, binding_id=binding_b.id,
            identity_id=binding_b.identity_id, qty=D(20), uom="EA", state="draft",
        )
    )
    db.commit()
    stage_before = stock_at(db, wh.stage.id)

    with pytest.raises(OutboundError, match="another outbound order|belongs to"):
        outbound_service.ship(db, wrong.id)
    db.rollback()
    assert stock_at(db, wh.stage.id) == stage_before


# ---------------------------------------------------------------------------
# E §1 — defensive checks added to the D surface
# ---------------------------------------------------------------------------


def test_ship_requires_the_orders_own_claim_to_cover_it(db, wh):
    """A binding whose claim no longer covers the shipment is refused."""
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)
    reserve(db, order)
    pick_and_post(db, order, wh)
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(40)}],
    )
    db.commit()

    # Simulate a claim that has been consumed elsewhere: the group no longer
    # covers the staged stock.
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup

    group_id = db.scalar(
        select(OutboundAllocation.reservation_group_id).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    )
    for alloc in db.scalars(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group_id)
    ).all():
        alloc.fulfilled_qty = alloc.qty
        alloc.state = "fulfilled"
    db.flush()

    stage_before = stock_at(db, wh.stage.id)
    with pytest.raises(OutboundError, match="reservation covers only|own claim"):
        outbound_service.ship(db, shipment.id)
    db.rollback()
    assert stock_at(db, wh.stage.id) == stage_before, "the whole transaction rolled back"


def test_pick_without_a_reservation_is_refused(db, wh):
    """No reservation_group_id → refuse, never search globally (E §1.2)."""
    stock_into_bin(db, wh, 100)
    order = make_order(db, wh, 40)
    allocate(db, order)  # allocated, NOT reserved
    task = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, task.id, assignee="picker-1")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.commit()
    bins_before = stock_at(db, wh.bin_a.id)

    with pytest.raises(OutboundError, match="no outbound allocation/reservation"):
        outbound_service.post_pick_task(db, task.id)
    db.rollback()
    assert stock_at(db, wh.bin_a.id) == bins_before
    assert stock_at(db, wh.stage.id) == D("0")
