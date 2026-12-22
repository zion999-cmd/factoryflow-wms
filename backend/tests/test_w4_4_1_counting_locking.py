"""RP-01 W4-4.1 batch 4 — lock ordering and re-judging in three counting services.

Only the three repaired functions are exercised: post_adjustment, close_plan and
cancel_plan. Interleaving reuses the deterministic two-transaction lock hook.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.config import settings
from factoryflow.domain.counting import (
    CountAdjustment,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
)
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.reservation import StockHold
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.services import count_service
from factoryflow.services.count_service import CountError
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
PERMS = ("count.write", "count.execute", "count.review", "count.read", "count.approve",
         "count.post")
NINE = ("CAP-CNT-001", "CAP-CNT-002", "CAP-CNT-003", "CAP-CNT-008", "CAP-CNT-009",
        "CAP-CNT-010", "CAP-CNT-011")

_ENGINE = None


def other_session():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = create_engine(settings.database_url)
    return sessionmaker(bind=_ENGINE)()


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
    bin_ = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                    zone_id=zone.id, pick_sequence=1)
    db.add(bin_)
    db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA")
    db.add(product)
    db.flush()
    lines = [PostingLine(location_id=bin_.id, product_id=product.id, qty_change=D(10),
                         uom="EA", movement_type="receipt", owner_id=owner.id)]
    post(db, command_ref=f"rcv-{u}", payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(wh=wh, owner=owner, product=product, bin=bin_)


def _client(db, world, *, owners=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(PERMS),
            warehouse_ids={world["wh"].id},
            owner_ids=set(owners or {world["owner"].id}),
        ),
        registry=build_registry(),
    )


def _identity(db, world):
    return db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner"].id)
    ).scalars().first()


def _approved_adjustment(db, world):
    """A plan with one variance and an approved adjustment, built via the service."""
    identity_id = _identity(db, world)
    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["bin"].id],
    )
    db.commit()
    count_service.record_count(
        db, plan_id=plan.id, location_id=world["bin"].id, identity_id=identity_id,
        counted_qty=D(8), command_ref=f"c-{uuid4().hex[:8]}",
    )
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    assert variance is not None
    count_service.review_variance(db, variance.id, reviewed_by="qa", reason_code="miscount")
    db.commit()
    from factoryflow.capabilities.approval import InMemoryApprovalRegistry

    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    grant = registry.verify(
        registry.issue(
            capability_id="CAP-CNT-005", approver="qa-lead",
            scope={
                "variance_id": variance.id,
                "delta": str(variance.delta),
                "action": "adjust",
            },
        )
    )
    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=grant, command_ref=f"a-{uuid4().hex[:8]}",
    )
    db.commit()
    return plan, adjustment


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        ledger=[(row.id, row.identity_id, row.location_id, str(row.qty_change),
                 row.movement_type)
                for row in db.execute(select(StockLedger).order_by(StockLedger.id)).scalars()],
        ledger_count=count(StockLedger),
        holds=[(h.id, h.state, h.location_id, h.identity_id, h.count_scope_id,
                str(h.qty), str(h.allocated_qty), h.reason_code)
               for h in db.execute(select(StockHold).order_by(StockHold.id)).scalars()],
        adjustments=[(a.id, a.state) for a in db.execute(
            select(CountAdjustment).order_by(CountAdjustment.id)).scalars()],
        plans=[(p.id, p.state) for p in db.execute(
            select(CountPlan).order_by(CountPlan.id)).scalars()],
        balances=[
            (r.location_id, r.identity_id, str(r.on_hand), str(r.reserved), str(r.held))
            for r in db.execute(
                select(StockBalance).order_by(StockBalance.location_id,
                                              StockBalance.identity_id)
            ).scalars()
        ],
    )


def test_posted_adjustment_replays_for_an_authorised_caller(db, world):
    plan, adjustment = _approved_adjustment(db, world)
    client = _client(db, world)
    client.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.commit()
    before = _facts(db)
    replay = client.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.commit()
    assert replay["state"] == "posted" and replay["replayed"] is True
    assert _facts(db) == before, "a replay releases and posts nothing again"


def test_posted_adjustment_replay_is_refused_for_an_outsider(db, world):
    """The idempotent path must not answer before authorisation."""
    from factoryflow.security import ScopeViolation

    plan, adjustment = _approved_adjustment(db, world)
    client = _client(db, world)
    client.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.commit()
    outsider = CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(PERMS), warehouse_ids={world["wh"].id},
            owner_ids={world["owner"].id + 999},
        ),
        registry=build_registry(),
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        outsider.invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    assert _facts(db) == before


def test_adjustment_changed_while_waiting_is_refused(db, world, monkeypatch):
    """Ownership changes during the lock wait: the in-lock authorisation refuses."""
    import factoryflow.services.count_service as cs
    from factoryflow.security import ScopeViolation

    plan, adjustment = _approved_adjustment(db, world)
    real = cs.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                # A competing transaction points the variance's *result* at another
                # identity, so the variance no longer matches its own result.
                variance = other.get(CountVariance, adjustment.variance_id)
                scope_row = other.execute(
                    select(CountScope).where(CountScope.plan_id == variance.plan_id)
                ).scalars().first()
                # A second identity of the same owner (different quality status).
                other.add(InventoryIdentity(
                    owner_id=world["owner"].id, product_id=world["product"].id,
                    uom="EA", quality_status="BLOCKED",
                ))
                other.flush()
                new_identity = other.execute(
                    select(InventoryIdentity.id).where(
                        InventoryIdentity.quality_status == "BLOCKED"
                    ).order_by(InventoryIdentity.id.desc())
                ).scalars().first()
                result_row = other.get(CountResult, variance.count_result_id)
                state["result_id"] = result_row.id
                state["original_result_identity"] = result_row.identity_id
                result_row.identity_id = new_identity
                other.commit()
            finally:
                other.close()
            snap = other_session()
            try:
                state["snapshot"] = _facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(cs, "acquire_scope_lock", hook)
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-CNT-010", {"adjustment_id": adjustment.id})
    db.rollback()
    assert state["reached"] >= 1, "the hook fired"
    assert state["snapshot"] is not None, "snapshot taken after the competing commit"
    # Compare the whole business snapshot taken right after B committed, before A resumed.
    assert _facts(db) == state["snapshot"], "the refused call wrote nothing"
    # Restore the competing change so the shared test database keeps passing the
    # variance↔result invariant (I-E1) for later tests.
    restore = other_session()
    try:
        restore.get(CountResult, state["result_id"]).identity_id = (
            state["original_result_identity"]
        )
        restore.commit()
    finally:
        restore.close()


def test_close_refused_when_a_variance_appears_while_waiting(db, world, monkeypatch):
    import factoryflow.services.count_service as cs

    identity_id = _identity(db, world)
    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["bin"].id],
    )
    db.commit()
    real = cs.acquire_scope_lock
    state = {"reached": 0}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                # An undecided variance appears after the pre-lock check.
                other.add(CountResult(
                    plan_id=plan.id, scope_id=db.execute(
                        select(CountScope.id).where(CountScope.plan_id == plan.id)
                    ).scalars().first(),
                    location_id=world["bin"].id, identity_id=identity_id,
                    book_qty=D(10), counted_qty=D(9), uom="EA",
                    command_ref=f"c-{uuid4().hex[:8]}",
                ))
                other.flush()
                result = other.execute(
                    select(CountResult).where(CountResult.plan_id == plan.id)
                ).scalars().first()
                other.add(CountVariance(
                    plan_id=plan.id, count_result_id=result.id,
                    location_id=world["bin"].id, identity_id=identity_id,
                    book_qty=D(10), counted_qty=D(9), delta=D(-1), uom="EA",
                    state="open", reason_code="shortage",
                ))
                # A real count also marks the expected item counted; only the variance
                # is left unfinished, which is what this close must refuse.
                from factoryflow.domain.counting import CountItem as _Item

                other.execute(
                    _Item.__table__.update().where(
                        _Item.plan_id == plan.id, _Item.identity_id == identity_id)
                    .values(state="counted"))
                other.commit()
            finally:
                other.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(cs, "acquire_scope_lock", hook)
    before = _facts(db)
    with pytest.raises(CountError, match="unfinished variance"):
        _client(db, world).invoke("CAP-CNT-011", {"plan_id": plan.id, "close": True})
    db.rollback()
    assert state["reached"] >= 1
    assert _facts(db)["holds"] == before["holds"], "no freeze was released"


def test_cancel_refused_when_plan_closed_while_waiting(db, world, monkeypatch):
    import factoryflow.services.count_service as cs

    identity_id = _identity(db, world)
    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["bin"].id],
    )
    db.commit()
    count_service.record_count(
        db, plan_id=plan.id, location_id=world["bin"].id, identity_id=identity_id,
        counted_qty=D(10), command_ref=f"c-{uuid4().hex[:8]}",
    )
    db.commit()
    real = cs.acquire_scope_lock
    state = {"reached": 0}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                plan_row = other.get(CountPlan, plan.id)
                state["original_plan_state"] = plan_row.state
                plan_row.state = "closed"
                other.commit()
            finally:
                other.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(cs, "acquire_scope_lock", hook)
    with pytest.raises(CountError, match="already closed"):
        _client(db, world).invoke("CAP-CNT-011", {
            "plan_id": plan.id, "close": False, "reason": "abandon",
        })
    db.rollback()
    assert state["reached"] >= 1
    assert db.get(CountPlan, plan.id).state == "closed", (
        "the competing close stands; this call did not cancel it"
    )
    restore = other_session()
    try:
        restore.get(CountPlan, plan.id).state = state["original_plan_state"]
        restore.commit()
    finally:
        restore.close()
