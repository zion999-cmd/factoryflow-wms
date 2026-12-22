"""P0004.3-B — failure, retry, unknown commit, takeover and compensation.

Every scenario runs on real PostgreSQL through the real services; the invariants
are the same ones production uses. B0 tests the acceptance report itself, because
a green report that cannot see a per-location drift would make the rest of this
package meaningless.

Truth is stated before each assertion, taken from the P0004.3-B table (§三–§五),
never inferred from behaviour.
"""

from __future__ import annotations

import importlib.util
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as OrmSession

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.errors import IdempotencyConflict
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.outbound import StagingBinding
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit, TransferOrder
from factoryflow.services import (
    count_service,
    hu_service,
    inbound_service,
    inventory_service,
    outbound_service,
    return_service,
    task_service,
    transfer_service,
)
from factoryflow.services.inbound_service import HuAllocationInput, InboundLineInput
from factoryflow.services.task_service import TaskStateError
from factoryflow.services.transfer_service import TransitError

D = Decimal
REPORT_TOOL = Path(__file__).resolve().parents[2] / "tools" / "wms-ops" / "acceptance_report.py"


def uniq(p: str = "x") -> str:
    return f"{p}-{uuid4().hex[:10]}"


def load_report_module():
    spec = importlib.util.spec_from_file_location("acceptance_report", REPORT_TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def wh(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="WH")
    db.add_all([site, warehouse])
    db.flush()
    warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    staging_zone = Zone(
        warehouse_id=warehouse.id, code=f"ZS{u}", name="Staging", kind="staging"
    )
    db.add_all([zone, staging_zone])
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"D{u}", name="D", kind="dock")
    bin_a = Location(
        warehouse_id=warehouse.id, code=f"BA{u}", name="BA", kind="bulk", zone_id=zone.id
    )
    bin_b = Location(
        warehouse_id=warehouse.id, code=f"BB{u}", name="BB", kind="bulk", zone_id=zone.id
    )
    stage = Location(
        warehouse_id=warehouse.id, code=f"ST{u}", name="ST", kind="staging",
        zone_id=staging_zone.id,
    )
    db.add_all([dock, bin_a, bin_b, stage])
    db.flush()
    product = Product(sku=f"P{u}", name="P", uom="EA", owner_id=owner.id,
                      batch_tracked=True)
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=warehouse, owner=owner, zone=zone, dock=dock,
        bin_a=bin_a, bin_b=bin_b, stage=stage, product=product,
    )


def receive(db, wh, qty=100, *, hu: bool = False):
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[InboundLineInput(product_id=wh.product.id, expected_qty=D(qty),
                                lot_code="L-1")],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    unit = None
    allocations = None
    if hu:
        unit = hu_service.create_hu(
            db, code=uniq("HU"), owner_id=wh.owner.id, warehouse_id=wh.warehouse.id
        )
        db.flush()
        allocations = [HuAllocationInput(hu_id=unit.id, qty=D(qty), lot_code="L-1")]
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty),
        command_ref=uniq("c"), lot_code="L-1", hu_allocations=allocations,
    )
    db.commit()
    return order, receipt, unit


def receive_with_headroom(db, wh, demand: int = 200, first: int = 100):
    """Receive part of a larger demand so later confirmations still have budget."""
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[InboundLineInput(product_id=wh.product.id, expected_qty=D(demand),
                                lot_code="L-1")],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(first), command_ref=uniq("c"),
        lot_code="L-1",
    )
    db.commit()
    return order, receipt


def putaway(db, wh, to=None):
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="forklift")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no,
            to_location_id=(to or wh.bin_a).id,
        )
    task_service.post_task(db, task.id)
    db.commit()
    return task


def stock_in_bin(db, wh, qty=100, *, hu: bool = False):
    _o, _r, unit = receive(db, wh, qty, hu=hu)
    putaway(db, wh)
    identity = db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.owner_id == wh.owner.id,
        )
    )
    return identity, unit


def on_hand(db, location_id, identity_id):
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    return D(balance.on_hand) if balance else D(0)


def ledger_rows_for(db, identity_id):
    return db.scalars(
        select(StockLedger).where(StockLedger.identity_id == identity_id)
    ).all()


def violations_touching(db, *, identity_ids=(), location_ids=()) -> list[dict]:
    """Only the violations that name this scenario's identities/locations.

    The invariant families scan the whole database, so on a shared test database
    they legitimately see other scenarios' transient rows; the report marks that
    as `invariant_scope: global`. A scenario-local assertion must therefore filter.
    """
    # The same integer can denote an unrelated location and identity.
    # Include indirect findings keyed only by this movement's task or transit.
    lines = select(TaskLine.id, TaskLine.task_id).where(
        TaskLine.identity_id.in_(identity_ids) | TaskLine.from_location_id.in_(location_ids)
        | TaskLine.suggested_location_id.in_(location_ids) | TaskLine.actual_to_location_id.in_(location_ids))
    pairs = db.execute(lines).all()
    line_ids = {row.id for row in pairs}
    transits = db.scalars(select(TaskTransit.id).where(
        TaskTransit.task_line_id.in_(line_ids) | TaskTransit.identity_id.in_(identity_ids)
        | TaskTransit.from_location_id.in_(location_ids) | TaskTransit.to_location_id.in_(location_ids)))
    keys = {"identity_id": set(identity_ids), "location_id": set(location_ids),
            "task_line_id": line_ids, "task_id": {row.task_id for row in pairs},
            "task_transit_id": set(transits)}
    return [p for p in violations(db) if _touches(p, keys)]


def _touches(problem, keys):
    for name, value in problem.items():
        for key, ids in keys.items():
            if (name == key or name.endswith("_" + key)) and value in ids:
                return True
    return False


def test_recovery_scope_distinguishes_identity_location_and_indirect_evidence():
    keys = {"identity_id": {1359}, "location_id": {5878, 5879}, "task_line_id": {5},
            "task_id": {6}, "task_transit_id": {7}}
    assert not _touches({"identity_id": 761, "location_id": 1359, "reserved": "18.0000"}, keys)
    assert not _touches({"identity_id": 5879, "task_id": 1359, "on_hand": 5878}, keys)
    for field, value in (("identity_id", 1359), ("location_id", 5878), ("hu_location_id", 5879),
                         ("task_line_id", 5), ("task_id", 6), ("task_transit_id", 7)):
        assert _touches({field: value}, keys)


def violations(db) -> list[dict]:
    return (
        task_service.task_invariant_violations(db)
        + transfer_service.transit_invariant_violations(db)
        + outbound_service.outbound_invariant_violations(db)
        + count_service.count_invariant_violations(db)
        + return_service.reverse_invariant_violations(db)
        + inventory_service.invariant_violations(db)
    )


# ---------------------------------------------------------------------------
# B0-1 — the acceptance report must catch a per-key drift
# ---------------------------------------------------------------------------


def test_b0_1_report_fails_on_offsetting_drift(db, wh):
    """Two locations drift by −10/+10: the total matches, the report must not."""
    identity, _unit = stock_in_bin(db, wh, 100)
    # Move 20 to BIN-B so both rows exist and the drift is expressible per key.
    from factoryflow.services import transfer_service as ts

    order = ts.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(20),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = ts.create_transfer_task(db, order_id=order.id)
    ts.start_transfer_task(db, task.id)
    ts.confirm_transfer_line(db, task_id=task.id, line_no=1)
    ts.post_transfer_task(db, task.id)
    db.commit()

    report = load_report_module()
    clean = report.build(db, wh.warehouse.id)
    assert clean["balances"]["agrees"] is True, clean["balances"]
    assert clean["balances"]["drift_count"] == 0

    # Inject the defect the global total cannot see: the two rows move in
    # opposite directions, so the sum is unchanged.
    db.execute(
        text("UPDATE stock_balance SET on_hand = on_hand - 10 WHERE location_id = :l AND identity_id = :i"),
        {"l": wh.bin_a.id, "i": identity.id},
    )
    db.execute(
        text("UPDATE stock_balance SET on_hand = on_hand + 10 WHERE location_id = :l AND identity_id = :i"),
        {"l": wh.bin_b.id, "i": identity.id},
    )
    db.flush()
    db.expire_all()

    dirty = report.build(db, wh.warehouse.id)
    assert dirty["balances"]["totals_agree"] is True, "the global total still matches"
    assert dirty["balances"]["agrees"] is False, "a per-key drift must fail the report"
    assert dirty["ok"] is False
    assert dirty["balances"]["drift_count"] == 2
    keys = {(row["location_id"], row["identity_id"]) for row in dirty["balances"]["drift"]}
    assert len(keys) == 2, "the drift is reported per (location_id, identity_id)"
    kinds = {row["kind"] for row in dirty["balances"]["drift"]}
    assert kinds == {"per_key_drift"}
    # The report names the offending keys, not just a count.
    names = {row["location_id"] for row in dirty["balances"]["drift"]}
    assert names == {wh.bin_a.id, wh.bin_b.id}
    db.rollback()


def test_b0_1_report_detects_balance_without_ledger(db, wh):
    """A balance row with no ledger behind it is a drift, whatever the total says."""
    identity, _unit = stock_in_bin(db, wh, 40)
    db.execute(
        text(
            "INSERT INTO stock_balance (warehouse_id, location_id, identity_id, product_id,"
            " on_hand, reserved, held, uom, updated_at)"
            " VALUES (:w, :l, :i, :p, 7, 0, 0, 'EA', now())"
        ),
        {"w": wh.warehouse.id, "l": wh.bin_b.id, "i": identity.id, "p": wh.product.id},
    )
    db.flush()
    db.expire_all()

    report = load_report_module()
    built = report.build(db, wh.warehouse.id)
    kinds = {row["kind"] for row in built["balances"]["drift"]}
    assert "balance_without_ledger" in kinds
    assert built["balances"]["agrees"] is False
    db.rollback()


# ---------------------------------------------------------------------------
# B0-2 — warehouse scope
# ---------------------------------------------------------------------------


def test_b0_2_report_scopes_to_one_warehouse(db, wh):
    """WH1's report must not include WH2's stock, reservations or freezes."""
    identity, _unit = stock_in_bin(db, wh, 100)

    u = uuid4().hex[:8]
    other = Warehouse(code=f"WH2-{u}", name="WH2")
    db.add(other)
    db.flush()
    other_zone = Zone(warehouse_id=other.id, code=f"ZO{u}", name="Z", kind="bulk")
    db.add(other_zone)
    db.flush()
    other_bin = Location(
        warehouse_id=other.id, code=f"OB{u}", name="OB", kind="bulk", zone_id=other_zone.id
    )
    db.add(other_bin)
    db.flush()
    other_identity = InventoryIdentity(
        product_id=wh.product.id, owner_id=wh.owner.id, uom="EA",
        quality_status="QUARANTINE",
    )
    db.add(other_identity)
    db.flush()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    lines = [
        PostingLine(
            location_id=other_bin.id, product_id=wh.product.id, qty_change=D(30),
            uom="EA", movement_type="receipt", identity_id=other_identity.id,
            owner_id=wh.owner.id, batch=None,
        )
    ]
    post(db, command_ref=uniq("fx2"), payload_hash=compute_payload_hash(lines),
         lines=lines)
    from factoryflow.services import reservation_service

    reservation_service.create_hold(
        db, scope="location", qty=D(30), uom="EA", reason_code="quality_investigation",
        responsible="qa", location_id=other_bin.id, identity_id=other_identity.id,
    )
    db.commit()

    report = load_report_module()
    mine = report.build(db, wh.warehouse.id)
    theirs = report.build(db, other.id)

    assert mine["reservation_freeze_transit"]["open_holds"] == 0
    assert theirs["reservation_freeze_transit"]["open_holds"] == 1
    assert D(mine["balances"]["balance_sum"]) == D("100")
    assert D(theirs["balances"]["balance_sum"]) == D("30")
    assert mine["reservation_freeze_transit"]["warehouse_scope"] == wh.warehouse.id
    # Invariants are global by nature; the report says so instead of implying scope.
    assert mine["invariant_scope"] == "global"
    assert mine["balances"]["agrees"] is True


# ---------------------------------------------------------------------------
# B1 — duplicate and conflicting commands
# ---------------------------------------------------------------------------


def test_b1_duplicate_receipt_does_not_double_stock(db, wh):
    order, receipt = receive_with_headroom(db, wh, 200, 100)
    identity_id = db.scalar(
        select(InventoryIdentity.id).where(InventoryIdentity.product_id == wh.product.id)
    )
    before = ledger_rows_for(db, identity_id)
    ref = uniq("dup")
    result = inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=ref, lot_code="L-1",
    )
    db.commit()
    replay = inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=ref, lot_code="L-1",
    )
    db.commit()
    assert result.replayed is False and replay.replayed is True
    identity_id = db.scalar(select(InventoryIdentity.id).where(
        InventoryIdentity.product_id == wh.product.id))
    rows = ledger_rows_for(db, identity_id)
    assert len(rows) == len(before) + 1, "one confirmation, one ledger row"
    assert D(sum(r.qty_change for r in rows)) == D("110")


def test_b1_same_key_different_payload_is_refused(db, wh):
    order, receipt = receive_with_headroom(db, wh, 200, 100)
    ref = uniq("k")
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=ref, lot_code="L-1",
    )
    db.commit()
    with pytest.raises(IdempotencyConflict):
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=1, qty=D(9), command_ref=ref, lot_code="L-1",
        )
    db.rollback()
    identity_id = db.scalar(select(InventoryIdentity.id).where(
        InventoryIdentity.product_id == wh.product.id))
    assert D(sum(r.qty_change for r in ledger_rows_for(db, identity_id))) == D("105")


def test_b1_confirmed_putaway_interrupted_before_posting_changes_nothing(db, wh):
    receive(db, wh, 100, hu=True)
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="forklift")
    identity_id = db.scalar(select(InventoryIdentity.id).where(
        InventoryIdentity.product_id == wh.product.id))
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=wh.bin_a.id
        )
    db.commit()
    # Confirmed but not posted: the dock still holds everything.
    assert on_hand(db, wh.dock.id, identity_id) == D("100")
    assert on_hand(db, wh.bin_a.id, identity_id) == D("0")
    assert D(sum(r.qty_change for r in ledger_rows_for(db, identity_id))) == D("100")
    db.refresh(task)
    assert task.state == "confirmed"
    assert task.posted_at is None


def test_b1_transfer_interrupted_does_not_conclude_arrival(db, wh):
    identity, _unit = stock_in_bin(db, wh, 100)
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(100),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.mark_exception(db, task.id, reason_code="device_fault")
    db.commit()

    report = transfer_service.diagnose_stalled(db, task.id)
    assert report["concludes_arrival"] is False and report["concludes_loss"] is False
    line_ids = [ln.id for ln in task.lines]
    transit = db.scalars(
        select(TaskTransit).where(
            TaskTransit.state == "PENDING", TaskTransit.task_line_id.in_(line_ids)
        )
    ).all()
    assert len(transit) == 1, "protection stays while the outcome is unknown"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("100")
    assert on_hand(db, wh.bin_b.id, identity.id) == D("0")
    assert violations_touching(
        db, identity_ids=[identity.id], location_ids=[wh.bin_a.id, wh.bin_b.id]
    ) == []


def test_b1_takeover_then_duplicate_confirm_posts_once(db, wh):
    identity, _unit = stock_in_bin(db, wh, 60)
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(60),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task_service.assign_task(db, task.id, assignee="AGV-01")
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.mark_exception(db, task.id, reason_code="device_fault")
    db.commit()
    transfer_service.takeover_task(
        db, task.id, from_actor="AGV-01", to_actor="alice",
        reason="verified on site", evidence=[("manual", "pallet at BIN-B")],
    )
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    db.commit()
    with pytest.raises(TaskStateError):
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    db.rollback()
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    assert on_hand(db, wh.bin_b.id, identity.id) == D("60")
    arrivals = [
        row
        for row in ledger_rows_for(db, identity.id)
        if row.movement_type == "transfer" and row.location_id == wh.bin_b.id
    ]
    assert len(arrivals) == 1, "one effective posting despite the takeover"
    assert violations_touching(
        db, identity_ids=[identity.id], location_ids=[wh.bin_a.id, wh.bin_b.id]
    ) == []


def test_b1_pick_then_failed_shipment_keeps_stage_consistent(db, wh):
    identity, _unit = stock_in_bin(db, wh, 100)
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(40), "lot_code": "L-1"}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    pick = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, pick.id, assignee="picker")
    for line in pick.lines:
        outbound_service.confirm_pick_line(db, task_id=pick.id, line_no=line.line_no)
    db.commit()
    outbound_service.post_pick_task(db, pick.id)
    db.commit()

    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(40)}],
    )
    db.commit()
    # The shipment fails before posting (cancelled at the carrier boundary).
    db.get(type(shipment), shipment.id).state = "cancelled"
    db.commit()

    assert on_hand(db, wh.stage.id, identity.id) == D("40"), "staged stock stays"
    db.refresh(binding)
    assert (binding.qty, binding.shipped_qty) == (D("40"), D("0"))
    local = [
        problem
        for problem in outbound_service.outbound_invariant_violations(db)
        if str(binding.id) in {str(v) for v in problem.values()}
    ]
    assert local == []


def test_b1_approved_count_adjustment_without_posting_leaves_no_ledger(db, wh):
    identity, _unit = stock_in_bin(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    result = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(45), command_ref=uniq("c"),
    )
    db.commit()
    from factoryflow.domain.counting import CountVariance

    variance = db.scalar(
        select(CountVariance).where(CountVariance.count_result_id == result.id)
    )
    count_service.review_variance(db, variance.id, reviewed_by="sup", reason_code="miscount")
    db.commit()
    db.refresh(variance)
    grant = ApprovalGrant(
        grant_id=uniq("g"), capability_id="CAP-CNT-005", approver="qa",
        scope={"variance_id": variance.id, "delta": str(variance.delta), "action": "adjust"},
    )
    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=grant, command_ref=uniq("adj")
    )
    db.commit()

    # Approved, not posted: no adjustment ledger row, stock unchanged.
    assert adjustment.state == "approved"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")
    assert [
        r for r in ledger_rows_for(db, identity.id)
        if r.movement_type == "count_adjustment"
    ] == []
    with pytest.raises(Exception, match="not yet posted|unfinished variance"):
        count_service.close_plan(db, plan.id)
    db.rollback()


def test_b1_duplicate_return_receipt_is_idempotent(db, wh):
    _identity, _unit = stock_in_bin(db, wh, 100)
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(30), "lot_code": "L-1"}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    pick = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, pick.id, assignee="p")
    for line in pick.lines:
        outbound_service.confirm_pick_line(db, task_id=pick.id, line_no=line.line_no)
    db.commit()
    outbound_service.post_pick_task(db, pick.id)
    db.commit()
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(30)}],
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()

    ret = return_service.create_return_order(
        db, order_no=uniq("RET"), warehouse_id=wh.warehouse.id, owner_id=wh.owner.id,
        shipment_id=shipment.id,
        lines=[{"product_id": wh.product.id, "qty": D(10),
                "shipment_line_id": shipment.lines[0].id}],
    )
    db.commit()
    ref = uniq("RR")
    first = return_service.receive_return(
        db, return_order_id=ret.id, receipt_no=ref, location_id=wh.dock.id,
        lines=[{"line_no": 1, "qty": D(10), "lot_code": "L-1"}], command_ref=uniq("c1"),
    )
    db.commit()
    again = return_service.receive_return(
        db, return_order_id=ret.id, receipt_no=ref, location_id=wh.dock.id,
        lines=[{"line_no": 1, "qty": D(10), "lot_code": "L-1"}], command_ref=uniq("c2"),
    )
    db.commit()
    assert first["replayed"] is False and again["replayed"] is True
    returned = db.scalars(
        select(StockLedger).where(
            StockLedger.movement_type == "return_receipt",
            StockLedger.location_id == wh.dock.id,
        )
    ).all()
    assert sum((r.qty_change for r in returned), D(0)) == D("10")
    local = [
        problem
        for problem in return_service.reverse_invariant_violations(db)
        if str(ret.id) in {str(v) for v in problem.values()}
    ]
    assert local == []


def test_b1_shipped_order_cannot_be_cancelled(db, wh):
    identity, _unit = stock_in_bin(db, wh, 50)
    order = outbound_service.create_outbound_order(
        db, order_no=uniq("OUT"), warehouse_id=wh.warehouse.id,
        owner_id=wh.owner.id,
        lines=[{"product_id": wh.product.id, "qty": D(20), "lot_code": "L-1"}],
        staging_location_id=wh.stage.id,
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=uniq("a"))
    db.commit()
    outbound_service.reserve_order(db, order_id=order.id, command_ref=uniq("r"))
    db.commit()
    pick = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=wh.stage.id
    )
    task_service.assign_task(db, pick.id, assignee="p")
    for line in pick.lines:
        outbound_service.confirm_pick_line(db, task_id=pick.id, line_no=line.line_no)
    db.commit()
    outbound_service.post_pick_task(db, pick.id)
    db.commit()
    binding = db.scalar(
        select(StagingBinding).where(StagingBinding.outbound_line_id == order.lines[0].id)
    )
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=uniq("SHP"),
        lines=[{"binding_id": binding.id, "qty": D(20)}],
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()

    from factoryflow.services.outbound_service import OutboundError

    with pytest.raises(OutboundError, match="shipped quantity"):
        outbound_service.cancel_outbound_order(db, order.id, reason="customer changed mind")
    db.rollback()
    db.refresh(shipment)
    assert shipment.state == "shipped", "a shipment is reversed by a return, not a cancel"


# ---------------------------------------------------------------------------
# B2 — transaction failure and unknown commit
# ---------------------------------------------------------------------------


def test_b2_pre_commit_failure_rolls_back_every_fact(db, wh):
    """A constraint violation inside the transaction leaves nothing behind."""
    identity, _unit = stock_in_bin(db, wh, 50)
    before_rows = len(ledger_rows_for(db, identity.id))
    before_balance = on_hand(db, wh.bin_a.id, identity.id)

    order_no = uniq("TR-ROLLBACK")
    with pytest.raises(Exception):
        order = transfer_service.create_transfer_order(
            db, order_no=order_no, warehouse_id=wh.warehouse.id,
            lines=[{"identity_id": identity.id, "qty": D(50),
                    "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
        )
        task = transfer_service.create_transfer_task(db, order_id=order.id)
        transfer_service.start_transfer_task(db, task.id)
        transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
        transfer_service.post_transfer_task(db, task.id)
        # Fail after the posting, inside the same transaction.
        db.execute(
            text("INSERT INTO stock_balance (warehouse_id, location_id, identity_id,"
                 " product_id, on_hand, reserved, held, uom, updated_at)"
                 " VALUES (:w, :l, :i, :p, -1, 0, 0, 'EA', now())"),
            {"w": wh.warehouse.id, "l": wh.bin_a.id, "i": identity.id,
             "p": wh.product.id},
        )
        db.flush()
    db.rollback()

    db.expire_all()
    assert on_hand(db, wh.bin_a.id, identity.id) == before_balance
    assert on_hand(db, wh.bin_b.id, identity.id) == D("0")
    assert len(ledger_rows_for(db, identity.id)) == before_rows
    # Verified by the unique business number, not by a widened filter: the failed
    # transaction must leave no order, no task and no task line behind.
    assert db.scalar(
        select(func.count()).select_from(TransferOrder).where(
            TransferOrder.order_no == order_no
        )
    ) == 0, "the rolled-back transfer order must not exist"
    assert db.scalar(
        select(func.count()).select_from(WarehouseTask).where(
            WarehouseTask.state == "posted",
            WarehouseTask.kind == "transfer",
            WarehouseTask.warehouse_id == wh.warehouse.id,
        )
    ) == 0, "no posted transfer task survived the rollback"
    orphan_lines = db.scalar(
        select(func.count())
        .select_from(TaskLine)
        .where(
            TaskLine.state == "posted",
            TaskLine.from_location_id.in_((wh.bin_a.id, wh.bin_b.id)),
        )
    )
    assert orphan_lines == 0, "no posted task line survived the rollback"
    assert violations_touching(
        db, identity_ids=[identity.id], location_ids=[wh.bin_a.id, wh.bin_b.id]
    ) == []


def test_b2_unknown_commit_retry_recognises_the_fact(db, wh):
    """Commit succeeded, caller saw no response: a retry must not duplicate."""
    order, receipt = receive_with_headroom(db, wh, 100, 50)
    ref = uniq("unk")
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=ref, lot_code="L-1",
    )
    db.commit()  # committed, but imagine the response was lost

    # Same business identity retried: recognised, nothing new.
    replay = inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=ref, lot_code="L-1",
    )
    db.commit()
    assert replay.replayed is True
    identity_id = db.scalar(select(InventoryIdentity.id).where(
        InventoryIdentity.product_id == wh.product.id))
    receipts = [
        r for r in ledger_rows_for(db, identity_id) if r.movement_type == "receipt"
    ]
    assert sum((r.qty_change for r in receipts), D(0)) == D("60"), "50 + 10, once"

    # A different payload under the same identity is a conflict, not a replay.
    with pytest.raises(IdempotencyConflict):
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=1, qty=D(11), command_ref=ref,
            lot_code="L-1",
        )
    db.rollback()
    assert sum(
        (r.qty_change for r in ledger_rows_for(db, identity_id) if r.movement_type == "receipt"),
        D(0),
    ) == D("60")


# ---------------------------------------------------------------------------
# B3 — compensation
# ---------------------------------------------------------------------------


def test_b3_posted_move_is_reversed_by_a_new_conserving_movement(db, wh):
    identity, _unit = stock_in_bin(db, wh, 80)
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(80),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    transfer_service.confirm_transfer_line(db, task_id=task.id, line_no=1)
    transfer_service.post_transfer_task(db, task.id)
    db.commit()

    original = [
        r for r in ledger_rows_for(db, identity.id)
        if r.movement_type in ("transfer", "transfer_compensate")
    ]
    result = transfer_service.compensate_transfer_task(
        db, task.id, reason="wrong destination"
    )
    db.commit()
    assert result["compensated_lines"] and result["task_state"] == "abandoned"

    rows = [
        r for r in ledger_rows_for(db, identity.id)
        if r.movement_type in ("transfer", "transfer_compensate")
    ]
    assert len(rows) == len(original) + 2, "the reversal adds rows, it deletes none"
    assert sum((r.qty_change for r in rows), D(0)) == D("0")
    assert on_hand(db, wh.bin_a.id, identity.id) == D("80")
    assert on_hand(db, wh.bin_b.id, identity.id) == D("0")

    # The compensation names the original task and reason in the audit trail.
    audit = db.execute(
        text(
            "SELECT sanitized_metadata FROM audit_event WHERE action = 'move.compensate'"
            " ORDER BY id DESC LIMIT 1"
        )
    ).scalar()
    assert "wrong destination" in str(audit)
    posted_audit = db.execute(
        text(
            "SELECT count(*) FROM audit_event WHERE action = 'transfer.post'"
            " AND entity_type = 'warehouse_task' AND entity_id = :i"
        ),
        {"i": str(task.id)},
    ).scalar()
    assert posted_audit == 1, "the original posting fact is still there"
    assert violations_touching(
        db, identity_ids=[identity.id], location_ids=[wh.bin_a.id, wh.bin_b.id]
    ) == []


def test_b3_failed_compensation_leaves_no_partial_state(db, wh):
    """A compensation that cannot run changes nothing and says why."""
    identity, _unit = stock_in_bin(db, wh, 40)
    order = transfer_service.create_transfer_order(
        db, order_no=uniq("TR"), warehouse_id=wh.warehouse.id,
        lines=[{"identity_id": identity.id, "qty": D(40),
                "from_location_id": wh.bin_a.id, "to_location_id": wh.bin_b.id}],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    transfer_service.start_transfer_task(db, task.id)
    # Not confirmed, not posted: there is nothing to compensate.
    with pytest.raises(TaskStateError, match="only posted work"):
        transfer_service.compensate_transfer_task(db, task.id, reason="too early")
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("40")
    assert on_hand(db, wh.bin_b.id, identity.id) == D("0")
    assert violations_touching(
        db, identity_ids=[identity.id], location_ids=[wh.bin_a.id, wh.bin_b.id]
    ) == []
