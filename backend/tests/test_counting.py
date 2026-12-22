"""P0004.2-E truth cases: cycle counting (S-08) and scope contention (S-19).

S-08 table: book 50, counted 47.
    initial 50 → freeze 50 → count 47 (only a fact) → review → approve →
    post (−3, ledger row) → close (no freeze left).
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.counting import (
    CountAdjustment,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
)
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.reservation import StockHold
from factoryflow.services import (
    count_service,
    inbound_service,
    inventory_service,
    task_service,
)
from factoryflow.services.count_service import CountError
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def wh(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    warehouse = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, warehouse])
    db.flush()
    warehouse.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=warehouse.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=warehouse.id, code=f"DOCK{u}", name="Dock", kind="dock")
    bin_a = Location(
        warehouse_id=warehouse.id, code=f"BIN-A-{u}", name="A", kind="bulk",
        zone_id=zone.id, pick_sequence=1,
    )
    bin_b = Location(
        warehouse_id=warehouse.id, code=f"BIN-B-{u}", name="B", kind="bulk",
        zone_id=zone.id, pick_sequence=2,
    )
    db.add_all([dock, bin_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    db.add(product)
    db.commit()
    return SimpleNamespace(
        warehouse=warehouse, owner=owner, zone=zone, dock=dock,
        bin_a=bin_a, bin_b=bin_b, product=product,
    )


def stock_into(db, scene, qty: int, location=None) -> InventoryIdentity:
    target = location or scene.bin_a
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
            db, task_id=task.id, line_no=line.line_no, to_location_id=target.id
        )
    task_service.post_task(db, task.id)
    db.commit()
    return db.scalar(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == scene.product.id,
            InventoryIdentity.owner_id == scene.owner.id,
        )
    )


def on_hand(db, location_id: int, identity_id: int) -> Decimal:
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    return D(balance.on_hand) if balance else D(0)


def held(db, location_id: int, identity_id: int) -> Decimal:
    balance = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    return D(balance.held) if balance else D(0)


def grant_for(variance: CountVariance, *, capability="CAP-CNT-005") -> ApprovalGrant:
    return ApprovalGrant(
        grant_id=uniq("g"),
        capability_id=capability,
        approver="duty-manager",
        scope={"variance_id": variance.id, "delta": str(variance.delta), "action": "adjust"},
    )


def test_s08_normal_shortage_adjustment(db, wh):
    identity = stock_into(db, wh, 50)
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")

    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id,
        locations=[wh.bin_a.id], review_threshold=D(1),
    )
    db.commit()
    # Freeze is effective and stock is untouched.
    assert held(db, wh.bin_a.id, identity.id) == D("50")
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")

    result = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(47), command_ref=uniq("cnt"),
        counted_by="counter-1", evidence_ref="scan:BIN-A",
    )
    db.commit()
    # A count is a fact only.
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")
    variance = db.scalar(select(CountVariance).where(CountVariance.count_result_id == result.id))
    assert variance.delta == D("-3")
    assert variance.state == "open"

    count_service.review_variance(
        db, variance.id, reviewed_by="supervisor", reason_code="miscount",
        evidence_ref="photo:47",
    )
    db.commit()
    db.refresh(variance)
    assert variance.state == "reviewed"
    assert variance.reviewed_by == "supervisor"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50"), "review moves nothing"

    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=grant_for(variance), command_ref=uniq("adj")
    )
    db.commit()
    assert adjustment.state == "approved"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50"), "approval is not posting"

    posted = count_service.post_adjustment(db, adjustment.id)
    db.commit()
    assert posted["state"] == "posted"
    assert on_hand(db, wh.bin_a.id, identity.id) == D("47")

    rows = db.scalars(
        select(StockLedger).where(
            StockLedger.identity_id == identity.id,
            StockLedger.movement_type == "count_adjustment",
        )
    ).all()
    assert len(rows) == 1 and rows[0].qty_change == D("-3")

    # Replaying the posting does not adjust twice.
    again = count_service.post_adjustment(db, adjustment.id)
    db.commit()
    assert again["replayed"] is True
    assert on_hand(db, wh.bin_a.id, identity.id) == D("47")

    closed = count_service.close_plan(db, plan.id)
    db.commit()
    assert closed["state"] == "closed"
    assert held(db, wh.bin_a.id, identity.id) == D("0"), "no freeze left behind"
    assert [p for p in count_service.count_invariant_violations(db) if p["invariant"] == "I-E1-delta-mismatch"] == []


def test_s08_approval_rejection_blocks_posting(db, wh):
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    result = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(45), command_ref=uniq("cnt"),
    )
    db.commit()
    variance = db.scalar(select(CountVariance).where(CountVariance.count_result_id == result.id))
    count_service.review_variance(db, variance.id, reviewed_by="sup", accept=False, reason_code="recount-required")
    db.commit()

    with pytest.raises(CountError, match="reviewed first"):
        count_service.approve_adjustment(
            db, variance.id, grant=grant_for(variance), command_ref=uniq("adj")
        )
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")

    # A fresh count (recount) produces a new variance which is then reviewed.
    recount = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(45), command_ref=uniq("cnt2"), recount=True,
    )
    db.commit()
    variance = db.scalar(
        select(CountVariance).where(CountVariance.count_result_id == recount.id)
    )
    count_service.review_variance(db, variance.id, reviewed_by="sup", accept=True, reason_code="miscount")
    db.commit()
    db.refresh(variance)
    with pytest.raises(CountError, match="approval grant"):
        count_service.approve_adjustment(db, variance.id, grant=None, command_ref=uniq("adj"))
    db.rollback()
    with pytest.raises(CountError, match="does not cover"):
        count_service.approve_adjustment(
            db, variance.id, grant=grant_for(variance, capability="CAP-IN-011"),
            command_ref=uniq("adj"),
        )
    db.rollback()
    assert on_hand(db, wh.bin_a.id, identity.id) == D("50")
    assert db.scalar(
        select(func.count())
        .select_from(CountAdjustment)
        .where(CountAdjustment.plan_id == plan.id)
    ) == 0, "no adjustment may exist for this plan"


def test_s08_recount_keeps_both_rounds(db, wh):
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    first = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(47), command_ref=uniq("c1"),
    )
    second = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(49), command_ref=uniq("c2"), recount=True,
    )
    db.commit()
    assert second.round == 2
    db.refresh(first)
    assert first.state == "superseded", "the first pass is kept, not overwritten"
    assert first.counted_qty == D("47")
    assert second.counted_qty == D("49")
    variances = db.scalars(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).all()
    assert len(variances) == 2
    assert [p for p in count_service.count_invariant_violations(db) if p["invariant"] == "I-E1-delta-mismatch"] == []


def test_s08_unexpected_stock_is_a_positive_variance(db, wh):
    """Goods found that the book did not know about (账外货物)."""
    identity = stock_into(db, wh, 50)
    # Stock the book does not know about: same product, different quality state,
    # so it is a distinct identity with no balance row at all.
    orphan = InventoryIdentity(
        product_id=wh.product.id, owner_id=wh.owner.id, uom="EA",
        quality_status="QUARANTINE",
    )
    db.add(orphan)
    db.commit()
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    result = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=orphan.id,
        counted_qty=D(5), command_ref=uniq("cnt"),
    )
    db.commit()
    variance = db.scalar(select(CountVariance).where(CountVariance.count_result_id == result.id))
    assert variance.book_qty == D("0")
    assert variance.delta == D("5")
    assert variance.state == "open"


def test_count_duplicate_event_does_not_double_count(db, wh):
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    ref = uniq("cnt")
    count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(47), command_ref=ref,
    )
    db.commit()
    replay = count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(47), command_ref=ref,
    )
    db.commit()
    assert db.scalar(
        select(func.count()).select_from(CountResult).where(CountResult.plan_id == plan.id)
    ) == 1
    assert db.scalar(
        select(func.count()).select_from(CountVariance).where(CountVariance.plan_id == plan.id)
    ) == 1


def test_out_of_scope_location_is_refused(db, wh):
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    with pytest.raises(CountError, match="not in scope"):
        count_service.record_count(
            db, plan_id=plan.id, location_id=wh.bin_b.id, identity_id=identity.id,
            counted_qty=D(1), command_ref=uniq("cnt"),
        )
    db.rollback()


def test_cancelled_plan_releases_every_freeze(db, wh):
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    assert held(db, wh.bin_a.id, identity.id) == D("50")
    result = count_service.cancel_plan(db, plan.id, reason="wrong area")
    db.commit()
    assert result["state"] == "cancelled"
    assert held(db, wh.bin_a.id, identity.id) == D("0")
    open_holds = db.scalar(
        select(func.count()).select_from(StockHold).where(
            StockHold.location_id == wh.bin_a.id, StockHold.state == "open"
        )
    )
    assert open_holds == 0
    assert [p for p in count_service.count_invariant_violations(db) if p["invariant"] == "I-E1-delta-mismatch"] == []


# ---------------------------------------------------------------------------
# S-19 — concurrent scope acquisition
# ---------------------------------------------------------------------------


def test_s19_two_sessions_cannot_count_the_same_location(engine, wh):
    import threading

    from sqlalchemy.orm import Session as OrmSession

    stock_into(db_wh := OrmSession(engine), wh, 50)
    db_wh.close()
    warehouse_id = wh.warehouse.id
    location_id = wh.bin_a.id

    barrier = threading.Barrier(2)
    outcomes: dict[int, str] = {}
    errors: list[str] = []

    def worker(index: int) -> None:
        session = OrmSession(engine)
        try:
            barrier.wait(timeout=10)
            count_service.create_count_plan(
                session, plan_no=uniq(f"CNT{index}"), warehouse_id=warehouse_id,
                locations=[location_id],
            )
            session.commit()
            outcomes[index] = "opened"
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            outcomes[index] = "refused"
            if "already has an active count plan" not in str(exc):
                errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    assert sorted(outcomes.values()) == ["opened", "refused"], outcomes

    check = OrmSession(engine)
    active = check.scalar(
        select(func.count()).select_from(CountScope).where(
            CountScope.location_id == location_id, CountScope.state == "active"
        )
    )
    assert active == 1, "exactly one active scope may exist"
    # The refused session left neither a task nor a freeze of its own.
    holds = check.scalar(
        select(func.count()).select_from(StockHold).where(
            StockHold.location_id == location_id, StockHold.state == "open"
        )
    )
    assert holds == 1
    assert count_service.count_invariant_violations(check) == []
    check.close()


def test_s19_disjoint_locations_can_be_counted_in_parallel(db, wh):
    stock_into(db, wh, 50)
    plan_a = count_service.create_count_plan(
        db, plan_no=uniq("CNTA"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    plan_b = count_service.create_count_plan(
        db, plan_no=uniq("CNTB"), warehouse_id=wh.warehouse.id, locations=[wh.bin_b.id]
    )
    db.commit()
    assert plan_a.state == "counting" and plan_b.state == "counting"
    assert [p for p in count_service.count_invariant_violations(db) if p["invariant"] == "I-E1-delta-mismatch"] == []


# ---------------------------------------------------------------------------
# E fixes (F package §1)
# ---------------------------------------------------------------------------


def test_e1_close_refuses_unresolved_variances(db, wh):
    """A normal close cannot drop an undecided difference."""
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()
    count_service.record_count(
        db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
        counted_qty=D(47), command_ref=uniq("c"),
    )
    db.commit()

    with pytest.raises(CountError, match="unfinished variance"):
        count_service.close_plan(db, plan.id)
    db.rollback()
    db.refresh(plan)
    assert plan.state == "counting"
    assert held(db, wh.bin_a.id, identity.id) == D("50"), "freeze is kept while undecided"

    # Cancelling is the explicit, audited way to give up on the difference.
    result = count_service.cancel_plan(db, plan.id, reason="difference to be handled later")
    db.commit()
    assert result["state"] == "cancelled"
    assert held(db, wh.bin_a.id, identity.id) == D("0")


def test_e2_release_only_touches_this_plans_holds(db, wh):
    """A plan must not release a freeze it does not own."""
    identity = stock_into(db, wh, 50)
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
    )
    db.commit()

    # An unrelated quality hold placed *before* the count could take the rest.
    # (Placed on a different identity at the same location: the point is that the
    # count must not release someone else's freeze.)
    from factoryflow.services import reservation_service

    foreign_identity = InventoryIdentity(
        product_id=wh.product.id, owner_id=wh.owner.id, uom="EA",
        quality_status="BLOCKED",
    )
    db.add(foreign_identity)
    db.flush()
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    # Real posting, not a hand-written balance row: INV-A3 (ledger sum ==
    # balance) must hold for every fixture too.
    stock_lines = [
        PostingLine(
            location_id=wh.bin_a.id, product_id=wh.product.id, qty_change=D(5),
            uom="EA", movement_type="receipt", identity_id=foreign_identity.id,
            owner_id=wh.owner.id, batch=None,
        )
    ]
    post(db, command_ref=uniq("fx"), payload_hash=compute_payload_hash(stock_lines),
         lines=stock_lines)
    db.commit()
    foreign = reservation_service.create_hold(
        db, scope="location", qty=D(5), uom="EA", reason_code="quality_investigation",
        responsible="qa-lead", location_id=wh.bin_a.id, identity_id=foreign_identity.id,
    )
    db.commit()
    foreign_id = foreign.id

    count_service.cancel_plan(db, plan.id, reason="wrong area")
    db.commit()
    db.expire_all()
    from factoryflow.domain.reservation import StockHold

    still_open = db.get(StockHold, foreign_id)
    assert still_open.state == "open", "another team's hold must survive"
    count_holds = db.scalars(
        select(StockHold).where(StockHold.reason_code == "count_freeze",
                                StockHold.location_id == wh.bin_a.id)
    ).all()
    assert all(h.state != "open" for h in count_holds)
    assert count_service.count_invariant_violations(db) == []


def test_e3_invariant_scopes_to_the_adjustments_own_posting(db, wh):
    """Two counts adjusting the same identity do not create a false I-E3."""
    identity = stock_into(db, wh, 50)

    def run_count(counted: int) -> CountPlan:
        plan = count_service.create_count_plan(
            db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id, locations=[wh.bin_a.id]
        )
        db.commit()
        res = count_service.record_count(
            db, plan_id=plan.id, location_id=wh.bin_a.id, identity_id=identity.id,
            counted_qty=D(counted), command_ref=uniq("c"),
        )
        db.commit()
        variance = db.scalar(select(CountVariance).where(CountVariance.count_result_id == res.id))
        count_service.review_variance(db, variance.id, reviewed_by="sup", reason_code="miscount")
        db.commit()
        db.refresh(variance)
        adjustment = count_service.approve_adjustment(
            db, variance.id, grant=grant_for(variance), command_ref=uniq("adj")
        )
        db.commit()
        count_service.post_adjustment(db, adjustment.id)
        db.commit()
        count_service.close_plan(db, plan.id)
        db.commit()
        return plan

    run_count(47)
    assert on_hand(db, wh.bin_a.id, identity.id) == D("47")
    run_count(45)
    assert on_hand(db, wh.bin_a.id, identity.id) == D("45")
    assert count_service.count_invariant_violations(db) == [], (
        "each adjustment is matched against its own posting command"
    )


# ---------------------------------------------------------------------------
# C-F1 — the location scope outlives a single identity's adjustment
# ---------------------------------------------------------------------------


def _two_lot_scope(db, wh, first: int = 50, second: int = 30):
    """One count scope covering two identities at one location."""
    from factoryflow.services.inbound_service import HuAllocationInput  # noqa: F401

    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=wh.owner.id,
        warehouse_id=wh.warehouse.id,
        lines=[
            InboundLineInput(product_id=wh.product.id, expected_qty=D(first), lot_code="LOT-A"),
            InboundLineInput(product_id=wh.product.id, expected_qty=D(second), lot_code="LOT-B"),
        ],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=wh.dock.id,
    )
    inbound_service.register_arrival(db, receipt.id)
    for line_no, (lot, qty) in enumerate(
        (("LOT-A", first), ("LOT-B", second)), start=1
    ):
        inbound_service.confirm_receipt_line(
            db, receipt_id=receipt.id, line_no=line_no, qty=D(qty),
            command_ref=uniq("c"), lot_code=lot,
        )
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.warehouse.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(
            db, task_id=task.id, line_no=line.line_no, to_location_id=wh.bin_a.id
        )
    task_service.post_task(db, task.id)
    db.commit()
    identities = db.scalars(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == wh.product.id,
            InventoryIdentity.owner_id == wh.owner.id,
        ).order_by(InventoryIdentity.id)
    ).all()
    assert len(identities) == 2
    plan = count_service.create_count_plan(
        db, plan_no=uniq("CNT"), warehouse_id=wh.warehouse.id,
        locations=[wh.bin_a.id],
    )
    db.commit()
    return plan, identities


def _count_and_approve(db, plan, identity, counted, *, location_id: int) -> int:
    """Record, review and approve one identity's difference; returns the adjustment id."""
    result = count_service.record_count(
        db, plan_id=plan.id, location_id=location_id,
        identity_id=identity.id, counted_qty=D(counted), command_ref=uniq("c"),
    )
    db.commit()
    variance = db.scalar(
        select(CountVariance).where(CountVariance.count_result_id == result.id)
    )
    count_service.review_variance(db, variance.id, reviewed_by="sup", reason_code="miscount")
    db.commit()
    db.refresh(variance)
    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=grant_for(variance), command_ref=uniq("adj")
    )
    db.commit()
    return adjustment.id


def wh_location(db, identity) -> int:
    balance = db.scalar(
        select(StockBalance).where(StockBalance.identity_id == identity.id)
    )
    return balance.location_id


def test_cf1_scope_stays_active_until_the_plan_closes(db, wh):
    """LOT-A −5 posted: LOT-B keeps its freeze and the scope stays occupied."""
    plan, identities = _two_lot_scope(db, wh, 50, 30)
    lot_a, lot_b = identities
    location_id = wh.bin_a.id

    def held_for(identity) -> Decimal:
        balance = db.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity.id,
            )
        )
        return D(balance.held) if balance else D(0)

    assert (held_for(lot_a), held_for(lot_b)) == (D("50"), D("30"))

    # First identity: approved and posted (−5).
    adjustment_a = _count_and_approve(db, plan, lot_a, 45, location_id=location_id)
    count_service.post_adjustment(db, adjustment_a)
    db.commit()

    db.expire_all()
    scope = db.scalar(select(CountScope).where(CountScope.plan_id == plan.id))
    assert scope.state == "active", "one identity's adjustment must not free the location"
    assert on_hand(db, location_id, lot_a.id) == D("45")
    assert on_hand(db, location_id, lot_b.id) == D("30")
    assert held_for(lot_a) == D("0"), "this identity's freeze is settled"
    assert held_for(lot_b) == D("30"), "the other identity keeps its freeze"

    # Another plan cannot take the location while the scope is active.
    with pytest.raises(Exception, match="active count plan"):
        count_service.create_count_plan(
            db, plan_no=uniq("CNT2"), warehouse_id=wh.warehouse.id,
            locations=[location_id],
        )
    db.rollback()

    # Second identity: approved and posted (−2).
    adjustment_b = _count_and_approve(db, plan, lot_b, 28, location_id=location_id)
    count_service.post_adjustment(db, adjustment_b)
    db.commit()
    db.expire_all()
    assert on_hand(db, location_id, lot_a.id) == D("45")
    assert on_hand(db, location_id, lot_b.id) == D("28")
    assert held_for(lot_b) == D("0")

    # Closing the plan releases whatever is left and frees the location.
    closed = count_service.close_plan(db, plan.id)
    db.commit()
    assert closed["state"] == "closed"
    db.expire_all()
    scope = db.scalar(select(CountScope).where(CountScope.plan_id == plan.id))
    assert scope.state == "released"
    open_holds = db.scalar(
        select(func.count()).select_from(StockHold).where(
            StockHold.location_id == location_id, StockHold.state == "open"
        )
    )
    assert open_holds == 0, "no orphan freeze after closing"
    assert count_service.count_invariant_violations(db) == []
    assert inbound_service.inbound_invariant_violations(db) == []


def test_cf1_failed_posting_restores_the_freeze(db, wh):
    """The release and the posting share one transaction (C-F1 §5)."""
    plan, identities = _two_lot_scope(db, wh, 50, 30)
    lot_a, lot_b = identities
    location_id = wh.bin_a.id
    adjustment_id = _count_and_approve(db, plan, lot_a, 45, location_id=location_id)

    # Fail after the release, inside the same transaction: an invalid posting row.
    with pytest.raises(Exception):
        count_service.post_adjustment(db, adjustment_id)
        # A duplicate balance key violates uq_stock_balance_identity — a genuine
        # database-level failure after the freeze was released.
        db.execute(
            text(
                "INSERT INTO stock_balance (warehouse_id, location_id, identity_id,"
                " product_id, on_hand, reserved, held, uom, updated_at)"
                " VALUES (:w, :l, :i, :p, 0, 0, 0, 'EA', now())"
            ),
            {"w": wh.warehouse.id, "l": location_id, "i": lot_a.id,
             "p": wh.product.id},
        )
        db.flush()
    db.rollback()

    db.expire_all()
    balance_a = db.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == lot_a.id,
        )
    )
    assert D(balance_a.on_hand) == D("50"), "the adjustment rolled back"
    assert D(balance_a.held) == D("50"), "and so did the freeze release"
    scope = db.scalar(select(CountScope).where(CountScope.plan_id == plan.id))
    assert scope.state == "active"
    adjustment = db.get(CountAdjustment, adjustment_id)
    assert adjustment.state == "approved", "still waiting to be posted"
    assert count_service.count_invariant_violations(db) == []
