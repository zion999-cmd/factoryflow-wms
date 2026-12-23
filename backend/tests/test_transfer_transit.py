"""P0004.2-C truth cases: internal movement, in-transit protection, recovery.

Written against the scenario documents, not the implementation:

  S-04a  normal move            A→B 30, conserving, task posted
  S-04b  cancel before confirm  no ledger, no state drift
  S-04c  partial完成            line 1 posted, line 2 interrupted → partially_posted
  S-04d  destination blocked    task exception, no ledger
  S-04e  undo after posting     compensation B→A, four rows, net zero
  S-10   interrupt → takeover → resume → confirm → post (audit chain intact)
  S-15   reserved stock moves with its reservation; allocatable unchanged
  S-16   in-transit interruption: stock stays put, allocatable = 0, no arrival
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit, TransferOrder
from factoryflow.services import (
    hu_service,
    inbound_service,
    inventory_service,
    reservation_service,
    task_service,
    transfer_service,
)
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput
from factoryflow.services.task_service import TaskStateError
from factoryflow.services.transfer_service import TransitError

D = Decimal


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def site(db):
    """One warehouse with a source bin holding 100 EA, plus destinations."""
    u = uuid4().hex[:8]
    s = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([s, wh])
    db.flush()
    wh.site_id = s.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    bulk = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    transit_zone = Zone(warehouse_id=wh.id, code=f"ZT{u}", name="Transit", kind="in_transit")
    db.add_all([bulk, transit_zone])
    db.flush()
    source = Location(
        warehouse_id=wh.id, code=f"BIN-01-{u}", name="Source", kind="bulk",
        zone_id=bulk.id, pick_sequence=1, capacity=D(500), capacity_uom="EA",
    )
    target = Location(
        warehouse_id=wh.id, code=f"BIN-02-{u}", name="Target", kind="bulk",
        zone_id=bulk.id, pick_sequence=2, capacity=D(500), capacity_uom="EA",
    )
    dock = Location(
        warehouse_id=wh.id, code=f"DOCK-{u}", name="Dock", kind="dock",
        zone_id=bulk.id, capacity=D(500), capacity_uom="EA",
    )
    blocked = Location(
        warehouse_id=wh.id, code=f"BIN-03-{u}", name="Blocked", kind="bulk",
        zone_id=bulk.id, pick_sequence=3, capacity=D(500), capacity_uom="EA",
    )
    bucket = Location(
        warehouse_id=wh.id, code=f"INT-{u}", name="In transit", kind="bulk",
        zone_id=transit_zone.id, pick_sequence=9, capacity=D(500), capacity_uom="EA",
    )
    db.add_all([dock, source, target, blocked, bucket])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=wh,
        owner=owner,
        zone=bulk,
        transit_zone=transit_zone,
        dock=dock,
        source=source,
        target=target,
        blocked=blocked,
        bucket=bucket,
        product=product,
    )


def receive_stock(db, scene, qty=100, *, hu: bool = False):
    """Put `qty` on the source bin through the real receiving path."""
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
        lines=[InboundLineInput(product_id=scene.product.id, expected_qty=D(qty))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    allocations = None
    if hu:
        unit = hu_service.create_hu(
            db, code=uniq("HU"), owner_id=scene.owner.id, warehouse_id=scene.warehouse.id
        )
        db.flush()
        allocations = [HuAllocationInput(hu_id=unit.id, qty=D(qty))]
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty),
        command_ref=uniq("cmd"), hu_allocations=allocations,
    )
    db.commit()
    # Move it to the source bin through the real putaway path.
    putaway = task_service.create_putaway_tasks(db, warehouse_id=scene.warehouse.id)[0]
    task_service.assign_task(db, putaway.id, assignee="clerk")
    for line in putaway.lines:
        task_service.confirm_task_line(
            db, task_id=putaway.id, line_no=line.line_no, to_location_id=scene.source.id
        )
    task_service.post_task(db, putaway.id)
    db.commit()
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene.product.id,
            InventoryIdentity.owner_id == scene.owner.id,
        )
    )
    return receipt, identity


def stock_at(db, location_id: int) -> Decimal:
    return D(
        db.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == location_id
            )
        )
        or 0
    )


def reserve(db, scene, identity, qty, location=None):
    return reservation_service.create_reservation(
        db,
        source_type="outbound_order",
        source_id=uniq("OUT"),
        source_line="1",
        product_id=scene.product.id,
        qty=D(qty),
        uom="EA",
        command_ref=uniq("cmd"),
        owner_id=scene.owner.id,
        warehouse_id=scene.warehouse.id,
    )


def make_transfer(db, scene, identity, qty, *, to=None, kind="internal", hu_id=None):
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TR"),
        warehouse_id=scene.warehouse.id,
        kind=kind,
        to_warehouse_id=None,
        reason="re-slotting",
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(qty),
                "from_location_id": scene.source.id,
                "to_location_id": (to or scene.target).id,
                "hu_id": hu_id,
            }
        ],
    )
    db.commit()
    return order


# ---------------------------------------------------------------------------
# S-04a — normal internal move
# ---------------------------------------------------------------------------


def test_s04a_normal_move_is_conserving(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    assert stock_at(db, site.source.id) == D("100")

    order = make_transfer(db, site, identity, 30)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="forklift-1")
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()
    assert started["transits"][0]["quantity_sources"] == ["FREE"]

    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    db.commit()
    assert stock_at(db, site.source.id) == D("100"), "confirmation moves nothing"

    result = transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert result["task_state"] == "posted"
    assert stock_at(db, site.source.id) == D("70")
    assert stock_at(db, site.target.id) == D("30")

    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "transfer",
            StockLedger.identity_id == identity.id,
            StockLedger.location_id.in_((site.source.id, site.target.id)),
        )
    ).all()
    assert len(rows) == 2
    assert sum(r.qty_change for r in rows) == D("0"), "conserving"

    transit = db.scalar(
        select(TaskTransit).where(TaskTransit.task_line_id == task.lines[0].id)
    )
    db.refresh(transit)
    assert transit.state == "CONFIRMED_ARRIVAL"
    assert transit.confirmed_at is not None
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []
    assert task_service.task_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# S-04b — cancel before confirming
# ---------------------------------------------------------------------------


def test_s04b_cancel_before_confirm_leaves_no_ledger(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = make_transfer(db, site, identity, 30)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    before = len(db.scalars(select(StockLedger)).all())

    transfer_service.cancel_transfer_task(db, task.id, reason="work order cancelled")
    db.commit()
    db.refresh(task)
    assert task.state == "cancelled"
    assert len(db.scalars(select(StockLedger)).all()) == before, "no posting"
    assert stock_at(db, site.source.id) == D("100")
    assert stock_at(db, site.target.id) == D("0")

    transit = db.scalar(
        select(TaskTransit).where(TaskTransit.task_line_id == task.lines[0].id)
    )
    db.refresh(transit)
    assert transit.state == "CANCELLED"
    assert transit.close_reason == "work order cancelled"


# ---------------------------------------------------------------------------
# S-04c — partially posted
# ---------------------------------------------------------------------------


def test_s04c_partial_completion_is_a_real_state(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TR"),
        warehouse_id=site.warehouse.id,
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(20),
                "from_location_id": site.source.id,
                "to_location_id": site.target.id,
            },
            {
                "identity_id": identity.id,
                "qty": D(30),
                "from_location_id": site.source.id,
                "to_location_id": site.blocked.id,
            },
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    for line_no in (1, 2):
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=line_no)
    db.commit()

    # Only line 1 can be posted: the second destination is about to be blocked.
    db.get(Location, site.blocked.id).active = False
    db.commit()

    with pytest.raises(Exception):
        transfer_service.post_transfer_task(db, task.id)
    db.rollback()

    # Posting line by line is what makes a partial outcome visible.
    db.get(Location, site.blocked.id).active = True
    db.commit()
    line_one = db.scalar(select(TaskLine).where(TaskLine.task_id == task.id, TaskLine.line_no == 1))
    line_two = db.scalar(select(TaskLine).where(TaskLine.task_id == task.id, TaskLine.line_no == 2))
    line_two.state = "in_progress"  # simulate "interrupted, not yet confirmed"
    db.commit()

    result = transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert result["task_state"] == "partially_posted"
    assert len(result["posted_lines"]) == 1

    db.expire_all()
    assert stock_at(db, site.source.id) == D("80"), "only line 1 moved"
    assert stock_at(db, site.target.id) == D("20")
    assert stock_at(db, site.blocked.id) == D("0")
    line_two = db.get(TaskLine, line_two.id)
    assert line_two.state == "in_progress"
    assert line_two.posted_qty == 0


# ---------------------------------------------------------------------------
# S-04d — destination blocked
# ---------------------------------------------------------------------------


def test_s04d_blocked_destination_raises_exception_without_posting(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = make_transfer(db, site, identity, 30)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    db.commit()

    db.get(Location, site.target.id).active = False
    db.commit()

    with pytest.raises(Exception):
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    db.rollback()

    transfer_service.mark_exception(
        db, task.id, reason_code="location_blocked", note="target bin locked"
    )
    db.commit()
    db.refresh(task)
    assert task.state == "exception"
    assert stock_at(db, site.source.id) == D("100")
    assert stock_at(db, site.target.id) == D("0")

    audit = db.execute(
        __import__("sqlalchemy").text(
            "SELECT reason_code FROM audit_event WHERE action='task.exception' "
            "ORDER BY id DESC LIMIT 1"
        )
    ).scalar()
    assert audit == "location_blocked"


# ---------------------------------------------------------------------------
# S-04e — compensation, not undo
# ---------------------------------------------------------------------------


def test_s04e_undo_after_posting_is_a_compensation(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = make_transfer(db, site, identity, 30)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert stock_at(db, site.target.id) == D("30")

    # A plain cancel is refused once stock has moved.
    with pytest.raises(TaskStateError, match="compensation"):
        transfer_service.cancel_transfer_task(db, task.id, reason="wrong bin")
    db.rollback()

    result = transfer_service.compensate_transfer_task(
        db, task.id, reason="wrong bin, moved back"
    )
    db.commit()
    assert result["task_state"] == "abandoned"
    assert stock_at(db, site.source.id) == D("100")
    assert stock_at(db, site.target.id) == D("0")

    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.identity_id == identity.id,
            StockLedger.movement_type.in_(("transfer", "transfer_compensate")),
        )
    ).all()
    assert len(rows) == 4, "two out, two back — history is never edited"
    assert sum(r.qty_change for r in rows) == D("0")

    audit = db.execute(
        __import__("sqlalchemy").text(
            "SELECT count(*) FROM audit_event WHERE action='move.compensate'"
        )
    ).scalar()
    assert audit >= 1


# ---------------------------------------------------------------------------
# S-10 — interrupt, takeover, resume, confirm, post
# ---------------------------------------------------------------------------


def test_s10_interrupt_takeover_resume_then_post(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = make_transfer(db, site, identity, 40)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="AGV-02", device="agv")
    transfer_service.start_transfer_task(db, task.id)
    db.commit()

    # Device failure: no stock fact may be inferred.
    transfer_service.mark_exception(db, task.id, reason_code="device_fault")
    db.commit()
    db.refresh(task)
    assert task.state == "exception"
    assert stock_at(db, site.source.id) == D("100")

    transfer_service.takeover_task(
        db,
        task.id,
        from_actor="AGV-02",
        to_actor="alice",
        reason="agv lost the pallet",
        evidence=[("manual", "walked to BIN-02, pallet present")],
    )
    db.commit()
    db.refresh(task)
    assert task.state == "in_progress"
    assert task.assigned_to == "alice"

    transfer_service.confirm_transfer_line(
        db, task_id=task.id, line_no=1, evidence=[("scan", "BIN-02")]
    )
    db.commit()
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    assert stock_at(db, site.target.id) == D("40")
    executions = db.execute(
        __import__("sqlalchemy").text(
            "SELECT note FROM task_execution ORDER BY id"
        )
    ).scalars().all()
    assert any("manual_override AGV-02" in (n or "") for n in executions), (
        "the takeover chain must be reconstructable"
    )
    assert any("exception: device_fault" in (n or "") for n in executions)


def test_s10_abandon_before_posting_leaves_stock_alone(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    order = make_transfer(db, site, identity, 40)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.mark_exception(db, task.id, reason_code="pallet_damaged")
    db.commit()

    transfer_service.cancel_transfer_task(db, task.id, reason="write off pallet")
    db.commit()
    db.refresh(task)
    assert task.state == "cancelled"
    assert stock_at(db, site.source.id) == D("100"), "nothing to compensate yet"


# ---------------------------------------------------------------------------
# S-15 — reserved stock moves with its reservation
# ---------------------------------------------------------------------------


def test_s15_reserved_stock_moves_with_reservation(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    reserve(db, site, identity, 40)
    db.commit()

    available_before = inventory_service.available(
        db, location_id=site.source.id, identity_id=identity.id
    )
    assert available_before.reserved == D("40")
    assert available_before.allocatable == D("60")

    order = make_transfer(db, site, identity, 100)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()
    # The moved stock is reserved, so the movement must not add protection.
    # 40 are reserved (already deducted) and 60 are free (newly protected): only
    # the free part adds protection, so nothing is deducted twice.
    assert started["transits"][0]["quantity_sources"] == ["RESERVED", "FREE"]
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("60")
    while_carrying = inventory_service.available(
        db, location_id=site.source.id, identity_id=identity.id
    )
    assert (while_carrying.reserved, while_carrying.allocatable) == (D("40"), D("0")), (
        "nothing may be promised while the stock is being carried"
    )

    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    source = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == site.source.id,
            StockBalance.identity_id == identity.id,
        )
    )
    target = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == site.target.id,
            StockBalance.identity_id == identity.id,
        )
    )
    db.refresh(source)
    db.refresh(target)
    assert (source.on_hand, source.reserved) == (D("0"), D("0"))
    assert (target.on_hand, target.reserved) == (D("100"), D("40")), (
        "reserved must follow the stock, or the source shows a phantom reservation"
    )

    available_after = inventory_service.available(
        db, location_id=site.target.id, identity_id=identity.id
    )
    assert available_after.allocatable == D("60"), "allocatable is unchanged warehouse-wide"

    audit = db.execute(
        __import__("sqlalchemy").text(
            "SELECT count(*) FROM audit_event WHERE action='reservation.relocate'"
        )
    ).scalar()
    assert audit >= 1
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


# ---------------------------------------------------------------------------
# S-16 — in-transit interruption
# ---------------------------------------------------------------------------


def test_s16_execution_protects_without_moving_the_balance(db, site):
    _receipt, identity = receive_stock(db, site, 50)
    order = make_transfer(db, site, identity, 50)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    db.commit()

    # Book position unchanged, but nothing may be promised while it is carried.
    assert stock_at(db, site.source.id) == D("50")
    me = inventory_service.available(
        db, location_id=site.source.id, identity_id=identity.id
    )
    assert me.protected_free == D("50")
    assert me.allocatable == D("0"), "protected_free must close the free quantity"

    transfer_service.mark_exception(db, task.id, reason_code="TASK_INTERRUPT")
    db.commit()
    assert stock_at(db, site.source.id) == D("50"), "an interrupt moves nothing"
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("50"), "protection must not be released by an interrupt"

    # Verify on site: the pallet really is at the destination.
    transfer_service.takeover_task(
        db, task.id, from_actor="AGV-07", to_actor="bob", reason="verified at BIN-02"
    )
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert stock_at(db, site.source.id) == D("0")
    assert stock_at(db, site.target.id) == D("50")
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("0"), "arrival releases the protection"
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_s16_timeout_never_concludes_arrival_or_loss(db, site):
    _receipt, identity = receive_stock(db, site, 50)
    order = make_transfer(db, site, identity, 50)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    db.commit()

    later = datetime.now(timezone.utc) + timedelta(hours=3)
    report = transfer_service.diagnose_stalled(db, task.id, now=later)

    assert report["diagnosis"] == "awaiting_verification"
    assert report["concludes_arrival"] is False
    assert report["concludes_loss"] is False
    assert len(report["stalled_transits"]) == 1
    assert "pause" in report["recommended_actions"]

    # Nothing changed: no posting, no state change, no loss.
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    assert task.state == "in_progress"
    assert stock_at(db, site.source.id) == D("50")
    transit = db.scalar(
        select(TaskTransit).where(TaskTransit.task_line_id == task.lines[0].id)
    )
    assert transit.state == "PENDING"


def test_s16_verified_absence_needs_approval_and_creates_a_hold(db, site):
    _receipt, identity = receive_stock(db, site, 50)
    order = make_transfer(db, site, identity, 50)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.mark_exception(db, task.id, reason_code="not_found")
    db.commit()

    with pytest.raises(TransitError, match="approval grant"):
        transfer_service.mark_lost(db, task.id, grant=None, reason="gone")

    # P0005.5 C moved the loss decisions into CAP-TASK-005; the subject now also binds the
    # task number, so an approval for another task cannot be replayed here.
    grant = ApprovalGrant(
        grant_id=uniq("g"),
        capability_id="CAP-TASK-005",
        approver="duty-manager",
        scope={"task_id": task.id, "task_no": task.task_no, "action": "mark_lost"},
    )
    result = transfer_service.mark_lost(
        db, task.id, grant=grant, reason="verified missing on the floor"
    )
    db.commit()
    assert result["task_state"] == "abandoned"
    assert stock_at(db, site.source.id) == D("50"), "a loss does not invent a movement"
    held = db.scalar(
        select(func.coalesce(func.sum(StockBalance.held), 0)).where(
            StockBalance.identity_id == identity.id
        )
    )
    assert D(held) == D("50"), "the units stay on the books, frozen for investigation"
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


# ---------------------------------------------------------------------------
# cross-warehouse: a real in_transit bucket
# ---------------------------------------------------------------------------


def test_cross_warehouse_uses_a_real_bucket(db, site):
    _receipt, identity = receive_stock(db, site, 60)
    other = Warehouse(code=uniq("WH2"), name="Second warehouse")
    db.add(other)
    db.flush()
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TRX"),
        warehouse_id=site.warehouse.id,
        kind="cross_warehouse",
        to_warehouse_id=other.id,
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(60),
                "from_location_id": site.source.id,
                "to_location_id": site.target.id,
            }
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()

    assert started["transits"][0]["quantity_sources"] == ["IN_TRANSIT"]
    assert stock_at(db, site.source.id) == D("0"), "custody changed: stock left the bin"
    assert stock_at(db, site.bucket.id) == D("60"), "and is visible in the bucket"
    # No protection: the stock is already out of the source, protecting the
    # same units again is the double-count defect (ADJ-4).
    assert inventory_service.protected_free(
        db, location_id=site.bucket.id, identity_id=identity.id
    ) == D("0")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_cross_warehouse_without_a_bucket_is_refused(db, site):
    _receipt, identity = receive_stock(db, site, 10)
    other = Warehouse(code=uniq("WH3"), name="Third warehouse")
    db.add(other)
    db.flush()
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TRY"),
        warehouse_id=site.warehouse.id,
        kind="cross_warehouse",
        to_warehouse_id=other.id,
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(10),
                "from_location_id": site.source.id,
                "to_location_id": site.target.id,
            }
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)

    # Remove the bucket: the system must refuse rather than pretend custody
    # changed while the stock is unaccounted for.
    db.get(Location, site.bucket.id).active = False
    db.commit()
    with pytest.raises(TransitError, match="in_transit location"):
        transfer_service.start_transfer_task(db, task.id)
    db.rollback()
    assert stock_at(db, site.source.id) == D("10")


# ---------------------------------------------------------------------------
# F01 — one balance key cannot be protected twice
# ---------------------------------------------------------------------------


def _second_transfer(db, scene, identity, qty, *, to=None):
    """A second, independent transfer order (a second task, same balance key)."""
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TR2"),
        warehouse_id=scene.warehouse.id,
        reason="second task",
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(qty),
                "from_location_id": scene.source.id,
                "to_location_id": (to or scene.blocked).id,
            }
        ],
    )
    db.commit()
    return order


def test_f01_second_task_cannot_protect_the_same_stock(db, site):
    """Stock 100; task A protects 80; task B asking for 80 must be refused."""
    _receipt, identity = receive_stock(db, site, 100)

    order_a = make_transfer(db, site, identity, 80)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    transfer_service.start_transfer_task(db, task_a.id)
    db.commit()
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("80")

    order_b = _second_transfer(db, site, identity, 80)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    db.commit()

    with pytest.raises(TransitError, match="only .* unprotected|are unprotected"):
        transfer_service.start_transfer_task(db, task_b.id)
    db.rollback()

    # Nothing drifted: no protection for B, no state change, stock untouched.
    db.expire_all()
    task_b = db.get(WarehouseTask, task_b.id)
    assert task_b.state == "created"
    assert all(ln.state == "pending" for ln in task_b.lines)
    assert db.scalar(
        select(func.count()).select_from(TaskTransit).where(
            TaskTransit.task_line_id.in_([ln.id for ln in task_b.lines])
        )
    ) == 0
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("80"), "A's protection is unchanged"
    assert stock_at(db, site.source.id) == D("100")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_f01_remaining_capacity_allows_a_smaller_second_task(db, site):
    """The same key can still be used up to what is genuinely free."""
    _receipt, identity = receive_stock(db, site, 100)
    order_a = make_transfer(db, site, identity, 80)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    transfer_service.start_transfer_task(db, task_a.id)
    db.commit()

    order_b = _second_transfer(db, site, identity, 20)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    transfer_service.start_transfer_task(db, task_b.id)
    db.commit()

    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("100")
    me = inventory_service.available(
        db, location_id=site.source.id, identity_id=identity.id
    )
    assert me.allocatable == D("0")

    # And a third request has nothing left to claim.
    order_c = _second_transfer(db, site, identity, 1)
    task_c = transfer_service.create_transfer_task(db, order_id=order_c.id)
    with pytest.raises(TransitError):
        transfer_service.start_transfer_task(db, task_c.id)
    db.rollback()
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_f01_reserved_uses_the_unfulfilled_remainder(db, site):
    """A half-picked reservation protects only what is left, not the original qty."""
    _receipt, identity = receive_stock(db, site, 100)
    group = reserve(db, site, identity, 40)
    db.commit()

    from factoryflow.domain.reservation import ReservationAllocation

    allocation = db.scalar(
        select(ReservationAllocation).where(
            ReservationAllocation.identity_id == identity.id,
            ReservationAllocation.location_id == site.source.id,
        )
    )
    reservation_service.fulfil(db, allocation_id=allocation.id, qty=D(30))
    assert allocation.remaining == D(10)
    db.commit()

    order = make_transfer(db, site, identity, 50)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()

    # Only the 10 unfulfilled units are reserved; the other 40 are free stock.
    plan = started["transits"][0]["quantity_sources"]
    assert plan == ["RESERVED", "FREE"]
    rows = db.scalars(
        select(TaskTransit).where(TaskTransit.task_line_id == task.lines[0].id)
    ).all()
    by_source = {r.quantity_source: _dec_qty(r.qty) for r in rows}
    assert by_source["RESERVED"] == D("10"), "must use remaining, not original qty"
    assert by_source["FREE"] == D("40")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def _dec_qty(value) -> Decimal:
    return Decimal(value)


def test_f01_invariant_detects_double_protection(db, site):
    """I-C6 reports two live protections promising more than the balance holds."""
    _receipt, identity = receive_stock(db, site, 100)
    order_a = make_transfer(db, site, identity, 80)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    transfer_service.start_transfer_task(db, task_a.id)
    db.commit()

    # Force a second protection row the way a buggy code path would: a second
    # task's line with its own protection, bypassing `start_transfer_task`.
    order_b = _second_transfer(db, site, identity, 80)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    db.commit()
    line_b = db.scalar(select(TaskLine).where(TaskLine.task_id == task_b.id))
    db.add(
        TaskTransit(
            task_line_id=line_b.id,
            identity_id=identity.id,
            qty=D("80"),
            quantity_source="FREE",
            from_location_id=site.source.id,
            to_location_id=site.blocked.id,
            state="PENDING",
        )
    )
    db.flush()

    problems = transfer_service.transit_invariant_violations(db)
    assert any(p["invariant"] == "I-C6-protection-exceeds-stock" for p in problems), problems
    db.rollback()


# ---------------------------------------------------------------------------
# F02 — a partially posted task cannot be cancelled directly
# ---------------------------------------------------------------------------


def _partially_posted_task(db, scene, identity):
    """Two lines: the first is posted, the second is still awaiting confirmation."""
    order = transfer_service.create_transfer_order(
        db,
        order_no=uniq("TRP"),
        warehouse_id=scene.warehouse.id,
        lines=[
            {
                "identity_id": identity.id,
                "qty": D(20),
                "from_location_id": scene.source.id,
                "to_location_id": scene.target.id,
            },
            {
                "identity_id": identity.id,
                "qty": D(30),
                "from_location_id": scene.source.id,
                "to_location_id": scene.blocked.id,
            },
        ],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    db.commit()

    # Line 2 has protection but is not confirmed, so posting only line 1 leaves
    # the task in the real "some of it moved" state.
    line_two = db.scalar(
        select(TaskLine).where(TaskLine.task_id == task.id, TaskLine.line_no == 2)
    )
    line_two.state = "in_progress"
    db.commit()
    result = transfer_service.post_transfer_task(db, task.id)
    db.commit()
    assert result["task_state"] == "partially_posted"
    return task


def test_f02_direct_cancel_of_partially_posted_is_refused(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    task = _partially_posted_task(db, site, identity)
    assert stock_at(db, site.target.id) == D("20")

    with pytest.raises(TaskStateError, match="partially_posted"):
        transfer_service.cancel_transfer_task(db, task.id, reason="give up")
    db.rollback()

    # The posted fact and the stock are untouched.
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    assert task.state == "partially_posted"
    assert stock_at(db, site.target.id) == D("20")
    assert stock_at(db, site.source.id) == D("80"), "only line 1 moved"
    line_ids = [ln.id for ln in task.lines]
    pending = db.scalars(
        select(TaskTransit).where(
            TaskTransit.state == "PENDING", TaskTransit.task_line_id.in_(line_ids)
        )
    ).all()
    assert len(pending) == 1, "the unfinished line keeps its protection"


def test_f02_compensation_reverses_and_releases_traceably(db, site):
    _receipt, identity = receive_stock(db, site, 100)
    task = _partially_posted_task(db, site, identity)

    result = transfer_service.compensate_transfer_task(
        db, task.id, reason="wrong destination selected"
    )
    db.commit()

    assert result["task_state"] == "abandoned"
    assert len(result["compensated_lines"]) == 1
    assert len(result["released_protections"]) == 1
    released = result["released_protections"][0]
    assert released["qty"] == "30.0000"
    assert released["quantity_source"] == "FREE"

    # Stock is back where it started; nothing is still protected.
    assert stock_at(db, site.source.id) == D("100")
    assert stock_at(db, site.target.id) == D("0")
    assert inventory_service.protected_free(
        db, location_id=site.source.id, identity_id=identity.id
    ) == D("0")

    # Traceability: the release is recorded on the transit row and in the audit.
    line_ids = [ln.id for ln in task.lines]
    cancelled = db.scalars(
        select(TaskTransit).where(
            TaskTransit.state == "CANCELLED", TaskTransit.task_line_id.in_(line_ids)
        )
    ).all()
    assert cancelled and all("compensated" in (r.close_reason or "") for r in cancelled)
    audit_meta = db.execute(
        __import__("sqlalchemy").text(
            "SELECT sanitized_metadata FROM audit_event WHERE action='move.compensate' "
            "ORDER BY id DESC LIMIT 1"
        )
    ).scalar()
    assert "released_protections" in str(audit_meta)

    # Four rows for the two-row move, netting to zero; history is intact.
    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.identity_id == identity.id,
            StockLedger.movement_type.in_(("transfer", "transfer_compensate")),
        )
    ).all()
    assert len(rows) == 4
    assert sum(r.qty_change for r in rows) == D("0")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_f01_second_task_cannot_protect_the_same_reservation(db, site):
    """Stock 100 with 40 reserved: the reservation can be carried only once.

    The other 60 units are frozen for an investigation, so the reservation is the
    only movable stock. Task A takes it into carriage; task B asking for the same
    40 must be refused — the reserved budget is spent, and there is no free stock
    to fall back on.
    """
    _receipt, identity = receive_stock(db, site, 100)
    reserve(db, site, identity, 40)
    reservation_service.create_hold(
        db,
        scope="location",
        qty=D(60),
        uom="EA",
        reason_code="quality_investigation",
        responsible="qa-lead",
        location_id=site.source.id,
        identity_id=identity.id,
    )
    db.commit()

    order_a = make_transfer(db, site, identity, 40)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    started_a = transfer_service.start_transfer_task(db, task_a.id)
    db.commit()
    assert started_a["transits"][0]["quantity_sources"] == ["RESERVED"]

    capacity = transfer_service.executable_quantity(
        db, location_id=site.source.id, identity_id=identity.id
    )
    assert capacity["reserved_remaining"] == D("40"), "the reservation is still on the books"
    assert capacity["protected_reserved_by_others"] == D("40")
    assert capacity["available_reserved"] == D("0"), (
        "the reservation is already carried by task A and must not be offered again"
    )
    assert capacity["available_free"] == D("0"), "the other 60 units are frozen"

    order_b = _second_transfer(db, site, identity, 40)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    db.commit()
    with pytest.raises(TransitError, match="unprotected"):
        transfer_service.start_transfer_task(db, task_b.id)
    db.rollback()

    # No drift: B has no protection, A keeps its own, stock untouched.
    db.expire_all()
    task_b = db.get(WarehouseTask, task_b.id)
    assert task_b.state == "created"
    assert db.scalar(
        select(func.count())
        .select_from(TaskTransit)
        .where(TaskTransit.task_line_id.in_([ln.id for ln in task_b.lines]))
    ) == 0
    task_a_line = db.scalar(select(TaskLine).where(TaskLine.task_id == task_a.id))
    assert db.scalar(
        select(func.count())
        .select_from(TaskTransit)
        .where(
            TaskTransit.task_line_id == task_a_line.id,
            TaskTransit.quantity_source == "RESERVED",
            TaskTransit.state == "PENDING",
        )
    ) == 1, "exactly one RESERVED protection exists for this reservation"
    assert stock_at(db, site.source.id) == D("100")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_f01_second_task_may_only_use_free_stock(db, site):
    """Boundary stated explicitly: the reservation is spent, the free stock is not."""
    _receipt, identity = receive_stock(db, site, 100)
    reserve(db, site, identity, 40)
    db.commit()

    order_a = make_transfer(db, site, identity, 40)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    transfer_service.start_transfer_task(db, task_a.id)
    db.commit()

    order_b = _second_transfer(db, site, identity, 40)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    started_b = transfer_service.start_transfer_task(db, task_b.id)
    db.commit()

    # The 40 free units are legitimately movable; what must never happen is a
    # second RESERVED protection for the same reservation.
    assert started_b["transits"][0]["quantity_sources"] == ["FREE"]
    reserved_rows = db.scalars(
        select(TaskTransit).where(
            TaskTransit.from_location_id == site.source.id,
            TaskTransit.identity_id == identity.id,
            TaskTransit.quantity_source == "RESERVED",
            TaskTransit.state == "PENDING",
        )
    ).all()
    assert len(reserved_rows) == 1
    assert sum((_dec_qty(r.qty) for r in reserved_rows), D(0)) == D("40")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []


def test_f01_reserved_protection_cannot_double_in_two_tasks(db, site):
    """I-C6 catches two RESERVED protections for one reservation."""
    _receipt, identity = receive_stock(db, site, 100)
    reserve(db, site, identity, 40)
    db.commit()

    order_a = make_transfer(db, site, identity, 40)
    task_a = transfer_service.create_transfer_task(db, order_id=order_a.id)
    transfer_service.start_transfer_task(db, task_a.id)
    db.commit()

    # A buggy path that skipped `executable_quantity` would land here.
    order_b = _second_transfer(db, site, identity, 40)
    task_b = transfer_service.create_transfer_task(db, order_id=order_b.id)
    db.commit()
    line_b = db.scalar(select(TaskLine).where(TaskLine.task_id == task_b.id))
    db.add(
        TaskTransit(
            task_line_id=line_b.id,
            identity_id=identity.id,
            qty=D("40"),
            quantity_source="RESERVED",
            from_location_id=site.source.id,
            to_location_id=site.blocked.id,
            state="PENDING",
        )
    )
    db.flush()

    problems = transfer_service.transit_invariant_violations(db)
    assert any(
        p["invariant"] == "I-C6-reserved-protection-exceeds-reservation"
        for p in problems
    ), problems
    db.rollback()


def test_f01_mixed_reserved_and_free_still_works(db, site):
    """S-15 must keep working: 40 reserved + 60 free on one line."""
    _receipt, identity = receive_stock(db, site, 100)
    reserve(db, site, identity, 40)
    db.commit()

    order = make_transfer(db, site, identity, 100)
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    started = transfer_service.start_transfer_task(db, task.id)
    db.commit()
    assert started["transits"][0]["quantity_sources"] == ["RESERVED", "FREE"]

    rows = db.scalars(
        select(TaskTransit).where(TaskTransit.task_line_id == task.lines[0].id)
    ).all()
    by_source = {r.quantity_source: _dec_qty(r.qty) for r in rows}
    assert by_source == {"RESERVED": D("40"), "FREE": D("60")}

    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    source = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == site.source.id,
            StockBalance.identity_id == identity.id,
        )
    )
    target = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == site.target.id,
            StockBalance.identity_id == identity.id,
        )
    )
    db.refresh(source)
    db.refresh(target)
    assert (source.on_hand, source.reserved) == (D("0"), D("0"))
    assert (target.on_hand, target.reserved) == (D("100"), D("40"))
    assert inventory_service.available(
        db, location_id=site.target.id, identity_id=identity.id
    ).allocatable == D("60")
    # Scoped to this test's warehouse: a shared test database accumulates rows from other
    # modules, and a diagnostic that reports on those is not evidence about this transfer.
    assert transfer_service.transit_invariant_violations(
        db, warehouse_id=site.warehouse.id) == []
