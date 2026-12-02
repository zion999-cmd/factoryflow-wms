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
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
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
    return TestAdmissionClient(
        db,
        admitted=set(FOUR),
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
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}).invoke(
            "CAP-OUT-003", {"order_id": order.id, "command_ref": f"r-{uuid4().hex[:8]}"}
        )
    assert _facts(db) == before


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
    db.commit()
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


def test_the_four_are_wired_but_not_admitted(db, world):
    assert len(ADMITTED_CAPABILITIES) == 26
    for capability_id in FOUR:
        assert capability_id not in ADMITTED_CAPABILITIES
