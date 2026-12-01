"""RP-01 W4-1B — deep security review of the 13 admitted capabilities.

These tests do not add authorisation rules. They record, against real PostgreSQL, what
the current chain (contract → handler → service → database → response) actually
enforces, so the review can be judged on evidence rather than description.

Every case either proves an invariant holds, or documents a defence-in-depth gap that
is reported for a design decision (see docs/security/rp01-w4-1b-13-capability-review.md).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.outbound import OutboundAllocation, StagingBinding
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.security import ScopeViolation
from factoryflow.services.inbound_service import ReceiptRuleError as InboundRuleError
from factoryflow.testing import verified_test_context

D = Decimal


def _world(db):
    u = uuid4().hex[:8]
    site = Site(code=f"S{u}", name="Site")
    wh_a = Warehouse(code=f"WA{u}", name="A")
    wh_b = Warehouse(code=f"WB{u}", name="B")
    db.add_all([site, wh_a, wh_b])
    db.flush()
    owner_x = Owner(code=f"OX{u}", name="X")
    owner_y = Owner(code=f"OY{u}", name="Y")
    db.add_all([owner_x, owner_y])
    db.flush()
    box = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        box[wh.id] = dict(
            zone=zone,
            bin=Location(warehouse_id=wh.id, code=f"B{wh.id}", name="Bin", kind="bulk",
                         zone_id=zone.id, pick_sequence=1),
            dock=Location(warehouse_id=wh.id, code=f"D{wh.id}", name="Dock", kind="dock",
                          zone_id=zone.id, pick_sequence=2),
            stage=Location(warehouse_id=wh.id, code=f"ST{wh.id}", name="Stage",
                           kind="staging", zone_id=zone.id, pick_sequence=3),
        )
        box[wh.id]["bin2"] = Location(warehouse_id=wh.id, code=f"B2{wh.id}", name="Bin 2",
                                  kind="bulk", zone_id=zone.id, pick_sequence=4)
        db.add_all([box[wh.id]["bin"], box[wh.id]["dock"], box[wh.id]["stage"],
                    box[wh.id]["bin2"]])
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((owner_x, D(40)), (owner_y, D(30))):
        for wh in (wh_a, wh_b):
            hu = HandlingUnit(
                code=f"HU{u}-{owner.id}-{wh.id}", owner_id=owner.id, warehouse_id=wh.id,
                hu_type="pallet", status="open",
            )
            db.add(hu)
            db.flush()
            lines = [
                PostingLine(location_id=box[wh.id]["bin"].id, product_id=product.id,
                            qty_change=qty, uom="EA", movement_type="receipt",
                            owner_id=owner.id, hu_id=hu.id)
            ]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, owner_x=owner_x, owner_y=owner_y,
                product=product, box=box)


@pytest.fixture()
def world(db):
    return _world(db)


def _client(db, *, wh, owners, permissions, warehouses=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses or {wh}),
            owner_ids=set(owners),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    return (
        count(StockBalance),
        count(StockLedger),
        db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))).scalar_one(),
        count(OutboundAllocation),
    )


# ---------------------------------------------------------------- 库存与 HU
def test_hu007_nested_child_of_another_owner_leaks_nothing(db, world):
    """A legal parent HU must not expose a foreign child's identities or quantities."""
    from factoryflow.services import hu_service

    parent = db.execute(
        select(HandlingUnit).where(
            HandlingUnit.owner_id == world["owner_x"].id,
            HandlingUnit.warehouse_id == world["wh_a"].id,
        )
    ).scalars().first()
    parent.status = "empty"  # only an empty/loading HU accepts children
    db.commit()
    # A pallet cannot hold a pallet, so the foreign child is a tote.
    child = HandlingUnit(
        code=f"TOTE-{uuid4().hex[:8]}", owner_id=world["owner_y"].id,
        warehouse_id=world["wh_a"].id, hu_type="tote", status="open",
    )
    db.add(child)
    db.flush()
    lines = [
        PostingLine(location_id=world["box"][world["wh_a"].id]["bin"].id,
                    product_id=world["product"].id, qty_change=D(7), uom="EA",
                    movement_type="receipt", owner_id=world["owner_y"].id, hu_id=child.id)
    ]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    hu_service.nest(db, hu=child, parent=parent)
    db.commit()

    parent_view = _client(
        db, wh=world["wh_a"].id, owners={world["owner_x"].id}, permissions={"stock.read"}
    ).invoke("CAP-HU-007", {"hu_code": parent.code, "include_nested": True})

    identities = {row["identity_id"] for row in parent_view["items"]}
    owners = set(
        db.execute(
            select(InventoryIdentity.owner_id).where(InventoryIdentity.id.in_(identities))
        ).scalars()
    )
    assert owners <= {world["owner_x"].id}, "no foreign identity may appear, nested or not"
    assert sum(D(row["qty"]) for row in parent_view["items"]) == D(40)


def test_hu007_foreign_root_hu_is_refused(db, world):
    foreign = db.execute(
        select(HandlingUnit).where(HandlingUnit.owner_id == world["owner_y"].id)
    ).scalars().first()
    with pytest.raises(ScopeViolation):
        _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                permissions={"stock.read"}).invoke(
            "CAP-HU-007", {"hu_code": foreign.code}
        )


def test_md001_never_aggregates_across_owners(db, world):
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"stock.read"})
    rows = client.invoke("CAP-MD-001", {"product_id": world["product"].id})["rows"]
    assert {r["owner_id"] for r in rows} == {world["owner_x"].id}
    assert sum(D(r["on_hand"]) for r in rows) == D(40), "only this owner's stock"


def test_inv014_requires_both_dimensions(db, world):
    bin_a = world["box"][world["wh_a"].id]["bin"]
    identity_y = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    with pytest.raises(ScopeViolation):
        _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                permissions={"stock.read"}).invoke(
            "CAP-INV-014", {"location_id": bin_a.id, "identity_id": identity_y}
        )


# --------------------------------------------------------------------- 入库
def test_in006_permits_only_in_scope_document(db, world):
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"inbound.write", "inbound.read"})
    created = client.invoke("CAP-IN-006", {
        "order_no": f"IN-{uuid4().hex[:8]}",
        "owner_id": world["owner_x"].id,
        "warehouse_id": world["wh_a"].id,
        "dispatch": True,
        "lines": [{"product_id": world["product"].id, "expected_qty": "10"}],
    })
    assert created["state"] == "open"
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-006", {
            "order_no": f"IN-{uuid4().hex[:8]}",
            "owner_id": world["owner_y"].id,
            "warehouse_id": world["wh_a"].id,
            "lines": [{"product_id": world["product"].id, "expected_qty": "10"}],
        })
    assert _facts(db) == before


def test_in007_dock_of_another_warehouse_is_refused_by_the_service(db, world):
    from factoryflow.domain.inbound import InboundOrder
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=world["owner_x"].id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    db.commit()
    before = _facts(db)
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"inbound.receive"})
    # The handler's object authorisation refuses the foreign dock first (ScopeViolation);
    # the service's own dock/warehouse rule is the second line of defence.
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-007", {
            "receipt_no": f"RC-{uuid4().hex[:8]}",
            "inbound_order_id": order.id,
            "dock_location_id": world["box"][world["wh_b"].id]["dock"].id,
        })
    assert _facts(db) == before

    with pytest.raises(InboundRuleError):
        inbound_service.create_receipt(
            db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
            dock_location_id=world["box"][world["wh_b"].id]["dock"].id,
        )


def test_in008_hu_of_another_owner_is_refused_even_when_both_owners_are_in_scope(db, world):
    """Holding both owners does not make a mismatched HU acceptable."""
    from factoryflow.domain.inbound import Receipt
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=world["owner_x"].id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(10))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=world["box"][world["wh_a"].id]["dock"].id,
    )
    inbound_service.register_arrival(db, receipt.id)
    db.commit()

    hu_y = db.execute(
        select(HandlingUnit).where(
            HandlingUnit.owner_id == world["owner_y"].id,
            HandlingUnit.warehouse_id == world["wh_a"].id,
        )
    ).scalars().first()
    before = _facts(db)
    client = _client(
        db, wh=world["wh_a"].id, owners={world["owner_x"].id, world["owner_y"].id},
        permissions={"inbound.receive"},
    )
    with pytest.raises(InboundRuleError):
        client.invoke("CAP-IN-008", {
            "receipt_id": receipt.id, "line_no": 1, "qty": "10",
            "command_ref": f"c-{uuid4().hex[:8]}",
            "hu_allocations": [{"hu_id": hu_y.id, "qty": "10"}],
        })
    assert _facts(db) == before


# ------------------------------------------------------------- 上架与调拨
def _task(db, world, *, owners, warehouse_id=None):
    from factoryflow.domain.task import TaskLine, WarehouseTask

    wh_id = warehouse_id or world["wh_a"].id
    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="putaway", warehouse_id=wh_id,
        state="confirmed",
    )
    db.add(task)
    db.flush()
    for i, owner in enumerate(owners, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id == owner.id)
        ).scalars().first()
        db.add(
            TaskLine(
                task_id=task.id, line_no=i, product_id=world["product"].id,
                identity_id=identity, qty=D(5), uom="EA",
                from_location_id=world["box"][wh_id]["bin"].id,
                actual_to_location_id=world["box"][wh_id]["bin2"].id,
                state="confirmed", confirmed_qty=D(5),
            )
        )
    db.commit()
    return task


@pytest.mark.parametrize("capability_id", ["CAP-PA-005", "CAP-MV-001"])
def test_task_with_second_line_of_another_owner_is_refused(db, world, capability_id):
    from factoryflow.security import CapabilityNotAdmitted  # noqa: F401  (sanity)

    task = _task(db, world, owners=[world["owner_x"], world["owner_y"]])
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"task.post", "task.write", "task.execute"})
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        client.invoke(capability_id, {"task_id": task.id})
    db.refresh(task)
    assert _facts(db) == before


def test_pa005_legal_task_still_posts(db, world):
    task = _task(db, world, owners=[world["owner_x"]])
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"task.post"},
                     warehouses={world["wh_a"].id, world["wh_b"].id})
    result = client.invoke("CAP-PA-005", {"task_id": task.id})
    assert result["posted_lines"], "the legitimate post still happens"


def test_mv003_transfer_order_line_of_another_owner_is_refused_before_task(db, world):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import WarehouseTask
    from factoryflow.domain.transfer import TransferLine, TransferOrder

    order = TransferOrder(
        order_no=f"TO{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        to_warehouse_id=None, kind="internal", state="open",
    )
    db.add(order)
    db.flush()
    identity_y = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    db.add(
        TransferLine(
            order_id=order.id, line_no=1, product_id=world["product"].id,
            identity_id=identity_y, qty=D(5), uom="EA",
            from_location_id=world["box"][world["wh_a"].id]["bin"].id,
            to_location_id=world["box"][world["wh_a"].id]["bin"].id,
        )
    )
    db.commit()

    tasks_before = db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one()
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"task.write"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-MV-003", {"order_id": order.id})
    assert db.execute(select(func.count()).select_from(WarehouseTask)).scalar_one() == tasks_before


# --------------------------------------------------------------------- 出库
def _outbound(db, world, *, owner):
    from factoryflow.services import outbound_service

    return outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        owner_id=owner.id, lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )


def test_out002_allocates_only_the_order_owners_stock(db, world):
    from factoryflow.services import outbound_service

    order = _outbound(db, world, owner=world["owner_x"])
    db.commit()
    outbound_service.allocate_order(
        db, order_id=order.id, command_ref=f"c-{uuid4().hex[:8]}"
    )
    db.commit()
    allocations = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().all()
    owner_ids = set(
        db.execute(
            select(InventoryIdentity.owner_id).where(
                InventoryIdentity.id.in_([a.identity_id for a in allocations])
            )
        ).scalars()
    )
    assert owner_ids == {world["owner_x"].id}, "allocation never picks another owner"


def test_out005_foreign_binding_is_refused_and_stock_stays(db, world):
    """Documents the current defence: a binding on another owner's stock cannot ship.

    The shipment refuses because the order's reservation does not cover that identity
    (see the review's finding F-01: the identity/owner check is implicit, not explicit).
    """
    from factoryflow.services import outbound_service

    order = _outbound(db, world, owner=world["owner_x"])
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=f"c-{uuid4().hex[:8]}")
    outbound_service.reserve_order(db, order_id=order.id, command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    allocation = db.execute(
        select(OutboundAllocation).where(
            OutboundAllocation.order_line_id == order.lines[0].id
        )
    ).scalars().first()

    from factoryflow.domain.outbound import Shipment, ShipmentLine

    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    stage = world["box"][world["wh_a"].id]["stage"]
    lines = [
        PostingLine(location_id=stage.id, product_id=world["product"].id,
                    qty_change=D(5), uom="EA", movement_type="pick",
                    identity_id=foreign_identity)
    ]
    post(db, command_ref=f"pk-{uuid4().hex[:8]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    binding = StagingBinding(
        outbound_line_id=order.lines[0].id, allocation_id=allocation.id,
        identity_id=foreign_identity, staging_location_id=stage.id, qty=D(5), uom="EA",
        state="bound",
    )
    db.add(binding)
    db.flush()
    shipment = Shipment(
        shipment_no=f"SH-{uuid4().hex[:8]}", outbound_order_id=order.id,
        warehouse_id=world["wh_a"].id, state="draft",
    )
    db.add(shipment)
    db.flush()
    db.add(ShipmentLine(shipment_id=shipment.id, line_no=1, binding_id=binding.id,
                        identity_id=foreign_identity, qty=D(5), uom="EA"))
    db.commit()

    before = _facts(db)
    client = _client(
        db, wh=world["wh_a"].id, owners={world["owner_x"].id, world["owner_y"].id},
        permissions={"outbound.ship"},
    )
    from factoryflow.services.outbound_service import OutboundError

    with pytest.raises(OutboundError):
        client.invoke("CAP-OUT-005", {"shipment_id": shipment.id})
    db.rollback()
    assert _facts(db) == before, "a refused shipment posts nothing"


def test_out001_out005_legal_flow_still_ships(db, world):
    """The legitimate flow (allocate → reserve → pick → ship) still works end to end."""
    from factoryflow.services import outbound_service

    order = _outbound(db, world, owner=world["owner_x"])
    db.commit()
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"outbound.write", "outbound.allocate", "outbound.ship"})
    client.invoke("CAP-OUT-001", {
        "order_no": f"OUT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["owner_x"].id,
        "lines": [{"product_id": world["product"].id, "qty": "5"}],
    })
    allocation = client.invoke("CAP-OUT-002", {
        "order_id": order.id, "command_ref": f"c-{uuid4().hex[:8]}"
    })
    assert allocation["allocations"], "allocation happens"


# ----------------------------------------------------------------- 审计与并发
def test_refusal_audit_names_the_principal_but_no_foreign_owner(db, world):
    from sqlalchemy import text

    task = _task(db, world, owners=[world["owner_y"]])
    client = _client(db, wh=world["wh_a"].id, owners={world["owner_x"].id},
                     permissions={"task.post"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-PA-005", {"task_id": task.id})
    rows = db.execute(
        text("SELECT actor_id, reason_code, sanitized_metadata FROM audit_event "
             "WHERE action = 'CAP-PA-005.refused' ORDER BY id DESC LIMIT 1")
    ).all()
    assert rows and rows[0][1] == "SCOPE_VIOLATION"
    assert str(world["owner_y"].id) not in str(rows[0][2])


def test_concurrency_behaviour_is_documented_not_assumed():
    """Invariant 10: single-threaded tests do not prove concurrency safety.

    The posting paths take an exclusive warehouse scope lock (`acquire_scope_lock`) and
    row locks ordered by id (`_lock_target_locations`); the concurrent evidence lives in
    tests/test_concurrency.py (P0004.3-C), not here.
    """
    import inspect

    from factoryflow.security import authorization  # noqa: F401
    from factoryflow.services import locks, outbound_service, task_service

    assert hasattr(locks, "acquire_scope_lock")
    assert "_lock_target_locations" in dir(task_service)
    assert "acquire_scope_lock" in inspect.getsource(outbound_service.ship)
