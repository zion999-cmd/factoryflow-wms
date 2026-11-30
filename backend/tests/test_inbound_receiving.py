"""P0004.2-A receiving truth cases.

Written against **independent business truth**, not against the implementation:
S-02 (partial / over / short receipt), S-01 (receiving step) and S-03 (mixed HU)
are the specification. Expected values come from the domain documents first;
the code is checked against them, never the other way round.

Cases (P0004.2-A §4):
  A  normal split        100 → 60 + 40, idempotent replay
  B  over-receipt refused 100 → 60 + 55, reject 15
  C  over-receipt accepted 100 → 60 + 55, accept 15
  D  short-receipt closed 100 → 80
  E  one line, two HUs   200 → 100 + 100
Plus the mandated negatives: loose stock, incompatible HU, wrong batch,
wrong UOM, duplicate receipt, rollback, unauthorised acceptance, conservation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import (
    InboundOrder,
    PutawayDemand,
    Receipt,
    ReceiptHuAllocation,
    ReceiptLine,
    ReceiptVariance,
)
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Warehouse
from factoryflow.services import (
    hu_service,
    inbound_service,
    masterdata_service,
    standard_seed,
)
from factoryflow.services.inbound_service import (
    HuAllocationInput,
    InboundLineInput,
    InboundStateError,
    ReceiptRuleError,
)
from factoryflow.errors import ValidationError

D = Decimal


def uniq(prefix: str = "x") -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def yard(db):
    """Warehouse with a dock (receiving), a storage location, an owner, products."""
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    db.add_all([site, wh])
    db.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    other_owner = Owner(code=f"OX{u}", name="Other owner")
    db.add_all([owner, other_owner])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(
        warehouse_id=wh.id, code=f"DOCK-{u}", name="Dock", kind="dock", zone_id=zone.id
    )
    storage = Location(
        warehouse_id=wh.id, code=f"ST-{u}", name="Storage", kind="bulk", zone_id=zone.id
    )
    db.add_all([dock, storage])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    batch_product = Product(
        sku=f"BATCH{u}", name="Batch widget", uom="EA", owner_id=owner.id, batch_tracked=True
    )
    db.add_all([product, batch_product])
    db.commit()
    return SimpleNamespace(
        warehouse=wh,
        owner=owner,
        other_owner=other_owner,
        zone=zone,
        dock=dock,
        storage=storage,
        product=product,
        batch_product=batch_product,
    )


def make_order(session, yard, qty=100, *, product=None, lot=None, no=None) -> InboundOrder:
    order = inbound_service.create_inbound_order(
        session,
        order_no=no or uniq("IN"),
        owner_id=yard.owner.id,
        warehouse_id=yard.warehouse.id,
        lines=[
            InboundLineInput(
                product_id=(product or yard.product).id,
                expected_qty=D(qty),
                lot_code=lot,
            )
        ],
    )
    inbound_service.dispatch_inbound_order(session, order.id)
    session.commit()
    return order


def make_receipt(session, order, yard, *, dock=None, no=None) -> Receipt:
    receipt = inbound_service.create_receipt(
        session,
        receipt_no=no or uniq("RCV"),
        inbound_order_id=order.id,
        dock_location_id=(dock or yard.dock).id,
    )
    inbound_service.register_arrival(session, receipt.id)
    session.commit()
    return receipt


def confirm(session, receipt, qty, *, hu_allocations=None, **kw):
    result = inbound_service.confirm_receipt_line(
        session,
        receipt_id=receipt.id,
        line_no=1,
        qty=D(qty),
        command_ref=kw.pop("ref", None) or uniq("cmd"),
        hu_allocations=hu_allocations,
        **kw,
    )
    session.commit()
    return result


def on_hand(session, yard, product=None) -> Decimal:
    return inbound_service.on_hand(
        session,
        warehouse_id=yard.warehouse.id,
        product_id=(product or yard.product).id,
    )


def ledger_sum(session, yard, product=None) -> Decimal:
    return inbound_service.ledger_total(
        session, product_id=(product or yard.product).id, movement_type="receipt"
    )


def variance_of(session, receipt_id) -> ReceiptVariance | None:
    return session.scalar(
        select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt_id)
    )


def grant_for(variance: ReceiptVariance, *, capability="CAP-IN-011", approver="duty-manager"):
    return ApprovalGrant(
        grant_id=uniq("grant"),
        capability_id=capability,
        approver=approver,
        scope={"variance_id": variance.id, "action": "accept"},
    )


# ---------------------------------------------------------------------------
# Case A — normal split receipt
# ---------------------------------------------------------------------------


def test_case_a_normal_split(db, yard):
    """Demand 100, receive 60 then 40 → stock 100, order closed out, exact ledger."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)

    first = confirm(db, receipt, 60)
    assert first.accepted_now == D("60")
    assert first.over_qty == D("0")
    assert first.variance_id is None
    assert first.line_state == "partial"
    assert on_hand(db, yard) == D("60")
    assert order.state == "partially_received"

    second = confirm(db, receipt, 40)
    assert second.accepted_now == D("40")
    assert second.line_state == "received"

    db.refresh(order)
    assert on_hand(db, yard) == D("100")
    assert ledger_sum(db, yard) == D("100")
    assert order.state == "received"

    inbound_service.close_receipt(db, receipt.id)
    db.commit()
    db.refresh(receipt)
    assert receipt.state == "closed"
    db.refresh(order)
    assert order.state == "closed"

    movs = db.scalars(
        select(StockLedger).where(StockLedger.product_id == yard.product.id)
    ).all()
    assert [m.movement_type for m in movs] == ["receipt", "receipt"]
    assert sorted(str(m.qty_change) for m in movs) == ["40.0000", "60.0000"]
    assert inbound_service.inbound_invariant_violations(db) == []


def test_case_a_replay_does_not_double_stock(db, yard):
    """The same command_ref must not stock twice (Q7/P0003.1 idempotency rule)."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    ref = uniq("cmd")

    first = confirm(db, receipt, 60, ref=ref)
    assert first.replayed is False and first.ledger_rows == 1

    replay = confirm(db, receipt, 60, ref=ref)
    assert replay.replayed is True
    assert replay.accepted_now == D("0")
    assert replay.ledger_rows == 0

    db.expire_all()
    assert on_hand(db, yard) == D("60"), "a replay must not add stock"
    assert ledger_sum(db, yard) == D("60")
    from factoryflow.domain.inbound import ReceiptConfirmation

    confirmations = db.scalar(
        select(func.count())
        .select_from(ReceiptConfirmation)
        .where(ReceiptConfirmation.receipt_line_id == first.receipt_line_id)
    )
    assert confirmations == 1, "one command_ref must leave exactly one confirmation"


# ---------------------------------------------------------------------------
# Case B — over-receipt refused
# ---------------------------------------------------------------------------


def test_case_b_over_receipt_refused(db, yard):
    """Demand 100; 60 then 55 arrives; reject the 15 → stock stays 100."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)

    confirm(db, receipt, 60)
    second = confirm(db, receipt, 55)

    # The excess is not stocked on arrival: only the demand remainder is.
    assert second.accepted_now == D("40")
    assert second.over_qty == D("15")
    assert second.variance_id is not None
    assert second.receipt_state == "variance_pending"
    db.refresh(receipt)
    assert receipt.state == "variance_pending"
    assert on_hand(db, yard) == D("100")
    assert ledger_sum(db, yard) == D("100")

    line = db.get(ReceiptLine, second.receipt_line_id)
    assert (line.expected_qty, line.arrived_qty, line.accepted_qty) == (
        D("100"),
        D("115"),
        D("100"),
    )

    variance = variance_of(db, receipt.id)
    assert variance.kind == "over_receipt"
    assert variance.qty == D("15")
    assert variance.state == "open"

    # Refusing needs no grant, but must be recorded.
    inbound_service.adjudicate_variance(
        db, variance.id, accept=False, grant=None, actor="dock-clerk",
        reason_code="supplier_error",
    )
    db.commit()
    db.refresh(variance)
    assert variance.state == "rejected"
    assert variance.decided_by == "dock-clerk"

    inbound_service.close_receipt(db, receipt.id)
    db.commit()
    db.refresh(receipt)
    db.refresh(order)
    assert receipt.state == "closed"
    assert order.state == "closed"
    assert on_hand(db, yard) == D("100"), "the refused 15 must never be stocked"
    db.expire_all()
    assert ledger_sum(db, yard) == D("100")
    # The arrival fact survives even though the stock does not.
    db.refresh(line)
    assert line.arrived_qty == D("115")
    assert inbound_service.inbound_invariant_violations(db) == []


def test_case_b_evidence_is_audited(db, yard):
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 60)
    confirm(db, receipt, 55)
    variance = variance_of(db, receipt.id)
    inbound_service.adjudicate_variance(db, variance.id, accept=False, grant=None)
    db.commit()
    actions = [
        row[0]
        for row in db.execute(
            text(
                "SELECT action FROM audit_event WHERE action LIKE 'receipt%' "
                "OR action LIKE 'variance%' ORDER BY id"
            )
        ).all()
    ]
    assert "receipt.created" in actions
    assert "receipt.arrived" in actions
    assert "receipt.confirmed" in actions
    assert "receipt.variance_raised" in actions
    assert "variance.reject" in actions


# ---------------------------------------------------------------------------
# Case C — over-receipt accepted with authority
# ---------------------------------------------------------------------------


def test_case_c_over_receipt_accepted(db, yard):
    """Same arrival, but the 15 is accepted under a verified grant → stock 115."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 60)
    confirm(db, receipt, 55)

    variance = variance_of(db, receipt.id)
    grant = grant_for(variance)
    inbound_service.adjudicate_variance(
        db, variance.id, accept=True, grant=grant, actor="dock-clerk"
    )
    db.commit()
    db.refresh(variance)
    assert variance.state == "accepted"
    assert variance.approval_grant_id == grant.grant_id
    assert variance.decided_by == grant.approver

    assert on_hand(db, yard) == D("115")
    # The accepted excess is its own movement type so reporting can separate
    # "what the dock counted" from "what authority allowed in", but the total
    # ledger must still agree with the balance.
    assert ledger_sum(db, yard) == D("100")
    assert (
        inbound_service.ledger_total(
            db, product_id=yard.product.id, movement_type="receipt_over_accepted"
        )
        == D("15")
    )
    assert inbound_service.ledger_total(db, product_id=yard.product.id) == D("115")

    line = db.get(ReceiptLine, variance.receipt_line_id)
    db.refresh(line)
    assert (line.arrived_qty, line.accepted_qty) == (D("115"), D("115"))

    inbound_service.close_receipt(db, receipt.id)
    db.commit()
    db.refresh(receipt)
    assert receipt.state == "closed"
    assert on_hand(db, yard) == D("115")
    assert inbound_service.inbound_invariant_violations(db) == []


def test_case_c_accept_requires_authority(db, yard):
    """No grant, wrong grant, or expired grant must all be refused."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 60)
    confirm(db, receipt, 55)
    variance = variance_of(db, receipt.id)

    with pytest.raises(ReceiptRuleError, match="approval grant"):
        inbound_service.adjudicate_variance(db, variance.id, accept=True, grant=None)

    wrong_cap = grant_for(variance, capability="CAP-INV-016")
    with pytest.raises(ReceiptRuleError, match="does not cover"):
        inbound_service.adjudicate_variance(db, variance.id, accept=True, grant=wrong_cap)

    expired = ApprovalGrant(
        grant_id=uniq("g"),
        capability_id="CAP-IN-011",
        approver="duty-manager",
        scope={"variance_id": variance.id, "action": "accept"},
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    with pytest.raises(ReceiptRuleError, match="does not cover"):
        inbound_service.adjudicate_variance(db, variance.id, accept=True, grant=expired)

    db.rollback()
    db.refresh(variance)
    assert variance.state == "open"
    assert on_hand(db, yard) == D("100")


# ---------------------------------------------------------------------------
# Case D — short receipt
# ---------------------------------------------------------------------------


def test_case_d_short_receipt_closed(db, yard):
    """Demand 100, 80 arrives → variance(short, 20), stock 80, nothing invented."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 80)
    assert on_hand(db, yard) == D("80")

    short_grant = ApprovalGrant(
        grant_id=uniq("g"),
        capability_id="CAP-IN-010",
        approver="duty-manager",
        scope={"receipt_id": receipt.id, "action": "close_short"},
    )
    inbound_service.close_receipt(db, receipt.id, grant=short_grant, actor="dock-clerk")
    db.commit()
    db.refresh(receipt)
    db.refresh(order)
    assert receipt.state == "closed"
    assert order.state == "closed"

    short = db.scalar(
        select(ReceiptVariance).where(
            ReceiptVariance.receipt_id == receipt.id,
            ReceiptVariance.kind == "short_receipt",
        )
    )
    assert short is not None
    assert short.qty == D("20")
    assert short.reason_code == "short_receipt"
    assert short.state == "closed"
    assert short.approval_grant_id == short_grant.grant_id
    assert short.decided_by == "duty-manager"

    assert on_hand(db, yard) == D("80"), "the missing 20 must not be invented"
    assert ledger_sum(db, yard) == D("80")
    assert inbound_service.inbound_invariant_violations(db) == []


def test_short_close_without_authority_is_refused(db, yard):
    """S-02: a shortfall is closed by an adjudication, not by pressing finish."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 80)
    with pytest.raises(ReceiptRuleError, match="needs an approval grant"):
        inbound_service.close_receipt(db, receipt.id)
    db.rollback()
    db.refresh(receipt)
    assert receipt.state == "receiving"


def test_close_blocked_while_variance_is_open(db, yard):
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 60)
    confirm(db, receipt, 55)
    with pytest.raises(InboundStateError, match="undecided variance"):
        inbound_service.close_receipt(db, receipt.id)
    db.rollback()


# ---------------------------------------------------------------------------
# Case E — one line over two HUs
# ---------------------------------------------------------------------------


def make_hu(session, yard, *, owner=None, code=None) -> HandlingUnit:
    hu = hu_service.create_hu(
        session,
        code=code or uniq("HU"),
        owner_id=(owner or yard.owner).id,
        warehouse_id=yard.warehouse.id,
    )
    session.commit()
    return hu


def test_case_e_one_line_two_hus(db, yard):
    """200 EA of one receipt line spread over two HUs of 100 EA each."""
    hu1 = make_hu(db, yard)
    hu2 = make_hu(db, yard)
    order = make_order(db, yard, 200)
    receipt = make_receipt(db, order, yard)

    result = confirm(
        db,
        receipt,
        200,
        hu_allocations=[
            HuAllocationInput(hu_id=hu1.id, qty=D(100)),
            HuAllocationInput(hu_id=hu2.id, qty=D(100)),
        ],
    )
    assert result.accepted_now == D("200")

    line = db.get(ReceiptLine, result.receipt_line_id)
    allocations = db.scalars(
        select(ReceiptHuAllocation).where(ReceiptHuAllocation.receipt_line_id == line.id)
    ).all()
    assert len(allocations) == 2
    assert {a.hu_id for a in allocations} == {hu1.id, hu2.id}
    assert sum(a.qty for a in allocations) == D("200")

    # One ledger row per identity/HU — not one duplicated 200 row.
    rows = db.scalars(
        select(StockLedger).where(StockLedger.product_id == yard.product.id)
    ).all()
    assert len(rows) == 2
    assert sum(r.qty_change for r in rows) == D("200")
    assert {r.hu_id for r in rows} == {hu1.id, hu2.id}

    assert on_hand(db, yard) == D("200")
    # Contents per HU come from the ledger, so each HU holds exactly 100.
    for hu in (hu1, hu2):
        assert hu_service.content_total(db, hu) == D("100")

    # Both HUs are traceable from the receipt line.
    demands = db.scalars(
        select(PutawayDemand).where(PutawayDemand.receipt_line_id == line.id)
    ).all()
    assert {d.hu_id for d in demands} == {hu1.id, hu2.id}
    assert sum(d.qty for d in demands) == D("200")
    assert inbound_service.inbound_invariant_violations(db) == []


def test_case_e_loose_stock_without_hu(db, yard):
    """散货 receiving is legitimate: no HU, one ledger row, allocation hu_id NULL."""
    order = make_order(db, yard, 50)
    receipt = make_receipt(db, order, yard)
    result = confirm(db, receipt, 50)

    allocations = db.scalars(
        select(ReceiptHuAllocation).where(
            ReceiptHuAllocation.receipt_line_id == result.receipt_line_id
        )
    ).all()
    assert len(allocations) == 1
    assert allocations[0].hu_id is None
    assert allocations[0].qty == D(50)
    assert on_hand(db, yard) == D(50)
    assert inbound_service.inbound_invariant_violations(db) == []


def test_allocations_must_match_the_accepted_quantity(db, yard):
    """A split that does not add up is refused before anything is posted."""
    hu1 = make_hu(db, yard)
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    before = ledger_sum(db, yard)

    with pytest.raises(ReceiptRuleError, match="allocations total"):
        confirm(db, receipt, 100, hu_allocations=[HuAllocationInput(hu_id=hu1.id, qty=D(60))])
    db.rollback()

    assert ledger_sum(db, yard) == before
    assert on_hand(db, yard) == D("0")
    db.refresh(receipt)
    assert receipt.state == "arrived"


# ---------------------------------------------------------------------------
# negatives: HU / batch / UOM / duplicate
# ---------------------------------------------------------------------------


def test_incompatible_hu_is_refused(db, yard):
    foreign = hu_service.create_hu(
        db,
        code=uniq("HU"),
        owner_id=yard.other_owner.id,
        warehouse_id=yard.warehouse.id,
    )
    db.commit()
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    with pytest.raises(ReceiptRuleError, match="another owner"):
        confirm(db, receipt, 100, hu_allocations=[HuAllocationInput(hu_id=foreign.id, qty=D(100))])
    db.rollback()
    assert on_hand(db, yard) == D("0")


def test_batch_tracked_product_needs_a_batch(db, yard):
    order = make_order(db, yard, 100, product=yard.batch_product)
    receipt = make_receipt(db, order, yard)
    with pytest.raises(ReceiptRuleError, match="batch tracked"):
        confirm(db, receipt, 100)
    db.rollback()
    assert on_hand(db, yard, yard.batch_product) == D("0")


def test_wrong_batch_is_refused(db, yard):
    order = make_order(db, yard, 100, product=yard.batch_product, lot="LOT-A")
    receipt = make_receipt(db, order, yard)
    with pytest.raises(ReceiptRuleError, match="expects batch"):
        confirm(db, receipt, 100, lot_code="LOT-B")
    db.rollback()
    assert on_hand(db, yard, yard.batch_product) == D("0")


def test_matching_batch_is_accepted(db, yard):
    order = make_order(db, yard, 100, product=yard.batch_product, lot="LOT-A")
    receipt = make_receipt(db, order, yard)
    result = confirm(db, receipt, 100, lot_code="LOT-A")
    assert result.accepted_now == D("100")
    row = db.scalar(
        select(StockLedger).where(StockLedger.product_id == yard.batch_product.id)
    )
    assert row.batch == "LOT-A"
    assert inbound_service.inbound_invariant_violations(db) == []


def test_wrong_uom_is_refused_at_order_creation(db, yard):
    from factoryflow.domain.errors import UomMismatch

    with pytest.raises(UomMismatch):
        inbound_service.create_inbound_order(
            db,
            order_no=uniq("IN"),
            owner_id=yard.owner.id,
            warehouse_id=yard.warehouse.id,
            lines=[InboundLineInput(product_id=yard.product.id, expected_qty=D(10), uom="KG")],
        )
    db.rollback()


def test_duplicate_receipt_number_is_refused(db, yard):
    from factoryflow.domain.errors import ConflictError

    order = make_order(db, yard, 100)
    no = uniq("RCV")
    make_receipt(db, order, yard, no=no)
    with pytest.raises(ConflictError):
        inbound_service.create_receipt(
            db, receipt_no=no, inbound_order_id=order.id, dock_location_id=yard.dock.id
        )
    db.rollback()


def test_confirmation_after_close_is_refused(db, yard):
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 100)
    inbound_service.close_receipt(db, receipt.id)
    db.commit()
    with pytest.raises(InboundStateError, match="confirmation needs"):
        confirm(db, receipt, 10)
    db.rollback()


def test_receipt_requires_a_dock(db, yard):
    order = make_order(db, yard, 100)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=None
    )
    inbound_service.register_arrival(db, receipt.id)
    db.commit()
    with pytest.raises(ReceiptRuleError, match="no receiving location"):
        confirm(db, receipt, 100)
    db.rollback()


def test_receipt_refuses_a_non_dock_location(db, yard):
    order = make_order(db, yard, 100)
    with pytest.raises(ReceiptRuleError, match="receiving needs"):
        inbound_service.create_receipt(
            db,
            receipt_no=uniq("RCV"),
            inbound_order_id=order.id,
            dock_location_id=yard.storage.id,
        )
    db.rollback()


# ---------------------------------------------------------------------------
# rollback / conservation
# ---------------------------------------------------------------------------


def test_failed_confirmation_rolls_back_everything(db, yard):
    """A failure after the posting must leave no ledger row and no confirmation."""
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    ref = uniq("cmd")

    with pytest.raises(Exception):
        # The duplicate line_no forces a database error *after* the posting.
        inbound_service.confirm_receipt_line(
            db,
            receipt_id=receipt.id,
            line_no=1,
            qty=D(100),
            command_ref=ref,
        )
        db.execute(
            text("INSERT INTO receipt_confirmation (command_ref, payload_hash, "
                 "receipt_line_id, qty, accepted_qty) VALUES (:r, 'x', 999999, 1, 1)"),
            {"r": ref},
        )
        db.flush()
    db.rollback()

    assert on_hand(db, yard) == D("0")
    assert ledger_sum(db, yard) == D("0")
    db.refresh(receipt)
    assert receipt.state == "arrived"


def test_stock_conservation_across_all_cases(db, yard):
    """Ledger sum == balance sum for every product touched by receiving."""
    order_a = make_order(db, yard, 100)
    receipt_a = make_receipt(db, order_a, yard)
    confirm(db, receipt_a, 100)

    order_b = make_order(db, yard, 100)
    receipt_b = make_receipt(db, order_b, yard)
    confirm(db, receipt_b, 60)
    confirm(db, receipt_b, 55)
    variance = variance_of(db, receipt_b.id)
    inbound_service.adjudicate_variance(db, variance.id, accept=True, grant=grant_for(variance))
    db.commit()

    balances = db.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.product_id == yard.product.id
        )
    )
    ledger = db.scalar(
        select(func.coalesce(func.sum(StockLedger.qty_change), 0)).where(
            StockLedger.product_id == yard.product.id
        )
    )
    assert D(balances) == D(ledger) == D("215")
    assert inbound_service.inbound_invariant_violations(db) == []


# ---------------------------------------------------------------------------
# putaway demand (D-7: persisted, queryable, not a task)
# ---------------------------------------------------------------------------


def test_putaway_demand_is_persisted_not_a_task(db, yard):
    order = make_order(db, yard, 100)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 100)

    pending = inbound_service.pending_putaway(db, warehouse_id=yard.warehouse.id)
    assert len(pending) == 1
    assert pending[0]["qty"] == "100.0000"
    assert pending[0]["location_id"] == yard.dock.id

    # Receiving stores nothing: the stock sits on the dock, unmoved.
    assert on_hand(db, yard) == D("100")
    storage_balance = db.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == yard.storage.id
        )
    )
    assert D(storage_balance or 0) == D("0")


# ---------------------------------------------------------------------------
# standard seed (D-5)
# ---------------------------------------------------------------------------


def test_seed_is_idempotent(db):
    first = standard_seed.seed_all(db)
    db.commit()
    assert "DOCK" in first["location_types"]
    assert "EA" in first["uoms"]

    second = standard_seed.seed_all(db)
    db.commit()
    assert second == {"location_types": [], "uoms": []}


def test_seed_does_not_overwrite_existing(db):
    standard_seed.seed_all(db)
    db.commit()
    db.execute(text("UPDATE uom SET name = 'custom-each' WHERE code = 'EA'"))
    db.commit()
    standard_seed.seed_all(db)
    db.commit()
    name = db.execute(text("SELECT name FROM uom WHERE code='EA'")).scalar()
    assert name == "custom-each", "an existing master row must never be rewritten"


def test_seed_keeps_zone_kinds_out_of_location_types(db):
    standard_seed.seed_all(db)
    db.commit()
    kinds = {
        row[0]
        for row in db.execute(text("SELECT kind FROM location_type")).all()
    }
    assert "line_side" not in kinds
    assert "returns" not in kinds
    assert "in_transit" not in kinds


# ---------------------------------------------------------------------------
# D-4 frozen balance reverse check
# ---------------------------------------------------------------------------


def test_frozen_reverse_check_detects_drift(db, yard):
    from factoryflow.services import inventory_service

    order = make_order(db, yard, 50)
    receipt = make_receipt(db, order, yard)
    confirm(db, receipt, 50)

    report = inventory_service.check_frozen_balance_reverse(
        db, warehouse_id=yard.warehouse.id
    )
    assert report["ok"] is True
    assert report["mismatches"] == 0

    # Force drift the way a bad migration would, then prove the gate sees it.
    balance = db.scalar(
        select(StockBalance).where(StockBalance.product_id == yard.product.id)
    )
    db.execute(
        text("UPDATE stock_balance SET held = 5 WHERE id = :i"), {"i": balance.id}
    )
    db.flush()
    db.expire_all()  # the raw UPDATE bypasses the identity map

    drift = inventory_service.check_frozen_balance_reverse(db, warehouse_id=yard.warehouse.id)
    assert drift["ok"] is False
    assert drift["mismatches"] == 1
    row = next(r for r in drift["rows"] if r["location_id"] == balance.location_id)
    assert row["balance_held"] == "5.0000"
    assert row["allocated_total"] == "0"
    db.rollback()


# ---------------------------------------------------------------------------
# migration guard
# ---------------------------------------------------------------------------


def test_downgrade_refuses_to_drop_decided_variances():
    """0008 downgrade must refuse once a difference decision exists.

    Runs against a scratch database so the append-only triggers and CHECK
    constraints are the real ones, not mocks.
    """
    import os

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from factoryflow.testing import assert_safe_test_database
    from sqlalchemy.engine import make_url

    base = os.environ["FFWMS_TEST_DATABASE_URL"]
    name = f"factoryflow_test_inbound_downgrade_{uuid4().hex[:8]}"
    assert_safe_test_database(name)
    admin_url = base.rsplit("/", 1)[0] + "/postgres"
    url = base.rsplit("/", 1)[0] + "/" + name

    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()

    previous = os.environ.get("FFWMS_DATABASE_URL")
    try:
        os.environ["FFWMS_DATABASE_URL"] = url
        cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")

        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO owner (code, name) VALUES ('OW1','O')"))
            conn.execute(
                text("INSERT INTO warehouse (code, name) VALUES ('WH1','W')")
            )
            conn.execute(
                text(
                    "INSERT INTO product (sku, name, uom, batch_tracked, decimals_allowed, "
                    "serial_controlled, active, owner_id) VALUES ('SKU1','P','EA',false,false,false,true,1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO location (warehouse_id, code, name, kind) "
                    "VALUES (1,'L1','L','dock')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO inbound_order (order_no, owner_id, warehouse_id, kind, state) "
                    "VALUES ('IN1',1,1,'supplier','open')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO inbound_line (order_id, line_no, product_id, expected_qty, "
                    "received_qty, uom, state) VALUES (1,1,1,100,100,'EA','received')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO receipt (receipt_no, inbound_order_id, warehouse_id, owner_id, "
                    "kind, state, dock_location_id) VALUES ('R1',1,1,1,'supplier','variance_pending',1)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO receipt_line (receipt_id, line_no, inbound_line_id, product_id, "
                    "uom, expected_qty, arrived_qty, accepted_qty, state) "
                    "VALUES (1,1,1,1,'EA',100,115,100,'received')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO receipt_variance (receipt_id, receipt_line_id, kind, qty, uom, "
                    "state, reason_code) VALUES (1,1,'over_receipt',15,'EA','accepted','over_receipt')"
                )
            )
        engine.dispose()

        with pytest.raises(Exception) as excinfo:
            command.downgrade(cfg, "0007")
        assert "receipt_variance" in str(excinfo.value)

        # The data is still there: the migration rolled back, nothing was lost.
        engine = create_engine(url)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM receipt_variance")).scalar() == 1
        engine.dispose()
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
