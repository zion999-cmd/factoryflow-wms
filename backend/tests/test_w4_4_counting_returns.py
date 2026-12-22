"""RP-01 W4-4 — counting range and return resources (real PostgreSQL).

Whole-location counting is preserved: the plan is refused unless the caller is authorised
for **every** stock object in the requested locations. Nothing is partially created.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.counting import CountPlan, CountScope
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,

    StockLedger,
    Warehouse,
)
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
NINE = ("CAP-CNT-001", "CAP-CNT-002", "CAP-CNT-003", "CAP-CNT-008", "CAP-CNT-009",
        "CAP-CNT-010", "CAP-CNT-011", "CAP-RET-003", "CAP-RET-005")


@pytest.fixture()
def world(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    box = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        box[wh.id] = dict(
            zone=zone,
            mixed=Location(warehouse_id=wh.id, code=f"M{wh.id}", name="Mixed", kind="bulk",
                           zone_id=zone.id, pick_sequence=1),
            single=Location(warehouse_id=wh.id, code=f"S{wh.id}", name="Single", kind="bulk",
                            zone_id=zone.id, pick_sequence=2),
            empty=Location(warehouse_id=wh.id, code=f"E{wh.id}", name="Empty", kind="bulk",
                           zone_id=zone.id, pick_sequence=3),
            dock=Location(warehouse_id=wh.id, code=f"DK{wh.id}", name="Dock", kind="dock",
                          zone_id=zone.id, pick_sequence=4),
        )
        db.add_all(list(box[wh.id].values()))
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    # mixed location holds both owners' stock; single location only owner X
    for owner, loc_key, qty in ((ox, "mixed", D(10)), (oy, "mixed", D(7)), (ox, "single", D(6))):
        lines = [PostingLine(location_id=box[wh_a.id][loc_key].id,
                             product_id=product.id, qty_change=qty, uom="EA",
                             movement_type="receipt", owner_id=owner.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=ox, oy=oy, product=product, box=box)


_ENGINE = None


def engine_session():
    global _ENGINE
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from factoryflow.config import settings

    if _ENGINE is None:
        _ENGINE = create_engine(settings.database_url)
    return sessionmaker(bind=_ENGINE)()


def _client(db, world, *, warehouses=None, owners=None,
            permissions=("count.write", "count.execute", "count.review", "count.read",
                         "count.approve", "count.post", "return.receive", "return.quality")):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses or {world["wh_a"].id}),
            owner_ids=set(owners or {world["ox"].id}),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return dict(
        plans=count(CountPlan),
        scopes=count(CountScope),
        holds=count(StockHold),
        ledger=count(StockLedger),
        balances=[
            (row.location_id, row.identity_id, str(row.on_hand), str(row.reserved),
             str(row.held))
            for row in db.execute(
                select(StockBalance).order_by(StockBalance.location_id,
                                              StockBalance.identity_id)
            ).scalars().all()
        ],
    )


def _open(db, world, client, *, locations, plan_no=None):
    return client.invoke("CAP-CNT-001", {
        "plan_no": plan_no or f"CP-{uuid4().hex[:8]}",
        "warehouse_id": world["wh_a"].id,
        "locations": [loc.id for loc in locations],
    })


def test_cnt001_single_owner_count_succeeds(db, world):
    client = _client(db, world, owners={world["ox"].id})
    result = _open(db, world, client, locations=[world["box"][world["wh_a"].id]["single"]])
    db.commit()
    assert result["plan_id"] is not None
    plan = db.get(CountPlan, result["plan_id"])
    assert plan.state in ("open", "counting")
    assert db.execute(
        select(func.count()).select_from(CountScope).where(CountScope.plan_id == plan.id)
    ).scalar_one() >= 1


def test_cnt001_mixed_owner_location_with_partial_authority_is_refused(db, world):
    client = _client(db, world, owners={world["ox"].id})
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _open(db, world, client, locations=[world["box"][world["wh_a"].id]["mixed"]])
    assert _facts(db) == before, "no plan, no scope, no hold, no balance change"


def test_cnt001_mixed_owner_location_with_full_authority_succeeds(db, world):
    client = _client(db, world, owners={world["ox"].id, world["oy"].id})
    result = _open(db, world, client, locations=[world["box"][world["wh_a"].id]["mixed"]])
    db.commit()
    assert db.get(CountPlan, result["plan_id"]).state in ("open", "counting")


def test_cnt001_one_unauthorised_location_rejects_the_whole_plan(db, world):
    client = _client(db, world, owners={world["ox"].id},
                     warehouses={world["wh_a"].id, world["wh_b"].id})
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _open(db, world, client, locations=[
            world["box"][world["wh_a"].id]["single"],
            world["box"][world["wh_b"].id]["single"],
        ])
    assert _facts(db) == before


def test_cnt001_existing_freeze_of_foreign_stock_still_blocks(db, world):
    """Foreign stock already frozen in the location cannot slip through.

    The refusal must come from the *owner scope*, not from an existing plan: the
    foreign stock is frozen by a quality hold, and no counting plan exists on that
    location, so the only reason left is that the caller is not authorised for the
    other owner's stock.
    """
    from factoryflow.domain.reservation import StockHold

    mixed = world["box"][world["wh_a"].id]["mixed"]
    identity_y = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    assert identity_y is not None
    hold = StockHold(
        scope="location", scope_ref="quality", location_id=mixed.id,
        identity_id=identity_y, qty=D(1), uom="EA", reason_code="quality",
        responsible="qa", state="open",
    )
    db.add(hold)
    db.commit()
    # No plan exists on this location yet, so an active-scope conflict cannot be the cause.
    assert db.execute(
        select(func.count()).select_from(CountScope).where(CountScope.location_id == mixed.id)
    ).scalar_one() == 0

    before = _facts(db)
    client = _client(db, world, owners={world["ox"].id})
    with pytest.raises(ScopeViolation) as refusal:
        _open(db, world, client, locations=[mixed])
    # The message must be about the owner scope, not about a plan.
    assert "owner" in refusal.value.internal_message
    assert _facts(db) == before
    db.refresh(hold)
    assert hold.state == "open"


def test_cnt001_empty_location_needs_an_explicit_range(db, world):
    client = _client(db, world, owners={world["ox"].id})
    result = _open(db, world, client, locations=[world["box"][world["wh_a"].id]["empty"]])
    db.commit()
    assert result["plan_id"] is not None, "an empty location is still a real counting range"


def test_cnt008_plan_view_is_authorised(db, world):
    client = _client(db, world, owners={world["ox"].id})
    opened = _open(db, world, client, locations=[world["box"][world["wh_a"].id]["single"]])
    db.commit()
    view = client.invoke("CAP-CNT-008", {"plan_id": opened["plan_id"]})
    assert view["plan"]["id"] == opened["plan_id"]
    # A principal outside the warehouse scope cannot read the same plan.
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_b"].id},
                owners={world["ox"].id}).invoke(
            "CAP-CNT-008", {"plan_id": opened["plan_id"]}
        )


def test_cnt008_foreign_plan_is_refused(db, world):
    from factoryflow.services import count_service

    plan = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:8]}", warehouse_id=world["wh_b"].id,
        locations=[world["box"][world["wh_b"].id]["single"].id],
    )
    db.commit()
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}).invoke(
            "CAP-CNT-008", {"plan_id": plan.id}
        )


def test_the_nine_are_formally_admitted(db, world):
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in NINE:
        assert capability_id in ADMITTED_CAPABILITIES


# ============== W4-4.1 F01/F03: persisted facts and freeze ownership =======
def _close(client, plan_id):
    return client.invoke("CAP-CNT-011", {"plan_id": plan_id, "close": True})


def _cancel(client, plan_id):
    return client.invoke("CAP-CNT-011", {
        "plan_id": plan_id, "close": False, "reason": "abandoned",
    })


def _hold_facts(db):
    from factoryflow.domain.reservation import StockHold, StockHoldAllocation

    return dict(
        holds=[
            (h.id, h.state, h.location_id, h.identity_id, h.count_scope_id, str(h.qty))
            for h in db.execute(select(StockHold).order_by(StockHold.id)).scalars()
        ],
        slices=[
            (s.id, s.hold_id, s.location_id, s.identity_id, str(s.qty))
            for s in db.execute(
                select(StockHoldAllocation).order_by(StockHoldAllocation.id)
            ).scalars()
        ],
    )


def _mixed_plan(db, world, *, owners):
    """A plan over the mixed location, created by a fully authorised principal."""
    from factoryflow.services import count_service

    client = _client(db, world, owners=set(owners))
    plan = client.invoke("CAP-CNT-001", {
        "plan_no": f"CP-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "locations": [world["box"][world["wh_a"].id]["mixed"].id],
    })
    db.commit()
    return plan["plan_id"]


def test_f01_partial_authority_cannot_close_a_mixed_plan(db, world):
    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    partial = _client(db, world, owners={world["ox"].id})
    before = _facts(db), _hold_facts(db)
    with pytest.raises(ScopeViolation):
        _close(partial, plan_id)
    db.rollback()
    assert (_facts(db), _hold_facts(db)) == before
    assert db.get(CountPlan, plan_id).state != "closed"


def test_f01_partial_authority_cannot_cancel_a_mixed_plan(db, world):
    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    partial = _client(db, world, owners={world["ox"].id})
    before = _facts(db), _hold_facts(db)
    with pytest.raises(ScopeViolation):
        _cancel(partial, plan_id)
    db.rollback()
    assert (_facts(db), _hold_facts(db)) == before


def test_f01_partial_authority_cannot_read_a_mixed_plan(db, world):
    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-CNT-008", {"plan_id": plan_id}
        )


def _count_and_settle_matching(db, plan_id):
    """Real count evidence for every expected item (matching the book), so a normal
    close has all items counted and all variances settled."""
    from factoryflow.domain.counting import CountItem, CountVariance
    from factoryflow.services import count_service

    for item in db.execute(select(CountItem).where(CountItem.plan_id == plan_id)).scalars().all():
        if item.identity_id is None:
            count_service.record_count(db, plan_id=plan_id, location_id=item.location_id,
                                       identity_id=None, counted_qty=D(0),
                                       command_ref=f"zero-{uuid4().hex[:10]}")
        else:
            balance = db.scalar(select(StockBalance).where(
                StockBalance.location_id == item.location_id,
                StockBalance.identity_id == item.identity_id))
            qty = D(balance.on_hand) if balance is not None else D(0)
            count_service.record_count(db, plan_id=plan_id, location_id=item.location_id,
                                       identity_id=item.identity_id, counted_qty=qty,
                                       uom=item.uom, command_ref=f"zero-{uuid4().hex[:10]}")
        db.flush()
    for variance in db.execute(select(CountVariance).where(
            CountVariance.plan_id == plan_id)).scalars().all():
        if variance.state == "open":
            count_service.review_variance(db, variance.id, reviewed_by="supervisor",
                                          reason_code="matching", accept=True)
            db.flush()
    db.commit()


def test_f01_full_authority_closes_the_mixed_plan(db, world):
    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    _count_and_settle_matching(db, plan_id)
    client = _client(db, world, owners={world["ox"].id, world["oy"].id})
    result = _close(client, plan_id)
    db.commit()
    assert result["state"] == "closed"


def test_f01_historical_plan_is_judged_by_persisted_facts(db, world):
    """Stock moved out later: the plan's own records still prove ownership."""
    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    # Remove the other owner's stock from the location afterwards.
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    mixed = world["box"][world["wh_a"].id]["mixed"]
    identity_y = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    lines = [PostingLine(location_id=mixed.id, product_id=world["product"].id,
                         qty_change=-D(7), uom="EA", movement_type="pick",
                         identity_id=identity_y)]
    post(db, command_ref=f"out-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    # A principal holding only owner X is still refused: the plan persisted owner Y.
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-CNT-008", {"plan_id": plan_id}
        )


def test_f03_unrelated_quality_hold_survives_close(db, world):
    from factoryflow.domain.reservation import StockHold

    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    identity_x = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["ox"].id)
    ).scalars().first()
    quality = StockHold(
        scope="location", scope_ref="quality", location_id=world["box"][world["wh_a"].id]["single"].id,
        identity_id=identity_x, qty=D(1), uom="EA", reason_code="quality",
        responsible="qa", state="open",
    )
    db.add(quality)
    db.commit()
    _count_and_settle_matching(db, plan_id)
    client = _client(db, world, owners={world["ox"].id, world["oy"].id})
    _close(client, plan_id)
    db.commit()
    db.refresh(quality)
    assert quality.state == "open", "an unrelated quality freeze is untouched"


def test_f03_hold_at_another_location_is_refused(db, world):
    """A hold that claims this scope but sits at another location is refused."""
    from factoryflow.domain.reservation import StockHold

    plan_id = _mixed_plan(db, world, owners={world["ox"].id, world["oy"].id})
    from factoryflow.domain.counting import CountScope

    plan_scope_ids = db.execute(
        select(CountScope.id).where(CountScope.plan_id == plan_id)
    ).scalars().all()
    hold = db.execute(
        select(StockHold).where(StockHold.count_scope_id.in_(plan_scope_ids))
    ).scalars().first()
    assert hold is not None, "the plan opened its own freeze"
    hold.location_id = world["box"][world["wh_a"].id]["single"].id  # not its scope's location
    db.commit()
    before = _hold_facts(db)
    # The shared freeze check itself must refuse the misfiled hold (§4: explicit
    # ScopeViolation, not "closed but not released").
    from factoryflow.security.authorization import authorize_count_freezes
    from factoryflow.security.authorization import DataScope

    data_scope = DataScope(
        warehouse_ids=frozenset({world["wh_a"].id}),
        owner_ids=frozenset({world["ox"].id, world["oy"].id}),
    )
    db.expire_all()  # re-read the mutated row from the database
    with pytest.raises(ScopeViolation):
        authorize_count_freezes(db, data_scope, plan_id)
    db.rollback()
    assert _hold_facts(db) == before
    assert db.get(CountPlan, plan_id).state != "closed"


def test_cnt001_foreign_stock_appearing_while_waiting_is_refused(db, world):
    """Another owner's stock arrives through the real receiving service while we wait.

    The competing transaction uses `inbound_service.confirm_receipt_line`, which takes the
    shared warehouse lock (`acquire_write_lock`) before posting, and commits. The counting
    call then takes the exclusive lock, re-reads the whole location and must refuse.
    """
    import factoryflow.services.count_service as cs
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput
    from factoryflow.domain.inbound import Receipt

    single = world["box"][world["wh_a"].id]["single"]
    dock = world["box"][world["wh_a"].id]["dock"]
    counted = [single, dock]  # the counting range: the bin and the receiving dock

    def _owners_at_location():
        rows = db.execute(
            select(InventoryIdentity.owner_id)
            .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
            .where(StockBalance.location_id.in_([loc.id for loc in counted]),
                   StockBalance.on_hand > 0)
        ).scalars().all()
        return sorted(set(rows))

    # Before the race the location holds only the authorised owner's stock.
    assert _owners_at_location() == [world["ox"].id]
    assert db.execute(
        select(func.count()).select_from(CountScope).where(
            CountScope.location_id.in_([loc.id for loc in counted])
        )
    ).scalar_one() == 0, "no counting plan exists yet"

    snapshot: dict = {}
    state = {"reached": 0, "competing_lock_order": []}

    real = cs.acquire_scope_lock

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = engine_session()
            try:
                # Real receiving path for the other owner, on the same location.
                order = inbound_service.create_inbound_order(
                    other, order_no=f"IN-{uuid4().hex[:8]}", owner_id=world["oy"].id,
                    warehouse_id=world["wh_a"].id,
                    lines=[InboundLineInput(product_id=world["product"].id,
                                            expected_qty=D(4))],
                )
                inbound_service.dispatch_inbound_order(other, order.id)
                receipt = inbound_service.create_receipt(
                    other, receipt_no=f"RC-{uuid4().hex[:8]}",
                    inbound_order_id=order.id, dock_location_id=dock.id,
                )
                inbound_service.register_arrival(other, receipt.id)
                # This call takes the shared warehouse lock before posting.
                inbound_service.confirm_receipt_line(
                    other, receipt_id=receipt.id, line_no=1, qty=D(4),
                    command_ref=f"c-{uuid4().hex[:8]}", hu_allocations=[],
                )
                other.commit()
            finally:
                other.close()
            snap = engine_session()
            try:
                snapshot.update(_facts(snap))
                snapshot["owners_at_location"] = sorted(
                    set(snap.execute(
                        select(InventoryIdentity.owner_id)
                        .join(StockBalance,
                              StockBalance.identity_id == InventoryIdentity.id)
                        .where(StockBalance.location_id.in_([loc.id for loc in counted]),
                               StockBalance.on_hand > 0)
                    ).scalars().all())
                )
            finally:
                snap.close()
        return real(session, warehouse_id)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cs, "acquire_scope_lock", hook)
        client = _client(db, world, owners={world["ox"].id})
        with pytest.raises(ScopeViolation) as refusal:
            _open(db, world, client, locations=counted)
        db.rollback()

    assert state["reached"] >= 1, "the hook fired at the exclusive lock"
    assert "owner" in refusal.value.internal_message
    # The competing commit really put two owners in the location.
    assert snapshot["owners_at_location"] == sorted([world["ox"].id, world["oy"].id])

    after = _facts(db)
    # Everything the competing transaction legitimately changed is visible; this call
    # added nothing on top of that snapshot.
    assert after["plans"] == snapshot["plans"], "no counting plan was created"
    assert after["scopes"] == snapshot["scopes"], "no counting scope was created"
    assert after["holds"] == snapshot["holds"], "no freeze was created"
    assert after["balances"] == snapshot["balances"]
    assert after["ledger"] == snapshot["ledger"]
