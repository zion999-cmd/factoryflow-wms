"""RP-01 W4-4.1 — counting relation-chain checks (variance, adjustment, freeze).

Every case is inside the same warehouse and owner, so a refusal can only come from a wrong
business relation, never from a simple scope violation.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import InMemoryApprovalRegistry
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.counting import (
    CountAdjustment,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
)
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.security import ScopeViolation
from factoryflow.services import count_service
from factoryflow.services.count_service import CountError
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
PERMS = ("count.write", "count.execute", "count.review", "count.read", "count.approve",
         "count.post")
NINE = ("CAP-CNT-001", "CAP-CNT-002", "CAP-CNT-003", "CAP-CNT-008", "CAP-CNT-009",
        "CAP-CNT-010", "CAP-CNT-011")


@pytest.fixture()
def world(db):
    u = uuid4().hex[:6]
    site = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([site, wh])
    db.flush()
    owner = Owner(code=f"O{u}", name="O")
    db.add(owner)
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    locs = {}
    for name, seq in (("a", 1), ("b", 2)):
        locs[name] = Location(warehouse_id=wh.id, code=f"{name.upper()}{u}", name=name,
                              kind="bulk", zone_id=zone.id, pick_sequence=seq)
        db.add(locs[name])
    db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA")
    db.add(product)
    db.flush()
    for qty in (D(10), D(10)):
        lines = [PostingLine(location_id=locs["a"].id, product_id=product.id,
                             qty_change=qty, uom="EA", movement_type="receipt",
                             owner_id=owner.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(wh=wh, owner=owner, product=product, locs=locs)


def _client(db, world):
    return TestAdmissionClient(
        db, admitted=set(NINE),
        context=verified_test_context(
            permissions=set(PERMS), warehouse_ids={world["wh"].id},
            owner_ids={world["owner"].id},
        ),
        registry=build_registry(),
    )


def _identity(db, world):
    return db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner"].id)
    ).scalars().first()


def _plan_with_result(db, world, *, location="a"):
    identity_id = _identity(db, world)
    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["locs"][location].id],
    )
    db.commit()
    count_service.record_count(
        db, plan_id=plan.id, location_id=world["locs"][location].id,
        identity_id=identity_id, counted_qty=D(8), command_ref=f"c-{uuid4().hex[:8]}",
    )
    db.commit()
    result = db.execute(
        select(CountResult).where(CountResult.plan_id == plan.id)
    ).scalars().first()
    return plan, result, identity_id


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        ledger=count(StockLedger),
        holds=[(h.id, h.state) for h in db.execute(
            select(StockHold).order_by(StockHold.id)).scalars()],
        variances=[(v.id, v.state) for v in db.execute(
            select(CountVariance).order_by(CountVariance.id)).scalars()],
        adjustments=[(a.id, a.state) for a in db.execute(
            select(CountAdjustment).order_by(CountAdjustment.id)).scalars()],
        balances=[
            (r.location_id, r.identity_id, str(r.on_hand))
            for r in db.execute(
                select(StockBalance).order_by(StockBalance.location_id,
                                              StockBalance.identity_id)
            ).scalars()
        ],
    )


def _review(db, world, *, variance):
    return _client(db, world).invoke("CAP-CNT-003", {
        "variance_id": variance.id, "reviewed_by": "qa",
    })


def test_result_scope_of_another_plan_is_refused(db, world):
    plan, result, _ = _plan_with_result(db, world)
    other_plan, other_result, _ = _plan_with_result(db, world, location="b")
    result.scope_id = other_result.scope_id  # scope of a different plan
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _review(db, world, variance=variance)
    assert _facts(db) == before


def test_variance_with_wrong_quantity_is_refused(db, world):
    plan, result, _ = _plan_with_result(db, world)
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    # Keep delta consistent (DB CHECK) but break the result link: counted differs
    # from the result's counted quantity.
    variance.counted_qty = D(7)
    variance.delta = D(7) - variance.book_qty
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _review(db, world, variance=variance)
    assert _facts(db) == before


def test_variance_with_wrong_uom_is_refused(db, world):
    plan, result, _ = _plan_with_result(db, world)
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    variance.uom = "KG"
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _review(db, world, variance=variance)
    assert _facts(db) == before


def _reviewed_variance_with_adjustment(db, world):
    plan, result, _ = _plan_with_result(db, world)
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    _review(db, world, variance=variance)
    db.commit()
    db.refresh(variance)
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    grant = registry.verify(registry.issue(
        capability_id="CAP-CNT-005", approver="qa-lead",
        scope={"variance_id": variance.id, "delta": str(variance.delta), "action": "adjust"},
    ))
    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=grant, command_ref=f"a-{uuid4().hex[:8]}",
    )
    db.commit()
    return plan, variance, adjustment


def test_adjustment_with_mismatched_approval_is_refused(db, world):
    plan, variance, adjustment = _reviewed_variance_with_adjustment(db, world)
    adjustment.approval_grant_id = "some-other-grant"
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    assert _facts(db) == before


def test_variance_without_approval_id_is_refused(db, world):
    """The DB keeps approval_grant_id NOT NULL, so the gap is proven on the variance."""
    plan, variance, adjustment = _reviewed_variance_with_adjustment(db, world)
    variance.approval_grant_id = ""
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    assert _facts(db) == before


def test_adjustment_with_wrong_uom_is_refused(db, world):
    plan, variance, adjustment = _reviewed_variance_with_adjustment(db, world)
    adjustment.uom = "KG"
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    assert _facts(db) == before


def test_non_counting_hold_attached_to_a_scope_is_refused(db, world):
    """A quality freeze tagged with a counting scope must never be released."""
    identity_id = _identity(db, world)
    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["locs"]["b"].id],
    )
    db.commit()
    scope_row = db.execute(
        select(CountScope).where(CountScope.plan_id == plan.id)
    ).scalars().first()
    hold = StockHold(
        scope="location", scope_ref="quality", location_id=world["locs"]["b"].id,
        identity_id=identity_id, qty=D(1), uom="EA", reason_code="quality",
        responsible="qa", state="open", count_scope_id=scope_row.id,
    )
    db.add(hold)
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-CNT-011", {"plan_id": plan.id, "close": True})
    db.rollback()
    db.refresh(hold)
    assert hold.state == "open", "the quality freeze was not released"
    assert _facts(db)["holds"] == before["holds"]


def test_legal_adjustment_and_close_still_work(db, world):
    plan, variance, adjustment = _reviewed_variance_with_adjustment(db, world)
    client = _client(db, world)
    posted = client.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.commit()
    assert posted["state"] == "posted"
    replay = client.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.commit()
    assert replay["replayed"] is True
    closed = client.invoke("CAP-CNT-011", {"plan_id": plan.id, "close": True})
    db.commit()
    assert closed["state"] == "closed"
