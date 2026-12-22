"""RP-01 W4-4.1 — the seven counting capabilities as one real business loop.

Every step goes through CapabilityClient.invoke(); no service is called directly to stand in
for a capability. Initial stock 10, counted 8: after approval the book is still 10, after
posting it is 8 with a -2 adjustment movement, and closing releases this plan's freezes only.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.approval import InMemoryApprovalRegistry
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.counting import CountAdjustment, CountPlan, CountScope, CountVariance
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold, StockHoldAllocation
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
PERMS = ("count.write", "count.execute", "count.review", "count.read", "count.approve",
         "count.post")
SEVEN = ("CAP-CNT-001", "CAP-CNT-002", "CAP-CNT-003", "CAP-CNT-008", "CAP-CNT-009",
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
    bin_ = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                    zone_id=zone.id, pick_sequence=1)
    other = Location(warehouse_id=wh.id, code=f"O{u}", name="Other", kind="bulk",
                     zone_id=zone.id, pick_sequence=2)
    db.add_all([bin_, other])
    db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA")
    db.add(product)
    db.flush()
    lines = [PostingLine(location_id=bin_.id, product_id=product.id, qty_change=D(10),
                         uom="EA", movement_type="receipt", owner_id=owner.id)]
    post(db, command_ref=f"rcv-{u}", payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
    ).scalars().first()
    return dict(wh=wh, owner=owner, product=product, bin=bin_, other=other,
                identity=identity)


def _client(db, world, *, owners=None, permissions=PERMS, verifier=None,
            principal="test-principal"):
    return CapabilityClient(
        db,
        context=verified_test_context(
            principal_id=principal,
            permissions=set(permissions), warehouse_ids={world["wh"].id},
            owner_ids=set(owners or {world["owner"].id}),
        ),
        registry=build_registry(),
        approval_verifier=verifier,
    )


def _on_hand(db, world):
    return D(
        db.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == world["bin"].id,
                StockBalance.identity_id == world["identity"],
            )
        ).scalar_one()
    )


def _registry():
    return InMemoryApprovalRegistry(secret=b"k" * 32)


def _grant(variance, registry=None):
    """Issue the approval token and return it; the client verifies it server-side."""
    registry = registry or _registry()
    return registry.issue(
        capability_id="CAP-CNT-009", approver="qa-lead",
        # Bound to the variance *and* to the adjustment quantity and action; the
        # client resolves delta/action from the database before comparing.
        scope={"variance_id": variance.id, "delta": str(variance.delta),
               "action": "adjust"},
    )


def test_seven_capabilities_complete_one_counting_loop(db, world):
    registry = _registry()
    client = _client(db, world, verifier=registry)
    ledger_before = db.execute(select(func.count()).select_from(StockLedger)).scalar_one()

    # ① CNT-001 create the plan: the whole location is frozen as-is.
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
        "locations": [world["bin"].id],
    })
    db.commit()
    plan_id = plan["plan_id"]
    holds = db.execute(
        select(StockHold).where(StockHold.count_scope_id.is_not(None))
    ).scalars().all()
    assert holds, "creating the plan froze the counted stock"
    assert _on_hand(db, world) == D(10)

    # ② CNT-002 record 8 against a book of 10.
    recorded = client.invoke("CAP-CNT-002", {
        "plan_id": plan_id, "location_id": world["bin"].id,
        "identity_id": world["identity"], "counted_qty": "8",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    assert recorded["result_id"] is not None
    assert _on_hand(db, world) == D(10), "recording never moves stock"

    # ③ CNT-003 review the variance.
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan_id)
    ).scalars().first()
    reviewed = _client(db, world, principal="qa-reviewer").invoke("CAP-CNT-003", {
        "variance_id": variance.id, "reason_code": "miscount",
    })
    db.commit()
    assert reviewed["state"] == "reviewed"
    assert _on_hand(db, world) == D(10)

    # ④ CNT-009 approve with a real verified grant.
    approved = client.invoke(
        "CAP-CNT-009",
        {"variance_id": variance.id, "command_ref": f"a-{uuid4().hex[:8]}",
         "reason": "counted short"},
        approval=_grant(variance, registry),
    )
    db.commit()
    adjustment_id = approved["adjustment_id"]
    assert approved["state"] == "approved"
    assert approved["approval_grant_id"], "the adjustment records its approval"
    assert _on_hand(db, world) == D(10)

    # ⑤ CNT-010 post the adjustment.
    posted = client.invoke("CAP-CNT-010", {"adjustment_id": adjustment_id})
    db.commit()
    assert posted["state"] == "posted"
    assert _on_hand(db, world) == D(8), "the book now matches the count"
    movements = db.execute(
        select(StockLedger.qty_change).where(
            StockLedger.movement_type == "count_adjustment",
            StockLedger.identity_id == world["identity"],
            StockLedger.location_id == world["bin"].id,
        )
    ).scalars().all()
    assert movements == [D(-2)], "exactly one -2 adjustment movement for this stock"

    # ⑥ CNT-008 read the facts back through the capability.
    view = client.invoke("CAP-CNT-008", {"plan_id": plan_id})["plan"]
    assert view["id"] == plan_id
    variance_row = db.get(CountVariance, variance.id)
    adjustment_row = db.get(CountAdjustment, adjustment_id)
    assert variance_row.state in ("reviewed", "adjusted", "closed", "posted")
    assert adjustment_row.state == "posted"

    # ⑦ CNT-011 close the plan and release this plan's freezes only.
    closed = client.invoke("CAP-CNT-011", {"plan_id": plan_id, "close": True})
    db.commit()
    assert closed["state"] == "closed"
    plan_scope_ids = db.execute(
        select(CountScope.id).where(CountScope.plan_id == plan_id)
    ).scalars().all()
    plan_holds = db.execute(
        select(StockHold).where(StockHold.count_scope_id.in_(plan_scope_ids))
    ).scalars().all()
    assert plan_holds, "the plan opened freezes"
    assert all(h.state == "released" for h in plan_holds), "this plan's freezes are released"
    assert db.execute(
        select(func.count()).select_from(StockLedger)
    ).scalar_one() == ledger_before + 1, "exactly one adjustment movement"


def test_unrelated_hold_survives_the_whole_loop(db, world):
    quality = StockHold(
        scope="location", scope_ref="quality", location_id=world["other"].id,
        identity_id=world["identity"], qty=D(1), uom="EA", reason_code="quality",
        responsible="qa", state="open",
    )
    db.add(quality)
    db.commit()
    client = _client(db, world)
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
        "locations": [world["other"].id],
    })
    db.commit()
    # The empty location still needs its explicit physical check before a normal close.
    client.invoke("CAP-CNT-002", {
        "plan_id": plan["plan_id"], "location_id": world["other"].id,
        "counted_qty": "0", "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    client.invoke("CAP-CNT-011", {"plan_id": plan["plan_id"], "close": True})
    db.commit()
    db.refresh(quality)
    assert quality.state == "open", "an unrelated quality freeze is untouched"


def test_create_and_cancel_through_the_capability(db, world):
    client = _client(db, world)
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
        "locations": [world["bin"].id],
    })
    db.commit()
    cancelled = client.invoke("CAP-CNT-011", {
        "plan_id": plan["plan_id"], "close": False, "reason": "wrong area",
    })
    db.commit()
    assert cancelled["state"] == "cancelled"
    assert db.get(CountPlan, plan["plan_id"]).state == "cancelled"
    scope_ids = db.execute(
        select(CountScope.id).where(CountScope.plan_id == plan["plan_id"])
    ).scalars().all()
    for hold in db.execute(
        select(StockHold).where(StockHold.count_scope_id.in_(scope_ids))
    ).scalars():
        assert hold.state == "released"


def test_approve_with_valid_grant_but_outsider_is_refused(db, world):
    client = _client(db, world)
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
        "locations": [world["bin"].id],
    })
    db.commit()
    client.invoke("CAP-CNT-002", {
        "plan_id": plan["plan_id"], "location_id": world["bin"].id,
        "identity_id": world["identity"], "counted_qty": "8",
        "command_ref": f"c-{uuid4().hex[:8]}",
    })
    db.commit()
    variance = db.execute(
        select(CountVariance).where(CountVariance.plan_id == plan["plan_id"])
    ).scalars().first()
    _client(db, world, principal="qa-reviewer").invoke(
        "CAP-CNT-003", {"variance_id": variance.id, "reason_code": "miscount"})
    db.commit()
    db.refresh(variance)
    registry = _registry()
    grant = _grant(variance, registry)
    outsider = _client(db, world, owners={world["owner"].id + 999}, verifier=registry)
    with pytest.raises(ScopeViolation):
        outsider.invoke(
            "CAP-CNT-009",
            {"variance_id": variance.id, "command_ref": f"a-{uuid4().hex[:8]}",
         "reason": "counted short"},
            approval=grant,
        )
    db.rollback()
    assert db.execute(
        select(func.count()).select_from(CountAdjustment).where(
            CountAdjustment.variance_id == variance.id
        )
    ).scalar_one() == 0


def test_missing_permission_is_refused(db, world):
    from factoryflow.capabilities import ContractError

    client = _client(db, world, permissions=("count.read",))
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-CNT-001", {
            "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
            "locations": [world["bin"].id],
        })


def test_idempotent_replay_and_its_refusal(db, world):
    client = _client(db, world)
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:6]}", "warehouse_id": world["wh"].id,
        "locations": [world["bin"].id],
    })
    db.commit()
    command_ref = f"c-{uuid4().hex[:8]}"
    first = client.invoke("CAP-CNT-002", {
        "plan_id": plan["plan_id"], "location_id": world["bin"].id,
        "identity_id": world["identity"], "counted_qty": "8", "command_ref": command_ref,
    })
    db.commit()
    replay = client.invoke("CAP-CNT-002", {
        "plan_id": plan["plan_id"], "location_id": world["bin"].id,
        "identity_id": world["identity"], "counted_qty": "8", "command_ref": command_ref,
    })
    db.commit()
    assert replay["result_id"] == first["result_id"]
    # An outsider replaying the same command must not get a success answer.
    outsider = _client(db, world, owners={world["owner"].id + 999})
    with pytest.raises(ScopeViolation):
        outsider.invoke("CAP-CNT-002", {
            "plan_id": plan["plan_id"], "location_id": world["bin"].id,
            "identity_id": world["identity"], "counted_qty": "8",
            "command_ref": command_ref,
        })


def test_capabilities_are_formally_admitted(db, world):
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in SEVEN:
        assert capability_id in ADMITTED_CAPABILITIES
