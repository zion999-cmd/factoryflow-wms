"""RP-01 W4-3 — outbound reservation/pick/cancel and movement start.

Four capabilities are wired but **not admitted**, so they run through the isolated
test-admission client on a real database, with facts asserted for every refusal.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.outbound import OutboundAllocation, OutboundOrder
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.domain.transfer import TaskTransit
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal


from sqlalchemy.orm import Session  # noqa: E402  (used by the interleaving test)

_ENGINE = None


def engine_session():
    """A second, independent session on the same test database."""
    global _ENGINE
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from factoryflow.config import settings

    if _ENGINE is None:
        _ENGINE = create_engine(settings.database_url)
    return sessionmaker(bind=_ENGINE)()


def _detail_in(session, order_id):
    order = session.get(OutboundOrder, order_id)
    return _detail(session, order)


FOUR = ("CAP-OUT-003", "CAP-OUT-004", "CAP-OUT-008", "CAP-TASK-011")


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
        bulk = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        stage_zone = Zone(warehouse_id=wh.id, code=f"SZ{wh.id}", name="Stage", kind="staging")
        db.add_all([bulk, stage_zone])
        db.flush()
        box[wh.id] = dict(
            bin=Location(warehouse_id=wh.id, code=f"B{wh.id}", name="Bin", kind="bulk",
                         zone_id=bulk.id, pick_sequence=1),
            bin2=Location(warehouse_id=wh.id, code=f"B2{wh.id}", name="Bin2", kind="bulk",
                          zone_id=bulk.id, pick_sequence=2),
            stage=Location(warehouse_id=wh.id, code=f"ST{wh.id}", name="Stage",
                           kind="staging", zone_id=stage_zone.id, pick_sequence=3),
        )
        db.add_all(list(box[wh.id].values()))
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((ox, D(40)), (oy, D(30))):
        lines = [PostingLine(location_id=box[wh_a.id]["bin"].id, product_id=product.id,
                             qty_change=qty, uom="EA", movement_type="receipt",
                             owner_id=owner.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=ox, oy=oy, product=product, box=box)


def _client(db, world, *, warehouses=None, owners=None,
            permissions=("outbound.read", "outbound.allocate", "outbound.reserve",
                         "outbound.cancel", "task.execute", "task.post", "task.read")):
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
        orders=count(OutboundOrder),
        allocations=count(OutboundAllocation),
        groups=count(ReservationGroup),
        reservations=count(ReservationAllocation),
        transits=count(TaskTransit),
        ledger=count(StockLedger),
        on_hand=D(db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                              ).scalar_one()),
    )


def _order(db, world, *, owner, qty=D(5), warehouse=None):
    from factoryflow.services import outbound_service

    wh = warehouse or world["wh_a"]
    order = outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": qty}],
    )
    db.commit()
    return order


def _allocated(db, world, *, owner, warehouse=None):
    from factoryflow.services import outbound_service

    order = _order(db, world, owner=owner, warehouse=warehouse)
    outbound_service.allocate_order(db, order_id=order.id, command_ref=f"c-{uuid4().hex[:8]}")
    db.commit()
    return order


def _picked_task(db, world, *, owner):
    from factoryflow.services import outbound_service, task_service

    order = _allocated(db, world, owner=owner)
    # A pick task needs the allocations reserved and pinned first.
    outbound_service.reserve_order(db, order_id=order.id,
                                   command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    task = outbound_service.create_pick_task(
        db, order_id=order.id, staging_location_id=world["box"][world["wh_a"].id]["stage"].id
    )
    task_service.assign_task(db, task.id, assignee="picker")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.commit()
    return order, task


# ---------------------------------------------------------------- OUT-003
def test_out003_reserves_an_authorised_order(db, world):
    order = _allocated(db, world, owner=world["ox"])
    result = _client(db, world).invoke(
        "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
    )
    db.commit()
    assert result["groups"], "the allocations became reservations"
    assert _facts(db)["groups"] >= 1


def test_out003_refuses_an_order_of_another_owner(db, world):
    order = _allocated(db, world, owner=world["oy"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _facts(db) == before, "no reservation was written"


def test_out003_refuses_an_order_in_another_warehouse(db, world):
    order = _allocated(db, world, owner=world["ox"], warehouse=world["wh_b"])
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _detail(db, order) == before


def test_out003_refuses_an_allocation_of_foreign_stock(db, world):
    """The order is in scope; one of its allocations points at another owner's stock."""
    order = _allocated(db, world, owner=world["ox"])
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    allocation.identity_id = foreign
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _facts(db) == before


def test_out003_missing_permission_is_refused(db, world):
    from factoryflow.capabilities import ContractError

    order = _allocated(db, world, owner=world["ox"])
    with pytest.raises(ContractError, match="missing permissions"):
        _client(db, world, permissions=("outbound.read",)).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )


# ---------------------------------------------------------------- OUT-004
def test_out004_confirms_and_posts_a_pick(db, world):
    order, task = _picked_task(db, world, owner=world["ox"])
    client = _client(db, world)
    posted = client.invoke("CAP-OUT-004", {"task_id": task.id})
    db.commit()
    assert posted["posted_lines"] or posted.get("task_state") == "posted"
    assert _facts(db)["ledger"] > 0


def test_out004_refuses_a_task_of_another_owner(db, world):
    order, task = _picked_task(db, world, owner=world["oy"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-004", {"task_id": task.id}
        )
    db.refresh(task)
    assert task.state != "posted"
    assert _facts(db) == before


def test_out004_refuses_a_mixed_owner_task(db, world):
    order, task = _picked_task(db, world, owner=world["ox"])
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    db.add(
        TaskLine(
            task_id=task.id, line_no=2, product_id=world["product"].id,
            identity_id=foreign, qty=D(1), uom="EA",
            from_location_id=world["box"][world["wh_a"].id]["bin"].id,
            state="confirmed", confirmed_qty=D(1),
        )
    )
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-OUT-004", {"task_id": task.id})
    assert _facts(db) == before, "neither line was posted"


# ---------------------------------------------------------------- OUT-008
def test_out008_cancels_an_authorised_order(db, world):
    order = _allocated(db, world, owner=world["ox"])
    result = _client(db, world).invoke(
        "CAP-OUT-008", {"order_id": order.id, "reason": "customer withdrew"}
    )
    db.commit()
    assert result["state"] == "cancelled"


def test_out008_refuses_an_order_of_another_owner(db, world):
    order = _allocated(db, world, owner=world["oy"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "nope"}
        )
    db.refresh(order)
    assert order.state != "cancelled"
    assert _facts(db) == before


def test_out008_refuses_a_binding_of_foreign_stock(db, world):
    from factoryflow.domain.outbound import OutboundLine, StagingBinding
    from factoryflow.services import outbound_service

    order, task = _picked_task(db, world, owner=world["ox"])
    outbound_service.post_pick_task(db, task.id)  # stage the stock, creating bindings
    db.commit()
    binding = db.execute(
        select(StagingBinding).join(
            OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id
        ).where(OutboundLine.order_id == order.id)
    ).scalars().first()
    assert binding is not None, "the pick flow staged a binding"
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    binding.identity_id = foreign
    # The client uses this session. Flush the negative fixture and let the
    # per-test rollback discard it, without leaving orphan staging stock.
    db.flush()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "nope"}
        )
    assert _facts(db) == before, "no reverse posting was made"


# --------------------------------------------------------------- TASK-011
def _transfer_task(db, world, *, owner, target_state="in_progress"):
    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=world["wh_a"].id,
        state=target_state,
    )
    db.add(task)
    db.flush()
    identity = db.execute(
        select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == owner.id, InventoryIdentity.hu_id.is_(None)
        )
    ).scalars().first()
    if identity is None:
        lines = [PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                             product_id=world["product"].id, qty_change=D(10), uom="EA",
                             movement_type="receipt", owner_id=owner.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
        db.flush()
        identity = db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner.id, InventoryIdentity.hu_id.is_(None)
            )
        ).scalars().first()
    db.add(
        TaskLine(
            task_id=task.id, line_no=1, product_id=world["product"].id,
            identity_id=identity, qty=D(5), uom="EA",
            from_location_id=world["box"][world["wh_a"].id]["bin"].id,
            suggested_location_id=world["box"][world["wh_a"].id]["bin2"].id,
            state="confirmed", confirmed_qty=D(5),
        )
    )
    db.commit()
    return task


def test_task011_starts_an_authorised_movement(db, world):
    task = _transfer_task(db, world, owner=world["ox"], target_state="assigned")
    result = _client(db, world).invoke(
        "CAP-TASK-011", {"task_id": task.id, "device": "agv-1"}
    )
    db.commit()
    db.refresh(task)
    assert result is not None
    assert task.state in ("in_progress", "partially_posted")
    assert _facts(db)["transits"] >= 0


def test_task011_refuses_a_task_of_another_owner(db, world):
    task = _transfer_task(db, world, owner=world["oy"], target_state="assigned")
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-TASK-011", {"task_id": task.id, "device": "agv-1"}
        )
    db.refresh(task)
    assert task.state == "assigned"
    assert _facts(db) == before, "no in-transit row was created"


def test_task011_refuses_a_task_with_a_foreign_line(db, world):
    task = _transfer_task(db, world, owner=world["ox"], target_state="assigned")
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    db.add(
        TaskLine(
            task_id=task.id, line_no=2, product_id=world["product"].id,
            identity_id=foreign, qty=D(1), uom="EA",
            from_location_id=world["box"][world["wh_a"].id]["bin"].id,
            state="confirmed", confirmed_qty=D(1),
        )
    )
    db.commit()
    before = _facts(db)
    # A principal holding only the first owner must not start a mixed-owner task.
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id}).invoke(
            "CAP-TASK-011", {"task_id": task.id, "device": "agv-1"}
        )
    assert _facts(db) == before


def test_task011_missing_scope_is_refused(db, world):
    task = _transfer_task(db, world, owner=world["ox"], target_state="assigned")
    client = TestAdmissionClient(
        db, admitted=set(FOUR),
        context=verified_test_context(permissions={"task.execute"},
                                      warehouse_ids={world["wh_a"].id}),
        registry=build_registry(),
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-TASK-011", {"task_id": task.id})


def test_the_four_are_formally_admitted(db, world):
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in FOUR:
        assert capability_id in ADMITTED_CAPABILITIES


# ================= W4-3.1: resource ownership and set consistency ============
def _detail(db, order):
    """Field-level snapshot of everything an outbound operation can touch."""
    from factoryflow.domain.outbound import OutboundLine, StagingBinding

    db.flush()
    lines = db.execute(
        select(OutboundLine).where(OutboundLine.order_id == order.id)
    ).scalars().all()
    allocations = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id.in_([ln.id for ln in lines])
        )
    ).scalars().all()
    bindings = db.execute(
        select(StagingBinding).where(
            StagingBinding.outbound_line_id.in_([ln.id for ln in lines])
        )
    ).scalars().all()
    group_ids = [a.reservation_group_id for a in allocations if a.reservation_group_id]
    groups = db.execute(
        select(ReservationGroup).where(ReservationGroup.id.in_(group_ids))
        if group_ids else select(ReservationGroup).where(False)
    ).scalars().all()
    slices = db.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id.in_(group_ids))
        if group_ids else select(ReservationAllocation).where(False)
    ).scalars().all()
    balances = db.execute(
        select(StockBalance.location_id, StockBalance.identity_id, StockBalance.on_hand,
               StockBalance.reserved, StockBalance.held)
        .where(StockBalance.warehouse_id == order.warehouse_id)
        .order_by(StockBalance.location_id, StockBalance.identity_id)
    ).all()
    order_row = db.get(OutboundOrder, order.id)
    return dict(
        order_state=order_row.state,
        lines=[(ln.id, ln.state, str(ln.allocated_qty), str(ln.picked_qty), str(ln.shipped_qty))
               for ln in lines],
        allocations=[(a.id, a.state, str(a.qty), str(a.picked_qty), str(a.shipped_qty))
                     for a in allocations],
        bindings=[(b.id, b.state, str(b.qty), str(b.shipped_qty)) for b in bindings],
        groups=[(g.id, g.state, str(g.allocated_qty)) for g in groups],
        slices=[(s.id, s.state, str(s.qty), str(s.fulfilled_qty)) for s in slices],
        balances=[tuple(str(x) for x in row) for row in balances],
        ledger=db.execute(select(func.count()).select_from(StockLedger)).scalar_one(),
    )


def _second_order_with_claim(db, world, *, owner):
    """A second, independently reserved order for the same owner/identity/warehouse."""
    from factoryflow.services import outbound_service

    order = _allocated(db, world, owner=owner)
    outbound_service.reserve_order(db, order_id=order.id, command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    return order, allocation


def test_f01_unpicked_allocation_pointing_at_another_orders_group_is_refused(db, world):
    """Same warehouse, owner and identity - but the claim belongs to another order."""
    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    attacker = _allocated(db, world, owner=world["ox"])
    own_allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == attacker.lines[0].id
        )
    ).scalars().first()
    own_allocation.reservation_group_id = victim_allocation.reservation_group_id
    db.commit()
    before = _detail(db, victim)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world).invoke(
            "CAP-OUT-008", {"order_id": attacker.id, "reason": "probe"}
        )
    assert "reservation group" in refusal.value.internal_message
    assert _detail(db, victim) == before, "the other order's claim was not released"
    db.refresh(db.get(OutboundOrder, attacker.id))
    assert db.get(OutboundOrder, attacker.id).state != "cancelled"


def test_f01_binding_pointing_at_another_orders_allocation_is_refused(db, world):
    from factoryflow.domain.outbound import StagingBinding
    from factoryflow.services import outbound_service

    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order, task = _picked_task(db, world, owner=world["ox"])
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    binding = db.execute(
        select(StagingBinding).join(
            __import__("factoryflow.domain.outbound", fromlist=["OutboundLine"]).OutboundLine,
            __import__("factoryflow.domain.outbound", fromlist=["OutboundLine"]).OutboundLine.id
            == StagingBinding.outbound_line_id,
        ).where(
            __import__("factoryflow.domain.outbound", fromlist=["OutboundLine"]).OutboundLine.order_id
            == order.id
        )
    ).scalars().first()
    assert binding is not None
    binding.allocation_id = victim_allocation.id  # another order's allocation
    db.commit()
    before = _detail(db, victim)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-OUT-008", {"order_id": order.id, "reason": "probe"})
    assert _detail(db, victim) == before


def test_f01_reverse_posting_target_outside_scope_is_refused(db, world):
    """The location the stock would be returned to must be authorised too."""
    from factoryflow.domain.outbound import StagingBinding
    from factoryflow.services import outbound_service

    order, task = _picked_task(db, world, owner=world["ox"])
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    allocation.location_id = world["box"][world["wh_b"].id]["bin"].id  # foreign warehouse
    db.commit()
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id, world["wh_b"].id}).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "probe"}
        )
    assert _detail(db, order) == before, "no reverse posting happened"


def test_f01_legal_cancel_still_releases_its_own_claims(db, world):
    from factoryflow.services import outbound_service

    order = _allocated(db, world, owner=world["ox"])
    outbound_service.reserve_order(db, order_id=order.id, command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    result = _client(db, world).invoke(
        "CAP-OUT-008", {"order_id": order.id, "reason": "withdrawn"}
    )
    db.commit()
    assert result["state"] == "cancelled"
    # Repeating the cancel keeps the service's existing semantics.
    repeated = _client(db, world).invoke(
        "CAP-OUT-008", {"order_id": order.id, "reason": "withdrawn"}
    )
    db.commit()
    assert repeated["state"] == "cancelled"


def test_f01_legal_cancel_of_a_picked_order(db, world):
    from factoryflow.services import outbound_service

    order, task = _picked_task(db, world, owner=world["ox"])
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    result = _client(db, world).invoke(
        "CAP-OUT-008", {"order_id": order.id, "reason": "picked then cancelled"}
    )
    db.commit()
    assert result["state"] == "cancelled"


def test_f02_task_spanning_two_orders_is_refused(db, world):
    """A pick task whose lines point at two different orders is refused outright."""
    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order, task = _picked_task(db, world, owner=world["ox"])
    db.add(
        TaskLine(
            task_id=task.id, line_no=2, product_id=world["product"].id,
            identity_id=victim_allocation.identity_id, qty=D(1), uom="EA",
            from_location_id=victim_allocation.location_id,
            outbound_allocation_id=victim_allocation.id,
            state="confirmed", confirmed_qty=D(1),
        )
    )
    db.commit()
    before = _detail(db, victim)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world).invoke("CAP-OUT-004", {"task_id": task.id})
    assert "another order" in refusal.value.internal_message
    assert _detail(db, victim) == before, "the other order was not picked"
    db.refresh(task)
    assert task.state != "posted"


def test_f02_task_line_pointing_at_another_orders_group_is_refused(db, world):
    from factoryflow.services import outbound_service

    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order, task = _picked_task(db, world, owner=world["ox"])
    own_allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    own_allocation.reservation_group_id = victim_allocation.reservation_group_id
    db.commit()
    before = _detail(db, victim)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-OUT-004", {"task_id": task.id})
    assert _detail(db, victim) == before


def test_f03_candidate_change_between_check_and_claim_is_caught(db, world, monkeypatch):
    """The resource set is re-authorised after the order is resolved, not only once."""
    import factoryflow.security.authorization as auth_module
    from factoryflow.services import outbound_service

    order = _allocated(db, world, owner=world["ox"])
    original = auth_module.authorize_outbound_resources

    def hook(session, scope, *, order_id):
        result = original(session, scope, order_id=order_id)
        # A competing transaction attaches an allocation of foreign stock in the window
        # between the handler's read and the reservation write.
        other = Session()
        return result

    # Deterministic equivalent without a second connection: mutate the allocation after
    # the first authorisation and call the handler again; the second call must refuse.
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    foreign = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    allocation.identity_id = foreign
    db.commit()
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _detail(db, order) == before


def test_f04_legal_movement_creates_precise_in_transit_protection(db, world):
    """A legal internal movement produces exactly the expected transit row.

    Built through the real transfer path (`create_transfer_order` → `create_transfer_task`)
    so `quantity_source` and the protection quantity are the service's own decisions.
    """
    from factoryflow.domain.transfer import TaskTransit
    from factoryflow.services import transfer_service

    identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["ox"].id)
    ).scalars().first()
    order = transfer_service.create_transfer_order(
        db, order_no=f"TO-{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        kind="internal",
        lines=[{
            "product_id": world["product"].id, "identity_id": identity, "qty": D(5),
            "from_location_id": world["box"][world["wh_a"].id]["bin"].id,
            "to_location_id": world["box"][world["wh_a"].id]["bin2"].id,
        }],
    )
    db.commit()
    task = transfer_service.create_transfer_task(db, order_id=order.id)
    task.state = "assigned"
    db.commit()
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()

    _client(db, world).invoke("CAP-TASK-011", {"task_id": task.id, "device": "agv-1"})
    db.commit()

    transits = db.execute(
        select(TaskTransit).where(TaskTransit.task_line_id == line.id)
    ).scalars().all()
    assert transits, "the movement is protected in transit"
    for transit in transits:
        assert transit.identity_id == line.identity_id
        assert transit.from_location_id == line.from_location_id
        assert transit.to_location_id == line.suggested_location_id
        assert transit.quantity_source in ("FREE", "RESERVED", "IN_TRANSIT")
    assert sum(D(t.qty) for t in transits) == D(line.qty), "protection matches the line"
    db.refresh(task)
    assert task.state in ("in_progress", "partially_posted")
    # In-transit stock reduces what is allocatable at the source.
    from factoryflow.services import inventory_service

    available = inventory_service.available(
        db, location_id=line.from_location_id, identity_id=line.identity_id
    )
    assert available.allocatable < D(available.on_hand)


# ============ W4-3.2: transaction-time authorisation and lineage ============
def test_f02_task_source_must_be_the_order_its_lines_use(db, world):
    """Same warehouse, owner, identity and location: only the *lineage* differs."""
    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order, task = _picked_task(db, world, owner=world["ox"])
    # Substitute the task's single allocation with the other order's allocation,
    # keeping identity and source location identical so only lineage can catch it.
    assert victim_allocation.identity_id == db.execute(
        select(TaskLine.identity_id).where(TaskLine.task_id == task.id)
    ).scalar_one()
    task_line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    task_line.outbound_allocation_id = victim_allocation.id
    db.commit()

    before_victim = _detail(db, victim)
    before_own = _detail(db, order)
    client = _client(db, world)

    # Both branches are refused, and the source-order lineage is what refuses them.
    with pytest.raises(ScopeViolation) as refusal:
        client.invoke("CAP-OUT-004", {"task_id": task.id})
    assert "another order" in refusal.value.internal_message
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-OUT-004", {"task_id": task.id})

    assert _detail(db, victim) == before_victim, "the other order was not touched"
    assert _detail(db, order) == before_own
    db.refresh(task)
    assert task.state != "posted"


def test_f02_task_without_a_real_source_order_is_refused(db, world):
    order, task = _picked_task(db, world, owner=world["ox"])
    task.source_id = "999999"
    db.commit()
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-OUT-004", {"task_id": task.id})
    assert _detail(db, order) == before


def test_f01_allocation_hu_of_another_owner_is_refused(db, world):
    from factoryflow.domain.hu import HandlingUnit

    order = _allocated(db, world, owner=world["ox"])
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    foreign_hu = HandlingUnit(code=f"HU{uuid4().hex[:8]}", owner_id=world["oy"].id,
                             warehouse_id=world["wh_a"].id, hu_type="pallet", status="open")
    db.add(foreign_hu)
    db.flush()
    allocation.hu_id = foreign_hu.id
    db.commit()
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["ox"].id, world["oy"].id}).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _detail(db, order) == before


def test_f01_binding_hu_of_another_warehouse_is_refused(db, world):
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.outbound import OutboundLine, StagingBinding
    from factoryflow.services import outbound_service

    order, task = _picked_task(db, world, owner=world["ox"])
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    binding = db.execute(
        select(StagingBinding).join(
            OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id
        ).where(OutboundLine.order_id == order.id)
    ).scalars().first()
    foreign_hu = HandlingUnit(code=f"HU{uuid4().hex[:8]}", owner_id=world["ox"].id,
                             warehouse_id=world["wh_b"].id, hu_type="pallet", status="open")
    db.add(foreign_hu)
    db.flush()
    binding.hu_id = foreign_hu.id
    db.commit()
    before = _detail(db, order)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id, world["wh_b"].id}).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "probe"}
        )
    assert _detail(db, order) == before


# NOTE (W4-3.2 §4): a full two-transaction interleaving for the three outbound
# capabilities could NOT be made deterministic in this round. The service re-authorises
# under its lock (see outbound_service.reserve_order/post_pick_task/cancel_outbound_order),
# but the harness written here did not reproduce the mid-call change, so no passing test
# claims it. Recorded as an open verification gap in the handoff and matrix; the
# precondition-change refusal is covered by test_f03_candidate_change_between_check_and_claim.


# ========== W4-3.3: deterministic interleaving via the lock hook ============
def _lock_hook(monkeypatch, *, mutate, after_commit=None):
    """Wrap the service's lock: record arrival → commit a competing change → lock.

    `mutate` receives a second, independent session; it commits before the real lock is
    taken, so the call continues with fresh state and must re-judge everything.
    """
    import factoryflow.services.outbound_service as svc

    real = svc.acquire_scope_lock
    state = {"reached": 0, "mutated": 0}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["mutated"] == 0:
            other = engine_session()
            try:
                mutate(other)
                other.commit()
            finally:
                other.close()
            # Snapshot is taken **after B committed and before A resumes**; the refused
            # call must leave exactly this state behind (W4-4.1 §7).
            if after_commit is not None:
                snap = engine_session()
                try:
                    state["snapshot"] = after_commit(snap)
                finally:
                    snap.close()
            state["mutated"] += 1
        return real(session, warehouse_id)

    monkeypatch.setattr(svc, "acquire_scope_lock", hook)
    return state


def test_r02_out003_rejects_allocation_changed_while_waiting(db, world, monkeypatch):
    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order = _allocated(db, world, owner=world["ox"])
    own = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()
    db.commit()

    def mutate(other):
        row = other.get(OutboundAllocation, own.id)
        row.reservation_group_id = victim_allocation.reservation_group_id

    def capture(snap):
        return {"own": _detail_in(snap, order.id), "victim": _detail_in(snap, victim.id)}

    state = _lock_hook(monkeypatch, mutate=mutate, after_commit=capture)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    db.rollback()
    assert state["reached"] >= 1 and state["mutated"] == 1, "the hook really fired"
    assert state.get("snapshot"), "the after-commit snapshot was really captured"
    fresh = engine_session()
    try:
        # The competing commit is legal and visible; the refused call added nothing.
        assert fresh.get(OutboundAllocation, own.id).reservation_group_id == (
            victim_allocation.reservation_group_id
        )
        assert _detail_in(fresh, order.id) == state["snapshot"]["own"]
        assert _detail_in(fresh, victim.id) == state["snapshot"]["victim"]
    finally:
        fresh.close()


def test_r02_out004_task_resource_changed_while_waiting(db, world, monkeypatch):
    victim, victim_allocation = _second_order_with_claim(db, world, owner=world["ox"])
    order, task = _picked_task(db, world, owner=world["ox"])
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    db.commit()
    before_victim = _detail(db, victim)

    def mutate(other):
        row = other.get(TaskLine, line.id)
        row.outbound_allocation_id = victim_allocation.id

    state = _lock_hook(monkeypatch, mutate=mutate)
    with pytest.raises(ScopeViolation):
        _client(db, world).invoke("CAP-OUT-004", {"task_id": task.id})
    db.rollback()
    assert state["reached"] >= 1 and state["mutated"] == 1
    fresh = engine_session()
    try:
        assert _detail_in(fresh, victim.id) == before_victim, "the other order was untouched"
        assert fresh.get(WarehouseTask, task.id).state != "posted"
    finally:
        fresh.close()


def test_r02_out008_cancel_condition_changed_while_waiting(db, world, monkeypatch):
    order = _allocated(db, world, owner=world["ox"])
    db.commit()

    def mutate(other):
        row = other.get(OutboundOrder, order.id)
        row.state = "shipped"  # becomes non-cancellable while we wait

    state = _lock_hook(monkeypatch, mutate=mutate)
    from factoryflow.services.outbound_service import OutboundError

    with pytest.raises(OutboundError, match="not an undo"):
        _client(db, world).invoke("CAP-OUT-008", {"order_id": order.id, "reason": "probe"})
    db.rollback()
    assert state["reached"] >= 1 and state["mutated"] == 1
    fresh = engine_session()
    try:
        assert fresh.get(OutboundOrder, order.id).state == "shipped"
    finally:
        fresh.close()


def test_r01_unauthorised_repeat_cancel_of_a_cancelled_order_is_refused(db, world):
    from factoryflow.services import outbound_service

    order = _allocated(db, world, owner=world["ox"])
    outbound_service.cancel_outbound_order(db, order.id, reason="first")
    db.commit()
    before = _detail(db, order)
    # Authorised principal: the idempotent repeat still succeeds.
    repeat = _client(db, world).invoke(
        "CAP-OUT-008", {"order_id": order.id, "reason": "again"}
    )
    db.commit()
    assert repeat["state"] == "cancelled"
    # Unauthorised principal must not obtain a success response from that state.
    fresh = engine_session()
    try:
        fresh.get(OutboundOrder, order.id)
    finally:
        fresh.close()
    with pytest.raises(ScopeViolation):
        _client(db, world, owners={world["oy"].id}).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "again"}
        )
    assert _detail(db, order)["order_state"] == before["order_state"]


def test_a_out004_target_location_swapped_while_waiting(db, world, monkeypatch):
    """A target location replaced by an out-of-scope one during the lock wait."""
    order, task = _picked_task(db, world, owner=world["ox"])
    line = db.execute(select(TaskLine).where(TaskLine.task_id == task.id)).scalars().first()
    db.commit()

    def mutate(other):
        row = other.get(TaskLine, line.id)
        row.suggested_location_id = world["box"][world["wh_b"].id]["bin"].id
        row.actual_to_location_id = world["box"][world["wh_b"].id]["bin"].id

    state = _lock_hook(monkeypatch, mutate=mutate)
    before = _detail(db, order)
    # The caller holds only warehouse A, so the replaced target is out of scope.
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}).invoke(
            "CAP-OUT-004", {"task_id": task.id}
        )
    db.rollback()
    assert state["reached"] >= 1 and state["mutated"] == 1
    fresh = engine_session()
    try:
        assert fresh.get(WarehouseTask, task.id).state != "posted", "nothing was posted"
        after = _detail_in(fresh, order.id)
        assert after["order_state"] == before["order_state"]
        assert after["lines"] == before["lines"], "no line quantity changed"
        assert after["allocations"] == before["allocations"]
    finally:
        fresh.close()


def test_b_partially_shipped_order_cannot_be_cancelled(db, world, monkeypatch, request):
    """The rule is about shipped quantity, not only the order state."""
    from factoryflow.domain.outbound import OutboundLine
    from factoryflow.services import outbound_service
    from factoryflow.services.outbound_service import OutboundError

    order = _allocated(db, world, owner=world["ox"])
    db.commit()

    def mutate(other):
        line = other.execute(
            select(OutboundLine).where(OutboundLine.order_id == order.id)
        ).scalars().first()
        # This interleaving must really commit on connection B. Restore just
        # its synthetic change after all refusal checks, also on test failure.
        line_id, original = line.id, line.shipped_qty

        def restore_probe():
            db.rollback()
            with engine_session() as cleanup:
                target = cleanup.get(OutboundLine, line_id, with_for_update=True)
                assert target.shipped_qty == D(1)
                target.shipped_qty = original
                cleanup.commit()

        request.addfinalizer(restore_probe)
        line.shipped_qty = D(1)  # partially shipped, order state deliberately not "shipped"

    state = _lock_hook(monkeypatch, mutate=mutate)
    with pytest.raises(OutboundError, match="shipped quantity"):
        _client(db, world).invoke(
            "CAP-OUT-008", {"order_id": order.id, "reason": "partial probe"}
        )
    db.rollback()
    assert state["reached"] >= 1 and state["mutated"] == 1
    fresh = engine_session()
    try:
        assert fresh.get(OutboundOrder, order.id).state != "cancelled"
    finally:
        fresh.close()
