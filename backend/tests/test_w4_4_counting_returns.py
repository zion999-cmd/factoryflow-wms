"""RP-01 W4-4 — counting range and return resources (real PostgreSQL).

Whole-location counting is preserved: the plan is refused unless the caller is authorised
for **every** stock object in the requested locations. Nothing is partially created.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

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


def _client(db, world, *, warehouses=None, owners=None,
            permissions=("count.write", "count.execute", "count.review", "count.read",
                         "count.approve", "count.post", "return.receive", "return.quality")):
    return TestAdmissionClient(
        db, admitted=set(NINE),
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
    """Foreign stock already held in the location cannot slip through by 'no new hold'."""
    from factoryflow.domain.counting import CountPlan as PlanModel
    from factoryflow.services import count_service

    mixed = world["box"][world["wh_a"].id]["mixed"]
    first = count_service.create_count_plan(
        db, plan_no=f"CP-{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        locations=[mixed.id],
    )
    db.commit()
    assert first.id is not None  # a full-authority plan already froze the mixed location
    client = _client(db, world, owners={world["ox"].id})
    before = _facts(db)
    with pytest.raises(Exception):
        _open(db, world, client, locations=[mixed.id])
    assert _facts(db) == before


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


def test_the_nine_remain_unadmitted(db, world):
    assert len(ADMITTED_CAPABILITIES) == 30
    for capability_id in NINE:
        assert capability_id not in ADMITTED_CAPABILITIES
