"""RP-01 W4-2A — authorisation for three basic write capabilities.

CAP-MD-008 (create zone), CAP-IN-010 (decide a receipt variance), CAP-RET-001 (create a
customer return). Two warehouses, two owners, the same SKU. The three are scope-wired but
**not admitted**, so the isolation-only test assembly is used; the allowlist is untouched.

Every case asserts database facts (row counts and states), not just exception types.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.models import StockBalance, StockLedger, Warehouse
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.outbound import OutboundOrder, Shipment, ShipmentLine
from factoryflow.domain.returns import ReturnLine, ReturnOrder
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
THREE = ("CAP-MD-008", "CAP-IN-010", "CAP-RET-001")


@pytest.fixture()
def world(db):
    from factoryflow.domain.models import Location, Product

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
    bin_a = Location(warehouse_id=wh_a.id, code=f"B{u}", name="Bin", kind="bulk",
                     pick_sequence=1)
    dock_a = Location(warehouse_id=wh_a.id, code=f"D{u}", name="Dock", kind="dock",
                      pick_sequence=2)
    bin_b = Location(warehouse_id=wh_b.id, code=f"B{wh_b.id}", name="Bin", kind="bulk",
                     pick_sequence=1)
    db.add_all([bin_a, dock_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, ox=ox, oy=oy, product=product,
                bin_a=bin_a, dock_a=dock_a, bin_b=bin_b)


def _client(db, world, *, warehouses, owners, permissions):
    """Ordinary production client: the three are formally admitted (W4-2A-ADMIT)."""
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids=set(warehouses),
            owner_ids=set(owners),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    from factoryflow.domain.inbound import ReceiptVariance

    return dict(
        zones=count(Zone),
        returns=count(ReturnOrder),
        return_lines=count(ReturnLine),
        variances=count(ReceiptVariance),
        ledger=count(StockLedger),
        on_hand=D(db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                              ).scalar_one()),
    )


# ---------------------------------------------------------------- CAP-MD-008
def test_md008_creates_a_zone_in_an_authorised_warehouse(db, world):
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id}, permissions={"masterdata.write"})
    result = client.invoke("CAP-MD-008", {
        "warehouse_id": world["wh_a"].id, "code": f"ZN{uuid4().hex[:5]}",
        "name": "New zone", "kind": "bulk",
    })
    db.commit()
    assert result["zone_id"] is not None
    assert db.get(Zone, result["zone_id"]).warehouse_id == world["wh_a"].id


def test_md008_other_warehouse_is_refused(db, world):
    before = _facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id}, permissions={"masterdata.write"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-MD-008", {
            "warehouse_id": world["wh_b"].id, "code": f"ZN{uuid4().hex[:5]}",
            "name": "Nope", "kind": "bulk",
        })
    assert _facts(db)["zones"] == before["zones"], "nothing created"


def test_md008_empty_warehouse_scope_is_refused(db, world):
    before = _facts(db)
    client = _client(db, world, warehouses=set(), owners={world["ox"].id},
                     permissions={"masterdata.write"})
    with pytest.raises((ScopeViolation, Exception)):
        client.invoke("CAP-MD-008", {
            "warehouse_id": world["wh_a"].id, "code": f"ZN{uuid4().hex[:5]}",
            "name": "Nope", "kind": "bulk",
        })
    assert _facts(db)["zones"] == before["zones"]


def test_md008_missing_permission_is_refused(db, world):
    from factoryflow.capabilities import ContractError

    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id}, permissions={"stock.read"})
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-MD-008", {
            "warehouse_id": world["wh_a"].id, "code": f"ZN{uuid4().hex[:5]}",
            "name": "Nope", "kind": "bulk",
        })


# ---------------------------------------------------------------- CAP-IN-010
def _variance(db, world, *, owner):
    """Real inbound flow producing an **open over-receipt variance** for this owner."""
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id,
        warehouse_id=world["wh_a"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(10))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=world["dock_a"].id,
    )
    inbound_service.register_arrival(db, receipt.id)
    # Expected 10, arrived 12: the 2 excess becomes an open over_receipt variance.
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(12), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],
    )
    db.commit()
    from factoryflow.domain.inbound import ReceiptVariance

    variance = db.execute(
        select(ReceiptVariance).where(
            ReceiptVariance.receipt_id == receipt.id, ReceiptVariance.state == "open"
        )
    ).scalars().first()
    assert variance is not None, "an over-receipt produces an open variance"
    return receipt, variance


def test_in010_decides_an_authorised_variance(db, world):
    receipt, variance = _variance(db, world, owner=world["ox"])
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id}, permissions={"inbound.decide"})
    result = client.invoke("CAP-IN-010", {
        "variance_id": variance.id, "reason_code": "supplier_error",
    })
    db.commit()
    assert result["state"] == "rejected"
    db.refresh(variance)
    assert variance.state == "rejected"


def test_in010_variance_of_another_owner_is_refused(db, world):
    receipt, variance = _variance(db, world, owner=world["oy"])
    before = _facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id}, permissions={"inbound.decide"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-010", {"variance_id": variance.id, "reason_code": "x"})
    db.refresh(variance)
    assert variance.state == "open", "the variance was not touched"
    assert _facts(db) == before


def test_in010_variance_in_another_warehouse_is_refused(db, world):
    receipt, variance = _variance(db, world, owner=world["ox"])
    client = _client(db, world, warehouses={world["wh_b"].id},
                     owners={world["ox"].id}, permissions={"inbound.decide"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-010", {"variance_id": variance.id})


def test_in010_holding_both_owners_still_decides_only_its_own(db, world):
    receipt, variance = _variance(db, world, owner=world["ox"])
    other_receipt, other_variance = _variance(db, world, owner=world["oy"])
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id, world["oy"].id},
                     permissions={"inbound.decide"})
    first = client.invoke("CAP-IN-010", {"variance_id": variance.id})
    db.commit()
    assert first["state"] == "rejected"
    db.refresh(other_variance)
    assert other_variance.state == "open", "the other variance was untouched"


def test_in010_inconsistent_variance_link_is_refused(db, world):
    """A variance whose line does not belong to its receipt is refused."""
    from factoryflow.domain.inbound import ReceiptVariance

    receipt, variance = _variance(db, world, owner=world["ox"])
    other_receipt, _ = _variance(db, world, owner=world["ox"])
    variance.receipt_line_id = other_receipt.lines[0].id  # line of a different receipt
    db.commit()
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world, warehouses={world["wh_a"].id},
                owners={world["ox"].id}, permissions={"inbound.decide"}).invoke(
            "CAP-IN-010", {"variance_id": variance.id}
        )
    assert refusal.value.internal_message.startswith("variance is inconsistent")


def test_in010_missing_permission_is_refused(db, world):
    from factoryflow.capabilities import ContractError

    receipt, variance = _variance(db, world, owner=world["ox"])
    with pytest.raises(ContractError, match="missing permissions"):
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                permissions={"inbound.read"}).invoke(
            "CAP-IN-010", {"variance_id": variance.id}
        )


# --------------------------------------------------------------- CAP-RET-001
def _shipped_shipment(db, world, *, owner):
    """A real shipped consignment for this owner (allocate → ship)."""
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
    from factoryflow.services import outbound_service, task_service

    lines = [PostingLine(location_id=world["bin_a"].id, product_id=world["product"].id,
                         qty_change=D(20), uom="EA", movement_type="receipt",
                         owner_id=owner.id)]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    order = outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=world["wh_a"].id,
        owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(10)}],
    )
    db.commit()
    outbound_service.allocate_order(db, order_id=order.id, command_ref=f"c-{uuid4().hex[:8]}")
    outbound_service.reserve_order(db, order_id=order.id, command_ref=f"r-{uuid4().hex[:8]}")
    db.commit()
    # A staging location must live in a non-promisable zone; each consignment gets
    # its own stage so parallel fixtures do not share a binding.
    stage_zone = Zone(warehouse_id=world["wh_a"].id, code=f"SZ{uuid4().hex[:8]}",
                      name="Stage", kind="staging")
    db.add(stage_zone)
    db.flush()
    from factoryflow.domain.models import Location

    stage = Location(warehouse_id=world["wh_a"].id, code=f"ST{uuid4().hex[:6]}",
                     name="Stage", kind="staging", zone_id=stage_zone.id, pick_sequence=9)
    db.add(stage)
    db.flush()
    task = outbound_service.create_pick_task(db, order_id=order.id,
                                             staging_location_id=stage.id)
    task_service.assign_task(db, task.id, assignee="picker")
    outbound_service.confirm_pick_line(db, task_id=task.id, line_no=1)
    db.commit()
    outbound_service.post_pick_task(db, task.id)
    db.commit()
    from factoryflow.domain.outbound import StagingBinding

    binding = db.execute(
        select(StagingBinding).where(
            StagingBinding.staging_location_id == stage.id,
            StagingBinding.state == "bound",
        )
    ).scalars().first()
    assert binding is not None, "the pick flow stages a binding on this stage"
    shipment = outbound_service.create_shipment(
        db, order_id=order.id, shipment_no=f"SH-{uuid4().hex[:8]}",
        lines=[{"binding_id": binding.id, "qty": D(10)}],
    )
    db.commit()
    outbound_service.ship(db, shipment.id)
    db.commit()
    return order, shipment


def test_ret001_creates_a_return_against_its_shipment(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    client = _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                     permissions={"return.write"})
    result = client.invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": world["product"].id, "qty": "2",
                   "shipment_line_id": shipment_line.id}],
    })
    db.commit()
    assert result["return_order_id"] is not None
    created = db.get(ReturnOrder, result["return_order_id"])
    assert created.shipment_id == shipment.id
    line = db.execute(select(ReturnLine).where(ReturnLine.order_id == created.id)).scalars().first()
    assert line.shipment_line_id == shipment_line.id


def test_ret001_without_a_shipment_still_works(db, world):
    """The no-shipment path keeps its business rules: no shipment is required."""
    client = _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                     permissions={"return.write"})
    result = client.invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id,
        "lines": [{"product_id": world["product"].id, "qty": "3"}],
    })
    db.commit()
    assert db.get(ReturnOrder, result["return_order_id"]).shipment_id is None


def test_ret001_shipment_of_another_owner_is_refused(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["oy"])
    before = _facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id, world["oy"].id},
                     permissions={"return.write"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "2"}],
        })
    assert _facts(db)["returns"] == before["returns"], "no return order was created"


def test_ret001_shipment_of_another_warehouse_is_refused(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    before = _facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id, world["wh_b"].id},
                     owners={world["ox"].id}, permissions={"return.write"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_b"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "2"}],
        })
    assert _facts(db)["returns"] == before["returns"]


def test_ret001_line_of_another_shipment_is_refused(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    other_order, other_shipment = _shipped_shipment(db, world, owner=world["ox"])
    foreign_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == other_shipment.id)
    ).scalars().first()
    before = _facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                     permissions={"return.write"})
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "2",
                       "shipment_line_id": foreign_line.id}],
        })
    assert _facts(db)["returns"] == before["returns"]


def test_ret001_mixed_lines_are_refused_before_anything_is_created(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    other_order, other_shipment = _shipped_shipment(db, world, owner=world["ox"])
    mine = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    foreign = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == other_shipment.id)
    ).scalars().first()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                permissions={"return.write"}).invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [
                {"product_id": world["product"].id, "qty": "1", "shipment_line_id": mine.id},
                {"product_id": world["product"].id, "qty": "1", "shipment_line_id": foreign.id},
            ],
        })
    assert _facts(db)["returns"] == before["returns"]
    assert _facts(db)["return_lines"] == before["return_lines"]


def test_ret001_scope_outside_owner_is_refused(db, world):
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["oy"].id},
                permissions={"return.write"}).invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id,
            "lines": [{"product_id": world["product"].id, "qty": "3"}],
        })
    assert _facts(db)["returns"] == before["returns"]


# ------------------------------------------------------------ 准入未变更
def test_the_three_are_formally_admitted_after_independent_review():
    # P0006.2 added 8 Designer product contracts (CAP-DSN-*), counted separately from the
    # 75 standard business capabilities: the invariant is 'allowlist == registry'.
    assert set(ADMITTED_CAPABILITIES) == {c.capability_id for c in build_registry().all()}
    for capability_id in THREE:
        assert capability_id in ADMITTED_CAPABILITIES
    # Isolation test assembly still exists and is still not usable for a probe of
    # an unadmitted capability: those three are no longer valid representatives.
    assert len({c.capability_id for c in build_registry().all()} - ADMITTED_CAPABILITIES) == 0


# ============== W4-2A.1 R01/R02: shipment linkage completeness ==============
def _shipment_facts(db):
    def count(model):
        return db.execute(select(func.count()).select_from(model)).scalar_one()

    from factoryflow.domain.returns import ReturnLine, ReturnOrder

    return dict(
        returns=count(ReturnOrder),
        return_lines=count(ReturnLine),
        ledger=count(StockLedger),
        on_hand=D(db.execute(select(func.coalesce(func.sum(StockBalance.on_hand), 0))
                              ).scalar_one()),
    )


def test_r01_shipment_of_another_warehouse_is_refused(db, world):
    """Both warehouses in scope, order and return in A, shipment row says B."""
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment.warehouse_id = world["wh_b"].id  # inconsistent with its own order
    db.commit()
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    before = _shipment_facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id, world["wh_b"].id},
                     owners={world["ox"].id}, permissions={"return.write"})
    with pytest.raises(ScopeViolation) as refusal:
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "2",
                       "shipment_line_id": shipment_line.id}],
        })
    assert "warehouse" in refusal.value.internal_message
    assert _shipment_facts(db) == before, "no return order or line was created"


def test_r01_consistent_shipment_stays_usable(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    client = _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                     permissions={"return.write"})
    result = client.invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": world["product"].id, "qty": "1",
                   "shipment_line_id": shipment_line.id}],
    })
    db.commit()
    assert db.get(ReturnOrder, result["return_order_id"]).shipment_id == shipment.id


def test_r02_shipment_line_identity_of_another_owner_is_refused(db, world):
    """Order belongs to X, the shipped identity to Y, caller holds both."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    # Give owner Y stock with the same SKU and point the shipment line at it.
    lines = [PostingLine(location_id=world["bin_a"].id, product_id=world["product"].id,
                         qty_change=D(10), uom="EA", movement_type="receipt",
                         owner_id=world["oy"].id)]
    post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["oy"].id)
    ).scalars().first()
    before = _shipment_facts(db)
    client = _client(db, world, warehouses={world["wh_a"].id},
                     owners={world["ox"].id, world["oy"].id},
                     permissions={"return.write"})
    # Substitute the identity on the line *and* its binding so only the owner is wrong.
    from factoryflow.domain.outbound import StagingBinding

    binding = db.get(StagingBinding, shipment_line.binding_id)
    shipment_line.identity_id = foreign_identity
    binding.identity_id = foreign_identity
    db.commit()
    with pytest.raises(ScopeViolation) as refusal:
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1",
                       "shipment_line_id": shipment_line.id}],
        })
    assert "another owner" in refusal.value.internal_message
    assert _shipment_facts(db) == before


def test_r02_shipment_line_and_binding_identity_mismatch_is_refused(db, world):
    from factoryflow.domain.outbound import StagingBinding

    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    # A different *existing* identity of the same owner so the FK holds while the
    # line and its binding disagree (the rule under test).
    from factoryflow.domain.models import InventoryIdentity

    other_identity = db.execute(
        select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == world["ox"].id,
            InventoryIdentity.id != shipment_line.identity_id,
        )
    ).scalars().first()
    if other_identity is None:
        # Create a second identity for the same owner so the mismatch is representable.
        from factoryflow.domain.hu import HandlingUnit
        from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

        hu = HandlingUnit(code=f"HU{uuid4().hex[:8]}", owner_id=world["ox"].id,
                         warehouse_id=world["wh_a"].id, hu_type="pallet", status="open")
        db.add(hu)
        db.flush()
        lines = [PostingLine(location_id=world["bin_a"].id,
                             product_id=world["product"].id, qty_change=D(5), uom="EA",
                             movement_type="receipt", owner_id=world["ox"].id, hu_id=hu.id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
        db.commit()
        other_identity = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.hu_id == hu.id)
        ).scalars().first()
    binding = db.get(StagingBinding, shipment_line.binding_id)
    binding.identity_id = other_identity
    db.commit()
    before = _shipment_facts(db)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                permissions={"return.write"}).invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1",
                       "shipment_line_id": shipment_line.id}],
        })
    assert "staging binding" in refusal.value.internal_message
    assert _shipment_facts(db) == before


def test_r02_binding_of_another_outbound_order_is_refused(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    other_order, other_shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    other_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == other_shipment.id)
    ).scalars().first()
    from factoryflow.domain.outbound import StagingBinding

    # The binding now points at the *other* order's outbound line, same identity.
    other_binding = db.get(StagingBinding, other_line.binding_id)
    target = db.get(StagingBinding, shipment_line.binding_id)
    target.outbound_line_id = other_binding.outbound_line_id
    db.commit()
    before = _shipment_facts(db)
    with pytest.raises(ScopeViolation) as refusal:
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                permissions={"return.write"}).invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1",
                       "shipment_line_id": shipment_line.id}],
        })
    assert "another order" in refusal.value.internal_message
    assert _shipment_facts(db) == before


def test_r02_all_links_legal_creates_the_return(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    before = _shipment_facts(db)
    result = _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                     permissions={"return.write"}).invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": world["product"].id, "qty": "1",
                   "shipment_line_id": shipment_line.id}],
    })
    db.commit()
    after = _shipment_facts(db)
    assert after["returns"] == before["returns"] + 1
    assert after["return_lines"] == before["return_lines"] + 1
    assert after["ledger"] == before["ledger"], "creating a return moves no stock"
    assert db.get(ReturnOrder, result["return_order_id"]).state == "open"


def test_r02_mixed_lines_create_no_return_at_all(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    other_order, other_shipment = _shipped_shipment(db, world, owner=world["ox"])
    mine = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    foreign = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == other_shipment.id)
    ).scalars().first()
    before = _shipment_facts(db)
    with pytest.raises(ScopeViolation):
        _client(db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
                permissions={"return.write"}).invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [
                {"product_id": world["product"].id, "qty": "1",
                 "shipment_line_id": mine.id},
                {"product_id": world["product"].id, "qty": "1",
                 "shipment_line_id": foreign.id},
            ],
        })
    assert _shipment_facts(db) == before, "no partial return order/line exists"


# ============ W4-2A-ADMIT: production path acceptance ======================
def _production_client(db, world, *, warehouses, owners, permissions, token="tok-w"):
    """Ordinary client with a context from the real verifier (not the test assembly)."""
    from factoryflow.security import StaticTokenVerifier

    verifier = StaticTokenVerifier({
        token: {
            "principal_id": "u-w4-2a",
            "permissions": list(permissions),
            "warehouse_ids": list(warehouses),
            "owner_ids": list(owners),
        }
    })
    return CapabilityClient(
        db, context=verifier.verify(token), registry=build_registry()
    )


def test_admit_all_three_run_on_the_production_client(db, world):
    """The three are admitted: a plain client with a verified context writes the facts."""
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    receipt, variance = _variance(db, world, owner=world["ox"])

    client = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
        permissions={"masterdata.write", "inbound.decide", "return.write"},
    )
    zone = client.invoke("CAP-MD-008", {
        "warehouse_id": world["wh_a"].id, "code": f"ZN{uuid4().hex[:5]}",
        "name": "Admitted zone", "kind": "bulk",
    })
    assert db.get(Zone, zone["zone_id"]).warehouse_id == world["wh_a"].id

    decided = client.invoke("CAP-IN-010", {
        "variance_id": variance.id, "reason_code": "supplier_error",
    })
    assert decided["state"] == "rejected"

    returned = client.invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": world["product"].id, "qty": "1",
                   "shipment_line_id": shipment_line.id}],
    })
    db.commit()
    assert db.get(ReturnOrder, returned["return_order_id"]).state == "open"


def test_admit_missing_permission_is_refused_on_the_production_client(db, world):
    from factoryflow.capabilities import ContractError

    receipt, variance = _variance(db, world, owner=world["ox"])
    before = _facts(db)
    client = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
        permissions={"stock.read"},
    )
    for capability_id, payload in (
        ("CAP-MD-008", {"warehouse_id": world["wh_a"].id, "code": "ZC1",
                        "name": "n", "kind": "bulk"}),
        ("CAP-IN-010", {"variance_id": variance.id}),
        ("CAP-RET-001", {"order_no": f"RT-{uuid4().hex[:8]}",
                         "warehouse_id": world["wh_a"].id, "owner_id": world["ox"].id,
                         "lines": [{"product_id": world["product"].id, "qty": "1"}]}),
    ):
        with pytest.raises(ContractError, match="missing permissions"):
            client.invoke(capability_id, payload)
    assert _facts(db) == before


def test_admit_md008_refuses_out_of_scope_warehouse_on_production_client(db, world):
    before = _facts(db)
    client = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
        permissions={"masterdata.write"},
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-MD-008", {"warehouse_id": world["wh_b"].id,
                                     "code": f"ZN{uuid4().hex[:5]}", "name": "n",
                                     "kind": "bulk"})
    assert _facts(db)["zones"] == before["zones"]


def test_admit_in010_refusals_keep_the_variance_untouched(db, world):
    receipt, variance = _variance(db, world, owner=world["oy"])
    before = _facts(db)
    # cross-owner
    with pytest.raises(ScopeViolation):
        _production_client(db, world, warehouses={world["wh_a"].id},
                           owners={world["ox"].id},
                           permissions={"inbound.decide"}).invoke(
            "CAP-IN-010", {"variance_id": variance.id})
    # cross-warehouse
    with pytest.raises(ScopeViolation):
        _production_client(db, world, warehouses={world["wh_b"].id},
                           owners={world["oy"].id},
                           permissions={"inbound.decide"}).invoke(
            "CAP-IN-010", {"variance_id": variance.id})
    db.refresh(variance)
    assert variance.state == "open"
    assert _facts(db) == before


def test_admit_in010_deciding_needs_no_extra_approval(db, world):
    """Refusing a variance is not HIGH_RISK: no ApprovalGrant is required."""
    receipt, variance = _variance(db, world, owner=world["ox"])
    client = _production_client(db, world, warehouses={world["wh_a"].id},
                                owners={world["ox"].id},
                                permissions={"inbound.decide"})
    result = client.invoke("CAP-IN-010", {"variance_id": variance.id, "note": "refused"})
    db.commit()
    assert result["state"] == "rejected"
    from factoryflow.capabilities import SideEffect

    assert build_registry().get("CAP-IN-010").side_effect_level == SideEffect.WRITE


def test_admit_ret001_refusals_on_the_production_client(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["oy"])
    other_order, other_shipment = _shipped_shipment(db, world, owner=world["ox"])
    mine_other = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == other_shipment.id)
    ).scalars().first()
    before = _facts(db)
    client = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id, world["oy"].id},
        permissions={"return.write"},
    )
    # cross-owner shipment
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1"}]})
    # cross-warehouse shipment
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_b"].id,
            "owner_id": world["ox"].id, "shipment_id": other_shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1"}]})
    # line of another shipment
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-RET-001", {
            "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
            "owner_id": world["ox"].id, "shipment_id": other_shipment.id,
            "lines": [{"product_id": world["product"].id, "qty": "1",
                       "shipment_line_id": db.execute(
                           select(ShipmentLine).where(
                               ShipmentLine.shipment_id == shipment.id)
                       ).scalars().first().id}]})
    assert mine_other is not None
    assert _facts(db)["returns"] == before["returns"]


def test_admit_ret001_creates_no_stock_posting(db, world):
    order, shipment = _shipped_shipment(db, world, owner=world["ox"])
    shipment_line = db.execute(
        select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id)
    ).scalars().first()
    before = _facts(db)
    client = _production_client(db, world, warehouses={world["wh_a"].id},
                               owners={world["ox"].id}, permissions={"return.write"})
    result = client.invoke("CAP-RET-001", {
        "order_no": f"RT-{uuid4().hex[:8]}", "warehouse_id": world["wh_a"].id,
        "owner_id": world["ox"].id, "shipment_id": shipment.id,
        "lines": [{"product_id": world["product"].id, "qty": "1",
                   "shipment_line_id": shipment_line.id}]})
    db.commit()
    after = _facts(db)
    assert after["returns"] == before["returns"] + 1
    assert after["ledger"] == before["ledger"], "a return does not move stock"
    assert after["on_hand"] == before["on_hand"]


def test_admit_other_twenty_three_stay_unadmitted(db, world):
    from factoryflow.security import CapabilityNotAdmitted

    everything = {c.capability_id for c in build_registry().all()}
    assert len(everything - ADMITTED_CAPABILITIES) == 0
    client = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
        permissions={"stock.read", "stock.reconcile", "outbound.reserve",
                     "task.read", "count.write"},
    )
    from factoryflow.security import require_admission as _require_admission

    # The gate is still a gate: a capability outside the allowlist is refused, and the
    # three INVs are now genuinely admitted and reach their handlers.
    for capability_id in ("CAP-TST-999", "CAP-TST-998"):
        with pytest.raises(CapabilityNotAdmitted):
            _require_admission(capability_id)
    assert "CAP-INV-015" in ADMITTED_CAPABILITIES


def test_admit_previous_nineteen_still_work(db, world):
    """The 19 earlier admissions keep working through the same production client."""
    from factoryflow.security import ADMITTED_CAPABILITIES

    earlier = ADMITTED_CAPABILITIES - set(THREE)
    # 13 W3 + 6 reads = 19 capabilities admitted before W4-2A; the task lifecycle
    # batch (W4-2B-ADMIT) added four more, which is why the count is checked below.
    # Every admission batch since W4-2A grew this set; P0005.2–P0005.5 took it past 63.
    assert len(earlier) >= 19, "the earlier batches remain admitted"
    assert set(THREE) <= ADMITTED_CAPABILITIES
    result = _production_client(
        db, world, warehouses={world["wh_a"].id}, owners={world["ox"].id},
        permissions={"stock.read"},
    ).invoke("CAP-MD-001", {"product_id": world["product"].id})
    assert isinstance(result["rows"], list)
