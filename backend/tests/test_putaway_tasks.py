"""P0004.2-B truth cases: putaway + the task foundation.

Two specs drive these tests, not the implementation:

**S-01 (putaway)** — demand 200 EA, received to DOCK as two HUs of 100 EA each.
After putaway: DOCK zero, BIN 200, warehouse total still 200, HUs at BIN, task
`posted`, and every movement has a conserving ledger pair plus an audit trail.

**Rejections (P0004.2-B §3)** — capacity exceeded, mixing violated, identity
inconsistent, duplicate confirmation, cancellation after confirmation.

Plus the §1 counter-example: one HU receiving two lots must produce two
allocations, two identities, two ledger rows and two putaway demands.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import (
    PutawayDemand,
    ReceiptHuAllocation,
    ReceiptLine,
)
from factoryflow.domain.masterdata import Owner, Site, StorageStack, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.services import hu_service, inbound_service, task_service
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput
from factoryflow.services.task_service import (
    PlacementError,
    TaskStateError,
)

D = Decimal


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def dc(db):
    """Dock + two bins with different rules, owner, product."""
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, wh])
    db.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(
        warehouse_id=wh.id, code=f"DOCK-{u}", name="Dock", kind="dock",
        zone_id=zone.id, mixing="mixed",
    )
    bin_a = Location(
        warehouse_id=wh.id, code=f"BIN-A-{u}", name="Bin A", kind="bulk",
        zone_id=zone.id, pick_sequence=1, capacity=D(200), capacity_uom="EA",
        mixing="mixed",
    )
    bin_small = Location(
        warehouse_id=wh.id, code=f"BIN-S-{u}", name="Small bin", kind="shelf",
        zone_id=zone.id, pick_sequence=2, capacity=D(10), capacity_uom="EA",
        mixing="mixed",
    )
    bin_single = Location(
        warehouse_id=wh.id, code=f"BIN-1SKU-{u}", name="Single SKU bin", kind="shelf",
        zone_id=zone.id, pick_sequence=3, capacity=D(500), capacity_uom="EA",
        mixing="single_sku",
    )
    frozen_bin = Location(
        warehouse_id=wh.id, code=f"BIN-FROZEN-{u}", name="Stacked bin", kind="bulk",
        zone_id=zone.id, pick_sequence=9, capacity=D(500), capacity_uom="EA",
    )
    db.add_all([dock, bin_a, bin_small, bin_single, frozen_bin])
    db.flush()
    # An inactive stack makes the location unreachable.
    db.add(
        StorageStack(
            location_id=frozen_bin.id, code=f"ST{u}", max_layers=2, active=False
        )
    )
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    other = Product(sku=f"OTH{u}", name="Other widget", uom="EA", owner_id=owner.id)
    db.add_all([product, other])
    db.commit()
    return SimpleNamespace(
        warehouse=wh,
        owner=owner,
        zone=zone,
        dock=dock,
        bin_a=bin_a,
        bin_small=bin_small,
        bin_single=bin_single,
        frozen_bin=frozen_bin,
        product=product,
        other=other,
    )


def receive_into_dock(db, dc, qty=200, *, hus=2) -> tuple:
    """Receive `qty` onto the dock as `hus` handling units."""
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=dc.owner.id,
        warehouse_id=dc.warehouse.id,
        lines=[InboundLineInput(product_id=dc.product.id, expected_qty=D(qty))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db,
        receipt_no=uniq("RCV"),
        inbound_order_id=order.id,
        dock_location_id=dc.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    per = D(qty) / hus
    allocations = []
    for _ in range(hus):
        hu = hu_service.create_hu(
            db, code=uniq("HU"), owner_id=dc.owner.id, warehouse_id=dc.warehouse.id
        )
        allocations.append(HuAllocationInput(hu_id=hu.id, qty=per))
    db.flush()
    inbound_service.confirm_receipt_line(
        db,
        receipt_id=receipt.id,
        line_no=1,
        qty=D(qty),
        command_ref=uniq("cmd"),
        hu_allocations=allocations,
    )
    db.commit()
    return order, receipt, [a.hu_id for a in allocations]


def on_hand_at(db, location_id: int, product_id: int | None = None) -> Decimal:
    from factoryflow.domain.models import Product as _P

    stmt = select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
        StockBalance.location_id == location_id
    )
    if product_id is not None:
        stmt = stmt.where(
            StockBalance.identity_id.in_(
                select(InventoryIdentity.id).where(InventoryIdentity.product_id == product_id)
            )
        )
    return D(db.scalar(stmt) or 0)


def warehouse_total(db, dc, product=None) -> Decimal:
    return inbound_service.on_hand(
        db, warehouse_id=dc.warehouse.id, product_id=(product or dc.product).id
    )


# ---------------------------------------------------------------------------
# S-01 — the putaway loop
# ---------------------------------------------------------------------------


def test_s01_putaway_moves_stock_from_dock_to_bin(db, dc):
    """Demand 200 → two HUs of 100 at DOCK → putaway → BIN 200, DOCK 0."""
    _order, receipt, hu_ids = receive_into_dock(db, dc, 200, hus=2)

    # Before: everything is on the dock, 200 in the warehouse.
    assert on_hand_at(db, dc.dock.id) == D("200")
    assert warehouse_total(db, dc) == D("200")

    tasks = task_service.create_putaway_tasks(
        db, warehouse_id=dc.warehouse.id, actor="clerk"
    )
    assert len(tasks) == 1
    task = tasks[0]
    assert task.state == "created"
    assert len(task.lines) == 2, "one line per received HU"
    assert all(ln.suggested_location_id is not None for ln in task.lines)
    assert all(ln.suggested_location_id != dc.dock.id for ln in task.lines)

    task_service.assign_task(db, task.id, assignee="forklift-1", device="scanner-7")
    task_service.start_task(db, task.id)
    for line in task.lines:
        task_service.confirm_task_line(
            db,
            task_id=task.id,
            line_no=line.line_no,
            to_location_id=dc.bin_a.id,
            evidence=[("scan", f"BIN-A-{dc.bin_a.id}")],
        )
    db.commit()

    # Confirmed is not posted: stock has not moved yet (CAP-TASK-003).
    db.expire_all()
    assert on_hand_at(db, dc.dock.id) == D("200"), "confirmation must not move stock"
    task = db.get(WarehouseTask, task.id)
    assert task.state == "confirmed"
    assert task.confirmed_at is not None
    assert task.posted_at is None

    result = task_service.post_task(db, task.id, actor="system")
    db.commit()
    db.refresh(task)
    assert task.state == "posted"
    assert task.posted_at is not None
    assert len(result["posted_lines"]) == 2

    # After: the truth table.
    assert on_hand_at(db, dc.dock.id) == D("0"), "DOCK must be empty"
    assert on_hand_at(db, dc.bin_a.id) == D("200"), "BIN holds everything"
    assert warehouse_total(db, dc) == D("200"), "total is conserved"

    for hu_id in hu_ids:
        hu = db.get(HandlingUnit, hu_id)
        db.refresh(hu)
        assert hu.location_id == dc.bin_a.id, "HU position follows its content"
        assert hu_service.content_total(db, hu) == D("100")

    # Every movement is a conserving ledger pair with a putaway label.
    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "putaway",
            StockLedger.location_id.in_((dc.dock.id, dc.bin_a.id)),
        )
    ).all()
    assert len(rows) == 4, "2 lines × (−q, +q)"
    assert sum(r.qty_change for r in rows) == D("0"), "conserving"
    assert sum(r.qty_change for r in rows if r.qty_change > 0) == D("200")

    # Audit trail exists for task lifecycle and each line confirmation.
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    task_entities = {str(task.id)} | {str(ln.id) for ln in task.lines}
    actions = [
        row[0]
        for row in db.execute(
            __import__("sqlalchemy").text(
                # entity_id is shared across entity types, so the type must be
                # part of the filter or another table's row with the same number
                # would be counted.
                "SELECT action FROM audit_event WHERE action LIKE 'task.%' "
                "AND ("
                "  (entity_type = 'warehouse_task' AND entity_id = ANY(:task_ids)) OR "
                "  (entity_type = 'task_line' AND entity_id = ANY(:line_ids))"
                ") ORDER BY id"
            ),
            {
                "task_ids": [str(task.id)],
                "line_ids": [str(ln.id) for ln in task.lines],
            },
        ).all()
    ]
    assert "task.created" in actions
    assert "task.assigned" in actions
    assert "task.started" in actions
    assert actions.count("task.line_confirmed") == 2
    assert "task.posted" in actions

    # The receiving demand is closed out.
    demands = db.scalars(
        select(PutawayDemand).where(PutawayDemand.receipt_id == receipt.id)
    ).all()
    assert {d.state for d in demands} == {"done"}

    assert task_service.task_invariant_violations(db) == []
    assert inbound_service.inbound_invariant_violations(db) == []


def test_s01_task_is_executor_neutral(db, dc):
    """The same task works for a person and for an AGV — the Core must not care."""
    receive_into_dock(db, dc, 100, hus=1)
    tasks = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)

    for executor in ("alice", "AGV-03"):
        task = tasks[0]
        task_service.assign_task(db, task.id, assignee=executor)
        task = db.get(WarehouseTask, task.id)
        assert task.assigned_to == executor
    # No branch in the model or service depends on the executor type.
    assert "agv" not in {
        f.name for f in WarehouseTask.__table__.columns
    }
    db.rollback()


# ---------------------------------------------------------------------------
# rejections
# ---------------------------------------------------------------------------


def _task_for(db, dc, qty=200):
    receive_into_dock(db, dc, qty, hus=1)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")
    return task


def test_capacity_overflow_is_refused(db, dc):
    task = _task_for(db, dc, 200)
    with pytest.raises(PlacementError, match="does not fit"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.bin_small.id
        )
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("200"), "a refusal moves nothing"


def test_mixing_violation_is_refused(db, dc):
    """A single-SKU bin refuses a second SKU."""
    receive_into_dock(db, dc, 100, hus=1)
    first = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, first.id, assignee="alice")
    task_service.confirm_task_line(
        db, task_id=first.id, line_no=1, to_location_id=dc.bin_single.id
    )
    task_service.post_task(db, first.id)
    db.commit()
    assert on_hand_at(db, dc.bin_single.id) == D("100")

    # Now a different product wants the same single-SKU bin.
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=dc.owner.id,
        warehouse_id=dc.warehouse.id,
        lines=[InboundLineInput(product_id=dc.other.id, expected_qty=D(50))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=dc.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(50), command_ref=uniq("cmd")
    )
    db.commit()

    second = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, second.id, assignee="alice")
    with pytest.raises(PlacementError, match="may not be mixed"):
        task_service.confirm_task_line(
            db, task_id=second.id, line_no=1, to_location_id=dc.bin_single.id
        )
    db.rollback()
    assert on_hand_at(db, dc.bin_single.id) == D("100")
    assert on_hand_at(db, dc.dock.id) == D("50")


def test_inconsistent_hu_position_is_refused(db, dc):
    """A task that claims the wrong source must be refused, not posted."""
    _order, _receipt, hu_ids = receive_into_dock(db, dc, 100, hus=1)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")

    hu = db.get(HandlingUnit, hu_ids[0])
    hu.location_id = dc.bin_a.id  # someone moved it behind our back
    db.flush()

    with pytest.raises(PlacementError, match="but the task says"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
        )
    db.rollback()


def test_identity_mismatch_between_line_and_hu_is_refused(db, dc):
    """The line must name an identity that the HU actually holds."""
    _order, _receipt, hu_ids = receive_into_dock(db, dc, 100, hus=1)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    other_hu = hu_service.create_hu(
        db, code=uniq("HU"), owner_id=dc.owner.id, warehouse_id=dc.warehouse.id
    )
    db.flush()

    line = task.lines[0]
    line.hu_id = other_hu.id
    other_hu.location_id = line.from_location_id  # position matches, identity does not
    db.flush()

    with pytest.raises(PlacementError, match="not owned by HU"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
        )
    db.rollback()


def test_duplicate_confirmation_is_refused(db, dc):
    task = _task_for(db, dc, 100)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    db.commit()
    with pytest.raises(TaskStateError, match="already confirmed|is confirmed"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
        )
    db.rollback()


def test_cancel_after_confirmation_before_posting_is_allowed(db, dc):
    """The operator's claim is voided; the stock was never moved."""
    task = _task_for(db, dc, 100)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    db.commit()
    assert on_hand_at(db, dc.dock.id) == D("100")

    task_service.cancel_task(db, task.id, reason="pallet damaged in transit")
    db.commit()
    db.refresh(task)
    assert task.state == "cancelled"
    assert task.cancelled_from_state == "confirmed"
    assert task.posted_at is None
    assert on_hand_at(db, dc.dock.id) == D("100"), "nothing moved"
    assert on_hand_at(db, dc.bin_a.id) == D("0")

    # The demand goes back to the pool so the work can be redone.
    demands = db.scalars(select(PutawayDemand)).all()
    assert any(d.state == "pending" for d in demands)
    assert task_service.task_invariant_violations(db) == []


def test_cancel_after_posting_is_refused(db, dc):
    task = _task_for(db, dc, 100)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    task_service.post_task(db, task.id)
    db.commit()
    with pytest.raises(TaskStateError, match="only"):
        task_service.cancel_task(db, task.id, reason="too late")
    db.rollback()


def test_posting_without_confirmation_is_refused(db, dc):
    task = _task_for(db, dc, 100)
    with pytest.raises(TaskStateError, match="no confirmed line"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("100")


def test_dock_is_not_a_putaway_destination(db, dc):
    task = _task_for(db, dc, 100)
    with pytest.raises(PlacementError, match="already the source|putaway goes to"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.dock.id
        )
    db.rollback()


def test_unreachable_stack_is_refused(db, dc):
    task = _task_for(db, dc, 100)
    with pytest.raises(PlacementError, match="inactive stack"):
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=1, to_location_id=dc.frozen_bin.id
        )
    db.rollback()


def test_posting_revalidates_placement(db, dc):
    """Another task filling the bin between confirm and post must be caught."""
    task = _task_for(db, dc, 200)
    # Confirm against a big bin, then shrink the bin before posting.
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    db.commit()
    bin_a = db.get(Location, dc.bin_a.id)
    bin_a.capacity = D(50)  # shrunk by an administrator
    db.flush()
    with pytest.raises(PlacementError, match="does not fit"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("200")


def test_post_is_idempotent_per_line(db, dc):
    task = _task_for(db, dc, 100)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    task_service.post_task(db, task.id)
    db.commit()
    assert on_hand_at(db, dc.bin_a.id) == D("100")

    # A retry of the same task must not move the stock twice.
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    assert task.state == "posted"
    with pytest.raises(TaskStateError):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.bin_a.id) == D("100")


# ---------------------------------------------------------------------------
# §1 counter-example: one HU, two lots
# ---------------------------------------------------------------------------


def test_one_hu_two_lots_stays_two_identities(db, dc):
    """HU-001 carrying LOT-A 30 + LOT-B 20 keeps two allocations and two demands."""
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=dc.owner.id,
        warehouse_id=dc.warehouse.id,
        lines=[InboundLineInput(product_id=dc.product.id, expected_qty=D(50))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db,
        receipt_no=uniq("RCV"),
        inbound_order_id=order.id,
        dock_location_id=dc.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    hu = hu_service.create_hu(
        db, code=uniq("HU-001"), owner_id=dc.owner.id, warehouse_id=dc.warehouse.id
    )
    db.flush()

    inbound_service.confirm_receipt_line(
        db,
        receipt_id=receipt.id,
        line_no=1,
        qty=D(30),
        command_ref=uniq("cmd"),
        lot_code="LOT-A",
        hu_allocations=[HuAllocationInput(hu_id=hu.id, qty=D(30), lot_code="LOT-A")],
    )
    inbound_service.confirm_receipt_line(
        db,
        receipt_id=receipt.id,
        line_no=1,
        qty=D(20),
        command_ref=uniq("cmd"),
        lot_code="LOT-B",
        hu_allocations=[HuAllocationInput(hu_id=hu.id, qty=D(20), lot_code="LOT-B")],
    )
    db.commit()

    line = db.scalar(select(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id))
    allocations = db.scalars(
        select(ReceiptHuAllocation).where(ReceiptHuAllocation.receipt_line_id == line.id)
    ).all()
    assert len(allocations) == 2, "one HU with two lots must not be merged"
    assert {a.qty for a in allocations} == {D("30"), D("20")}
    assert len({a.identity_id for a in allocations}) == 2

    identities = [
        db.get(InventoryIdentity, a.identity_id) for a in allocations
    ]
    assert {i.lot_id is not None for i in identities} == {True}
    assert len({i.lot_id for i in identities}) == 2, "two lot masters"

    ledger = db.scalars(select(StockLedger).where(StockLedger.hu_id == hu.id)).all()
    assert len(ledger) == 2, "one ledger row per identity"
    assert sorted(str(row.qty_change) for row in ledger) == ["20.0000", "30.0000"]

    demands = db.scalars(
        select(PutawayDemand).where(PutawayDemand.receipt_line_id == line.id)
    ).all()
    assert len(demands) == 2
    assert {d.identity_id for d in demands} == {a.identity_id for a in allocations}
    assert all(d.hu_id == hu.id for d in demands)
    assert inbound_service.inbound_invariant_violations(db) == []

    # Putaway keeps them apart too: two task lines, two destinations allowed.
    tasks = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)
    assert len(tasks) == 1
    assert len(tasks[0].lines) == 2
    assert len({ln.identity_id for ln in tasks[0].lines}) == 2


# ---------------------------------------------------------------------------
# five-part evidence across the receiving → putaway loop
# ---------------------------------------------------------------------------


def test_evidence_spans_receipt_and_putaway_task(db, dc):
    """document → task → balance → ledger → audit must agree end to end."""
    import importlib.util
    from pathlib import Path

    tool = Path(__file__).resolve().parents[2] / "tools" / "wms-ops" / "inbound_evidence.py"
    spec = importlib.util.spec_from_file_location("inbound_evidence_b", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    _order, receipt, hu_ids = receive_into_dock(db, dc, 200, hus=2)
    tasks = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)
    task = tasks[0]
    task_service.assign_task(db, task.id, assignee="forklift-1")
    task_service.start_task(db, task.id)
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=dc.bin_a.id
        )
    task_service.post_task(db, task.id)
    db.commit()

    report = module.collect(db, receipt.id)

    # document
    assert report["document"]["state"] in ("receiving", "received")
    # task
    assert len(report["tasks"]) == 1
    task_doc = report["tasks"][0]
    assert task_doc["state"] == "posted"
    assert len(task_doc["lines"]) == 2
    assert all(ln["state"] == "posted" for ln in task_doc["lines"])
    assert all(ln["posted_qty"] == "100.0000" for ln in task_doc["lines"])
    assert all(ln["actual_to_location_id"] == dc.bin_a.id for ln in task_doc["lines"])
    # balance / ledger / audit
    assert sum(D(b["on_hand"]) for b in report["balance"]) == D("200")
    assert report["agrees"]["accepted_equals_ledger_net"] is True
    assert report["agrees"]["tasks_posted"] == 1
    assert {v["state"] for v in report["variances"]} <= {"closed", "accepted", "rejected"}

    # The stock really is in the bin, and the dock is empty: 4 putaway rows that
    # net to zero, two of them moving 100 each way per HU.
    putaway_rows = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "putaway",
            StockLedger.hu_id.in_(hu_ids),
        )
    ).all()
    assert len(putaway_rows) == 4
    assert sum(r.qty_change for r in putaway_rows) == D("0")
    for hu_id in hu_ids:
        hu = db.get(HandlingUnit, hu_id)
        db.refresh(hu)
        assert hu.location_id == dc.bin_a.id


def test_task_invariants_detect_demand_regression(db, dc):
    """I-B4: a posted line whose demand is still claimed is reported."""
    task = _task_for(db, dc, 100)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    task_service.post_task(db, task.id)
    db.commit()
    assert task_service.task_invariant_violations(db) == []

    line = db.scalar(select(TaskLine).where(TaskLine.task_id == task.id))
    demand = db.get(PutawayDemand, line.putaway_demand_id)
    demand.state = "claimed"  # simulate a partial rollback
    db.flush()
    problems = task_service.task_invariant_violations(db)
    assert any(p["invariant"] == "I-B4-demand-not-done" for p in problems)
    db.rollback()


# ---------------------------------------------------------------------------
# F01 — a mixed pallet moves as one unit
# ---------------------------------------------------------------------------


def _mixed_pallet(db, dc, lots=(("LOT-A", 30), ("LOT-B", 20))):
    """Receive several lots onto ONE handling unit at the dock."""
    total = sum(qty for _lot, qty in lots)
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=dc.owner.id,
        warehouse_id=dc.warehouse.id,
        lines=[InboundLineInput(product_id=dc.product.id, expected_qty=D(total))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db,
        receipt_no=uniq("RCV"),
        inbound_order_id=order.id,
        dock_location_id=dc.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    hu = hu_service.create_hu(
        db, code=uniq("HU-001"), owner_id=dc.owner.id, warehouse_id=dc.warehouse.id
    )
    db.flush()
    for lot, qty in lots:
        inbound_service.confirm_receipt_line(
            db,
            receipt_id=receipt.id,
            line_no=1,
            qty=D(qty),
            command_ref=uniq("cmd"),
            lot_code=lot,
            hu_allocations=[HuAllocationInput(hu_id=hu.id, qty=D(qty), lot_code=lot)],
        )
    db.commit()
    return receipt, hu, total


def test_f01_mixed_pallet_moves_whole(db, dc):
    """HU-001 with LOT-A 30 + LOT-B 20 → one move → DOCK 0, BIN 50, both lots."""
    receipt, hu, _total = _mixed_pallet(db, dc)
    assert on_hand_at(db, dc.dock.id) == D("50")

    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    assert len(task.lines) == 2
    assert {ln.identity_id for ln in task.lines} == {
        ln.identity_id for ln in task.lines
    }
    assert len({ln.identity_id for ln in task.lines}) == 2

    task_service.assign_task(db, task.id, assignee="alice")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=dc.bin_a.id
        )
    db.commit()

    result = task_service.post_task(db, task.id)
    db.commit()

    # One HU move covering both identities, not two independent line moves.
    assert len(result["posted_lines"]) == 2
    assert all(item["whole_hu"] is True for item in result["posted_lines"])

    assert on_hand_at(db, dc.dock.id) == D("0"), "DOCK must be empty"
    assert on_hand_at(db, dc.bin_a.id) == D("50"), "BIN holds the whole pallet"
    assert warehouse_total(db, dc) == D("50")

    # Both identities are intact, at the bin, and still on the same HU.
    balances = db.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == dc.bin_a.id)
    ).all()
    assert len(balances) == 2
    assert sorted(str(b.on_hand) for b, _i in balances) == ["20.0000", "30.0000"]
    assert {i.hu_id for _b, i in balances} == {hu.id}

    db.refresh(hu)
    assert hu.location_id == dc.bin_a.id, "HU position is the pallet's real position"
    assert hu_service.content_total(db, hu) == D("50")

    # Every task line is posted — none left behind.
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    assert task.state == "posted"
    assert {ln.state for ln in task.lines} == {"posted"}
    demands = db.scalars(
        select(PutawayDemand).where(PutawayDemand.receipt_id == receipt.id)
    ).all()
    assert {d.state for d in demands} == {"done"}
    assert task_service.task_invariant_violations(db) == []


def test_f01_two_lines_of_one_hu_must_share_a_destination(db, dc):
    """A pallet cannot be put in two places; refuse and ask for a split."""
    _receipt, hu, _total = _mixed_pallet(db, dc)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")

    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=2, to_location_id=dc.bin_single.id
    )
    db.commit()

    with pytest.raises(PlacementError, match="split or repack"):
        task_service.post_task(db, task.id)
    db.rollback()

    # Nothing moved and nothing was marked posted.
    assert on_hand_at(db, dc.dock.id) == D("50")
    assert on_hand_at(db, dc.bin_a.id) == D("0")
    db.expire_all()
    task = db.get(WarehouseTask, task.id)
    assert {ln.state for ln in task.lines} == {"confirmed"}


def test_f01_partial_pallet_coverage_is_refused(db, dc):
    """A task that only names part of the pallet must not move it."""
    _receipt, hu, _total = _mixed_pallet(db, dc)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")

    # Drop one line, as if the work had been planned for only one lot.
    dropped = task.lines[-1]
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=task.lines[0].line_no, to_location_id=dc.bin_a.id
    )
    db.delete(dropped)
    db.commit()

    with pytest.raises(PlacementError, match="split it first|cover"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("50")


def test_f01_hu_capacity_uses_the_whole_pallet(db, dc):
    """A 2-lot pallet must not slip past a bin that fits only one lot."""
    bin_tight = Location(
        warehouse_id=dc.warehouse.id,
        code=f"BIN-TIGHT-{uuid4().hex[:6]}",
        name="Tight bin",
        kind="shelf",
        capacity=D(30),
        capacity_uom="EA",
        mixing="mixed",
    )
    db.add(bin_tight)
    db.commit()

    _receipt, hu, _total = _mixed_pallet(db, dc)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=bin_tight.id
        )
    db.commit()

    # 30 fits, 20 fits, 50 does not — the pallet is checked as a whole.
    with pytest.raises(PlacementError, match="does not fit"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("50")


# ---------------------------------------------------------------------------
# F02 — capacity under two real sessions
# ---------------------------------------------------------------------------


def _single_hu_task(db, dc, qty: int) -> int:
    """Receive `qty` on one HU at the dock and return the confirmed task id."""
    order = inbound_service.create_inbound_order(
        db,
        order_no=uniq("IN"),
        owner_id=dc.owner.id,
        warehouse_id=dc.warehouse.id,
        lines=[InboundLineInput(product_id=dc.product.id, expected_qty=D(qty))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=dc.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    hu = hu_service.create_hu(
        db, code=uniq("HU"), owner_id=dc.owner.id, warehouse_id=dc.warehouse.id
    )
    db.flush()
    inbound_service.confirm_receipt_line(
        db,
        receipt_id=receipt.id,
        line_no=1,
        qty=D(qty),
        command_ref=uniq("cmd"),
        hu_allocations=[HuAllocationInput(hu_id=hu.id, qty=D(qty))],
    )
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    db.commit()
    return task.id


def test_f02_concurrent_posting_cannot_exceed_capacity(engine, dc):
    """Two sessions posting 60 into a 100-capacity bin: at most one may win."""
    import threading

    from sqlalchemy.orm import Session as OrmSession

    setup = OrmSession(engine)
    warehouse_id = dc.warehouse.id
    dock_id = dc.dock.id
    product_id = dc.product.id
    owner_id = dc.owner.id
    # A dedicated 100-capacity bin, empty, so the race is unambiguous.
    tight = Location(
        warehouse_id=warehouse_id,
        code=f"RACE-{uuid4().hex[:6]}",
        name="Race bin",
        kind="bulk",
        capacity=D(100),
        capacity_uom="EA",
        mixing="mixed",
    )
    setup.add(tight)
    setup.flush()
    tight_id = tight.id
    setup.commit()
    scene = SimpleNamespace(
        warehouse=setup.get(Warehouse, warehouse_id),
        owner=setup.get(Owner, owner_id),
        dock=setup.get(Location, dock_id),
        product=setup.get(Product, product_id),
        bin_a=setup.get(Location, tight_id),
    )
    task_a = _single_hu_task(setup, scene, 60)
    task_b = _single_hu_task(setup, scene, 60)
    # Repoint both confirmations at the shared 100-capacity bin.
    from factoryflow.domain.task import TaskLine as _TL

    for task_id in (task_a, task_b):
        line = setup.scalar(select(_TL).where(_TL.task_id == task_id))
        line.actual_to_location_id = tight_id
    setup.commit()
    setup.close()

    barrier = threading.Barrier(2)
    outcomes: dict[int, str] = {}
    errors: list[str] = []

    def worker(task_id: int) -> None:
        session = OrmSession(engine)
        try:
            barrier.wait(timeout=10)
            task_service.post_task(session, task_id)
            session.commit()
            outcomes[task_id] = "posted"
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            outcomes[task_id] = "refused"
            if "does not fit" not in str(exc):
                errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(tid,)) for tid in (task_a, task_b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    assert sorted(outcomes.values()) == ["posted", "refused"], outcomes

    check = OrmSession(engine)
    # Exactly one 60 landed; capacity was never exceeded.
    in_bin = check.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == tight_id
        )
    )
    assert D(in_bin) == D("60"), f"capacity 100 exceeded: {in_bin}"
    dock = check.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == dock_id
        )
    )
    assert D(dock) == D("60"), "the refused session must leave its stock on the dock"

    # The refused task did not drift: still confirmed, nothing posted.
    refused_id = next(t for t, o in outcomes.items() if o == "refused")
    refused = check.get(WarehouseTask, refused_id)
    check.refresh(refused)
    assert refused.state == "confirmed"
    assert all(ln.state == "confirmed" for ln in refused.lines)
    assert all(ln.posted_qty == 0 for ln in refused.lines)
    demands = check.scalars(
        select(PutawayDemand).where(
            PutawayDemand.id.in_([ln.putaway_demand_id for ln in refused.lines])
        )
    ).all()
    assert {d.state for d in demands} == {"claimed"}
    assert task_service.task_invariant_violations(check) == []
    check.close()


def test_f02_capacity_invariant_detects_an_overflow(db, dc):
    """I-B7 reports an over-placed location even if it happened outside a task."""
    task = _task_for(db, dc, 200)
    task_service.confirm_task_line(
        db, task_id=task.id, line_no=1, to_location_id=dc.bin_a.id
    )
    task_service.post_task(db, task.id)
    db.commit()
    assert task_service.task_invariant_violations(db) == []

    bin_a = db.get(Location, dc.bin_a.id)
    bin_a.capacity = D(50)  # someone shrinks the bin below what it holds
    db.flush()
    problems = task_service.task_invariant_violations(db)
    assert any(
        p["invariant"] == "I-B7-capacity-exceeded" and p["location_id"] == dc.bin_a.id
        for p in problems
    )
    db.rollback()


# ---------------------------------------------------------------------------
# C §0 — the mixing rule judges the whole pallet, not one of its lots
# ---------------------------------------------------------------------------


def test_mixed_pallet_rejected_by_single_batch_bin(db, dc):
    """LOT-A 30 + LOT-B 20 is two lots: a single_batch bin must refuse it."""
    bin_batch = Location(
        warehouse_id=dc.warehouse.id,
        code=f"BIN-1LOT-{uuid4().hex[:6]}",
        name="Single lot bin",
        kind="shelf",
        capacity=D(500),
        capacity_uom="EA",
        mixing="single_batch",
    )
    db.add(bin_batch)
    db.commit()

    _receipt, hu, _total = _mixed_pallet(db, dc)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")

    # Confirming is allowed (each line is one lot and the bin is empty); the
    # pallet-level rule fires when the whole pallet is actually moved.
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=bin_batch.id
        )
    db.commit()

    with pytest.raises(PlacementError, match="single_batch|may not be mixed"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, bin_batch.id) == D("0"), "no part of the pallet may land"
    assert on_hand_at(db, dc.dock.id) == D("50")


def test_mixed_pallet_accepted_by_mixed_bin(db, dc):
    """The same pallet is fine where the policy allows it."""
    _receipt, hu, _total = _mixed_pallet(db, dc)
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=dc.bin_a.id
        )
    task_service.post_task(db, task.id)
    db.commit()
    assert on_hand_at(db, dc.bin_a.id) == D("50")
    assert on_hand_at(db, dc.dock.id) == D("0")


def test_pallet_coverage_must_match_each_identity(db, dc):
    """Matching totals with mismatched identities must be refused."""
    _receipt, hu, _total = _mixed_pallet(db, dc)  # LOT-A 30 + LOT-B 20
    task = task_service.create_putaway_tasks(db, warehouse_id=dc.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="alice")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=dc.bin_a.id
        )

    # Point both lines at LOT-A's identity and keep the arithmetic equal (50),
    # which is exactly the mistake a total-only check would wave through.
    line_a, line_b = task.lines
    identity_a = db.get(inventory_models().InventoryIdentity, line_a.identity_id)
    line_b.identity_id = identity_a.id
    line_b.confirmed_qty = D(30) if line_a.confirmed_qty == D(30) else D(20)
    line_a.confirmed_qty = D(50) - line_b.confirmed_qty
    line_a.qty = line_a.confirmed_qty
    line_b.qty = line_b.confirmed_qty
    db.flush()

    with pytest.raises(PlacementError, match="identities|exactly"):
        task_service.post_task(db, task.id)
    db.rollback()
    assert on_hand_at(db, dc.dock.id) == D("50")


def inventory_models():
    from factoryflow.domain import models as m

    return m
