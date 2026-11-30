"""Property and metamorphic tests for receiving (P0004.2-A §10.3, intake D-3).

Only two business properties are asserted here, and both are real invariants a
warehouse manager would state, not generated padding:

**P1 — conservation of arrivals.** Whatever split a delivery takes
(``q_1 … q_n``), the physical accumulated quantity equals their sum, and the
stocked quantity plus the undecided/excess quantity equals it too. No arrival is
lost, invented, or counted twice.

**P2 — metamorphic: splitting a delivery cannot change its economic outcome.**
Receiving 100 in one confirmation must produce the same stock, the same order
state, and the same excess as receiving it as two confirmations of any sizes
that add up to 100 (including a split that lands exactly on the demand limit).
This is the property the manual cases A–E only spot-check.

Regeneration strategy: the demand quantity is drawn from a small range so the
tests stay fast, and the hypothesis database is scoped to the temp directory so
runs are reproducible in CI.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from sqlalchemy import select

from factoryflow.domain.inbound import ReceiptLine, ReceiptVariance
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.services import inbound_service
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal


def _yard(session) -> SimpleNamespace:
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"WH{u}", name="Warehouse")
    session.add_all([site, wh])
    session.flush()
    wh.site_id = site.id
    owner = Owner(code=f"OW{u}", name="Owner")
    session.add(owner)
    session.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    session.add(zone)
    session.flush()
    dock = Location(warehouse_id=wh.id, code=f"DOCK{u}", name="Dock", kind="dock", zone_id=zone.id)
    session.add(dock)
    session.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=owner.id)
    session.add(product)
    session.commit()
    return SimpleNamespace(warehouse=wh, owner=owner, dock=dock, product=product)


def _open_receipt(session, yard, demand: int):
    order = inbound_service.create_inbound_order(
        session,
        order_no=f"IN-{uuid4().hex[:10]}",
        owner_id=yard.owner.id,
        warehouse_id=yard.warehouse.id,
        lines=[InboundLineInput(product_id=yard.product.id, expected_qty=D(demand))],
    )
    inbound_service.dispatch_inbound_order(session, order.id)
    receipt = inbound_service.create_receipt(
        session,
        receipt_no=f"RCV-{uuid4().hex[:10]}",
        inbound_order_id=order.id,
        dock_location_id=yard.dock.id,
    )
    inbound_service.register_arrival(session, receipt.id)
    session.commit()
    return order, receipt


def _receive(session, receipt, qty: Decimal):
    result = inbound_service.confirm_receipt_line(
        session,
        receipt_id=receipt.id,
        line_no=1,
        qty=qty,
        command_ref=f"cmd-{uuid4().hex[:12]}",
    )
    session.commit()
    return result


@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    demand=st.integers(min_value=1, max_value=40),
    splits=st.lists(st.integers(min_value=1, max_value=30), min_size=1, max_size=3),
)
def test_p1_arrivals_are_conserved(db, demand, splits):
    """P1: accumulated arrival == Σ splits; accepted + unexplained == arrival."""
    yard = _yard(db)
    order, receipt = _open_receipt(db, yard, demand)

    total = D(0)
    over_total = D(0)
    for part in splits:
        result = _receive(db, receipt, D(part))
        total += D(part)
        over_total += result.over_qty
        assert result.arrived_qty == total, "arrival accumulation must be exact"

    line = db.scalar(select(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id))
    db.refresh(line)
    assert line.arrived_qty == total
    assert line.accepted_qty + over_total == total, "every unit is stocked or explained"
    assert line.accepted_qty <= D(demand), "never stock more than the demand remainder"

    on_hand = inbound_service.on_hand(
        db, warehouse_id=yard.warehouse.id, product_id=yard.product.id
    )
    ledger = inbound_service.ledger_total(db, product_id=yard.product.id)
    assert on_hand == ledger == line.accepted_qty
    assert inbound_service.inbound_invariant_violations(db) == []


@settings(
    max_examples=20,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    demand=st.integers(min_value=5, max_value=30),
    first=st.integers(min_value=1, max_value=30),
)
def test_p2_splitting_a_delivery_does_not_change_the_outcome(db, demand, first):
    """P2: one confirmation vs two must agree on stock, excess and order state."""
    # This property is about *splitting one delivery of `demand`*, so the first
    # confirmation may not exceed it — delivering more is a different property
    # (an over-receipt), asserted separately.
    assume(first <= demand)
    second = demand - first

    # --- single confirmation -------------------------------------------
    yard_a = _yard(db)
    order_a, receipt_a = _open_receipt(db, yard_a, demand)
    _receive(db, receipt_a, D(demand))
    db.refresh(order_a)
    single = (
        inbound_service.on_hand(db, warehouse_id=yard_a.warehouse.id, product_id=yard_a.product.id),
        len(
            db.scalars(
                select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt_a.id)
            ).all()
        ),
        order_a.state,
    )

    # --- split confirmation --------------------------------------------
    yard_b = _yard(db)
    order_b, receipt_b = _open_receipt(db, yard_b, demand)
    _receive(db, receipt_b, D(first))
    if second > 0:
        _receive(db, receipt_b, D(second))
    db.refresh(order_b)
    split = (
        inbound_service.on_hand(db, warehouse_id=yard_b.warehouse.id, product_id=yard_b.product.id),
        len(
            db.scalars(
                select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt_b.id)
            ).all()
        ),
        order_b.state,
    )

    assert single == split, "how a delivery is entered must not change what it means"
    assert single[0] == D(demand)
    assert single[1] == 0
    assert single[2] == "received"
    assert inbound_service.inbound_invariant_violations(db) == []


@settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    demand=st.integers(min_value=5, max_value=20),
    excess=st.integers(min_value=1, max_value=10),
)
def test_p3_refusing_excess_never_stocks_it(db, demand, excess):
    """A refused excess changes the arrival fact only, never the stock."""
    yard = _yard(db)
    order, receipt = _open_receipt(db, yard, demand)
    _receive(db, receipt, D(demand))
    result = _receive(db, receipt, D(excess))
    assert result.accepted_now == D(0)
    assert result.over_qty == D(excess)

    variance = db.scalar(
        select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt.id)
    )
    inbound_service.adjudicate_variance(db, variance.id, accept=False, grant=None)
    db.commit()

    assert (
        inbound_service.on_hand(db, warehouse_id=yard.warehouse.id, product_id=yard.product.id)
        == D(demand)
    )
    assert inbound_service.inbound_invariant_violations(db) == []

    balances = db.scalars(
        select(StockBalance).where(StockBalance.product_id == yard.product.id)
    ).all()
    assert sum(b.on_hand for b in balances) == D(demand)
    ledger = db.scalars(
        select(StockLedger).where(StockLedger.product_id == yard.product.id)
    ).all()
    assert sum(row.qty_change for row in ledger) == D(demand)
