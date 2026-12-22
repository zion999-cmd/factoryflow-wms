"""RP-01 W4-4.1 — lock-time authorisation for the three counting write services."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from factoryflow.capabilities.approval import InMemoryApprovalRegistry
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
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.security import ScopeViolation
from factoryflow.security.authorization import DataScope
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


def _client(db, world, *, owners=None, principal="test-principal"):
    return CapabilityClient(
        db,
        context=verified_test_context(
            principal_id=principal,
            permissions=set(PERMS), warehouse_ids={world["wh"].id},
            owner_ids=set(owners or {world["owner"].id}),
        ),
        registry=build_registry(),
    )


def _identity(db, world):
    return db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner"].id)
    ).scalars().first()


def _plan(db, world):
    from factoryflow.services import count_service

    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:6]}", warehouse_id=world["wh"].id,
        locations=[world["bin"].id],
    )
    db.commit()
    return plan


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        results=[(r.id, str(r.counted_qty), r.command_ref) for r in db.execute(
            select(CountResult).order_by(CountResult.id)).scalars()],
        variances=[(v.id, v.state) for v in db.execute(
            select(CountVariance).order_by(CountVariance.id)).scalars()],
        adjustments=[(a.id, a.state) for a in db.execute(
            select(CountAdjustment).order_by(CountAdjustment.id)).scalars()],
        ledger=count(StockLedger),
        balances=[
            (r.location_id, r.identity_id, str(r.on_hand))
            for r in db.execute(
                select(StockBalance).order_by(StockBalance.location_id,
                                              StockBalance.identity_id)
            ).scalars()
        ],
        holds=[(h.id, h.state) for h in db.execute(
            select(StockHold).order_by(StockHold.id)).scalars()],
    )


# ------------------------------------------------------------- record_count
def test_record_count_and_idempotent_replay(db, world):
    plan = _plan(db, world)
    identity_id = _identity(db, world)
    client = _client(db, world)
    command_ref = f"c-{uuid4().hex[:8]}"
    first = client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": identity_id, "counted_qty": "8", "command_ref": command_ref,
    })
    db.commit()
    before = _facts(db)
    replay = client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": identity_id, "counted_qty": "8", "command_ref": command_ref,
    })
    db.commit()
    assert replay["result_id"] == first["result_id"]
    assert _facts(db) == before, "the replay wrote nothing new"


def test_record_count_off_book_stock_is_allowed(db, world):
    """Counting stock the book does not know about is legitimate."""
    from factoryflow.domain.models import InventoryIdentity as Identity

    plan = _plan(db, world)
    db.add(Identity(owner_id=world["owner"].id, product_id=world["product"].id,
                    uom="EA", quality_status="BLOCKED"))
    db.flush()
    off_book = db.execute(
        select(Identity.id).where(
            Identity.quality_status == "BLOCKED",
            Identity.owner_id == world["owner"].id,
        )
    ).scalars().first()
    client = _client(db, world)
    result = client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": off_book, "counted_qty": "3",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    assert result["result_id"] is not None


def test_record_count_refused_when_plan_closed_while_waiting(db, world, monkeypatch):
    import factoryflow.services.count_service as cs

    plan = _plan(db, world)
    identity_id = _identity(db, world)
    real = cs.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                other.get(CountPlan, plan.id).state = "closed"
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
    from factoryflow.services.task_service import TaskStateError

    with pytest.raises(TaskStateError):
        _client(db, world).invoke("CAP-CNT-002", {
            "plan_id": plan.id, "location_id": world["bin"].id,
            "identity_id": identity_id, "counted_qty": "8",
            "command_ref": f"c-{uuid4().hex[:8]}",
        })
    db.rollback()
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert _facts(db)["results"] == state["snapshot"]["results"], "nothing was recorded"


# ---------------------------------------------------------- review_variance
def test_review_variance_is_authorised(db, world):
    plan = _plan(db, world)
    identity_id = _identity(db, world)
    client = _client(db, world)
    client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": identity_id, "counted_qty": "8",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    reviewed = _client(db, world, principal="qa-reviewer").invoke("CAP-CNT-003", {
        "variance_id": variance.id, "reason_code": "miscount",
    })
    db.commit()
    assert reviewed["state"] == "reviewed"


def test_review_refused_when_result_changes_while_waiting(db, world, monkeypatch):
    import factoryflow.services.count_service as cs

    plan = _plan(db, world)
    identity_id = _identity(db, world)
    client = _client(db, world)
    client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": identity_id, "counted_qty": "8",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()

    real = cs.acquire_scope_lock
    state = {"reached": 0}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                other.get(CountResult, variance.count_result_id).counted_qty = D(6)
                other.commit()
            finally:
                other.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(cs, "acquire_scope_lock", hook)
    with pytest.raises(ScopeViolation):
        _client(db, world, principal="qa-reviewer").invoke(
            "CAP-CNT-003", {"variance_id": variance.id, "reason_code": "miscount"})
    db.rollback()
    assert state["reached"] >= 1
    db.refresh(variance)
    assert variance.state == "open", "the variance was not reviewed"


# ------------------------------------------------------ approve_adjustment
def _reviewed_variance(db, world):
    plan = _plan(db, world)
    identity_id = _identity(db, world)
    client = _client(db, world)
    client.invoke("CAP-CNT-002", {
        "plan_id": plan.id, "location_id": world["bin"].id,
        "identity_id": identity_id, "counted_qty": "8",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan.id)
    ).scalars().first()
    _client(db, world, principal="qa-reviewer").invoke(
        "CAP-CNT-003", {"variance_id": variance.id, "reason_code": "miscount"})
    db.commit()
    db.refresh(variance)
    return plan, variance


def _grant(variance):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    return registry.verify(registry.issue(
        capability_id="CAP-CNT-005", approver="qa-lead",
        scope={"variance_id": variance.id, "delta": str(variance.delta), "action": "adjust"},
    ))


def test_approve_with_a_valid_grant_succeeds(db, world):
    plan, variance = _reviewed_variance(db, world)
    from factoryflow.services import count_service

    adjustment = count_service.approve_adjustment(
        db, variance.id, grant=_grant(variance), command_ref=f"a-{uuid4().hex[:8]}",
        data_scope=DataScope(
            warehouse_ids=frozenset({world["wh"].id}),
            owner_ids=frozenset({world["owner"].id}),
        ),
    )
    db.commit()
    assert adjustment.state == "approved"


def test_approve_with_valid_grant_but_foreign_scope_is_refused(db, world):
    plan, variance = _reviewed_variance(db, world)
    from factoryflow.services import count_service

    outsider = DataScope(
        warehouse_ids=frozenset({world["wh"].id}),
        owner_ids=frozenset({world["owner"].id + 999}),
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        count_service.approve_adjustment(
            db, variance.id, grant=_grant(variance),
            command_ref=f"a-{uuid4().hex[:8]}", data_scope=outsider,
        )
    assert _facts(db) == before


def test_approve_refused_when_variance_state_changes_while_waiting(db, world, monkeypatch):
    import factoryflow.services.count_service as cs

    plan, variance = _reviewed_variance(db, world)
    real = cs.acquire_scope_lock
    state = {"reached": 0}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                other.get(CountVariance, variance.id).state = "rejected"
                other.commit()
            finally:
                other.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(cs, "acquire_scope_lock", hook)
    with pytest.raises(CountError, match="must be reviewed first"):
        _client(db, world).invoke("CAP-CNT-009", {
            "variance_id": variance.id, "command_ref": f"a-{uuid4().hex[:8]}",
        }, approval=None) if False else cs.approve_adjustment(
            db, variance.id, grant=_grant(variance),
            command_ref=f"a-{uuid4().hex[:8]}",
            data_scope=DataScope(
                warehouse_ids=frozenset({world["wh"].id}),
                owner_ids=frozenset({world["owner"].id}),
            ),
        )
    db.rollback()
    assert state["reached"] >= 1
    assert db.execute(
        select(func.count()).select_from(CountAdjustment).where(
            CountAdjustment.variance_id == variance.id
        )
    ).scalar_one() == 0
