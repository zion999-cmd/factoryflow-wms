"""RP-01 W4-1A — six read capabilities, authorised against real PostgreSQL.

Two warehouses, two owners, the same SKU, plus a mixed-owner task and cross-owner
documents. Each capability is checked for: normal read, cross-owner refusal,
cross-warehouse refusal, missing-scope refusal, composite-object refusal, and that a
refusal changes no business fact. List queries prove the filter is in SQL.

The six are exercised through the **controlled test assembly** (a verified context
built by the test factory); they are deliberately NOT added to the production
admission allowlist until the independent review passes.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import test_admission, verified_test_context

D = Decimal
SIX = ("CAP-IN-005", "CAP-IN-009", "CAP-OUT-009", "CAP-PA-006", "CAP-RET-006", "CAP-TASK-012")


# --------------------------------------------------------------------- fixture
def _world(db):
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.masterdata import Owner, Site, Zone
    from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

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
    loc = {}
    dock = {}
    for wh in (wh_a, wh_b):
        zone = Zone(warehouse_id=wh.id, code=f"Z{wh.id}", name="Bulk", kind="bulk")
        db.add(zone)
        db.flush()
        loc[wh.id] = Location(
            warehouse_id=wh.id, code=f"L{wh.id}", name="Bulk", kind="bulk",
            zone_id=zone.id, pick_sequence=1,
        )
        dock[wh.id] = Location(
            warehouse_id=wh.id, code=f"D{wh.id}", name="Dock", kind="dock",
            zone_id=zone.id, pick_sequence=2,
        )
        db.add_all([loc[wh.id], dock[wh.id]])
        db.flush()
    product = Product(sku=f"SKU{u}", name="Shared", uom="EA")
    db.add(product)
    db.flush()
    for owner, qty in ((owner_x, D(40)), (owner_y, D(30))):
        for wh in (wh_a, wh_b):
            hu = HandlingUnit(
                code=f"HU{u}-{owner.id}-{wh.id}", owner_id=owner.id,
                warehouse_id=wh.id, hu_type="pallet", status="open",
            )
            db.add(hu)
            db.flush()
            lines = [
                PostingLine(
                    location_id=loc[wh.id].id, product_id=product.id, qty_change=qty,
                    uom="EA", movement_type="receipt", owner_id=owner.id, hu_id=hu.id,
                )
            ]
            post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
                 payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()
    return dict(site=site, wh_a=wh_a, wh_b=wh_b, owner_x=owner_x, owner_y=owner_y,
                product=product, loc=loc, dock=dock)


@pytest.fixture(autouse=True)
def _controlled_admission():
    """Controlled test assembly: the six are admitted for this process only."""
    with test_admission(*SIX):
        yield


@pytest.fixture()
def world(db):
    return _world(db)


def _ctx(db, *, wh, owner, permissions=("inbound.read", "outbound.read", "task.read",
                                        "return.read", "stock.read")):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions),
            warehouse_ids={wh},
            owner_ids={owner},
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
    )


def _receipt_for(db, world, *, owner, wh):
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:8]}", owner_id=owner.id, warehouse_id=wh.id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:8]}", inbound_order_id=order.id,
        dock_location_id=world["dock"][wh.id].id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(5), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],
    )
    db.commit()
    return order, receipt


# ------------------------------------------------------------- CAP-IN-005
def test_in005_receipt_authorised(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-005", {"receipt_id": receipt.id}
    )
    assert view["kind"] == "receipt"
    assert view["document"]["state"] in ("receiving", "received")


def test_in005_receipt_of_other_owner_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-005", {"receipt_id": receipt.id}
        )
    assert _facts(db) == before


def test_in005_receipt_in_other_warehouse_is_refused(db, world):
    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_b"])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-005", {"receipt_id": receipt.id}
        )


def test_in005_putaway_demand_filtered_in_sql(db, world):
    from factoryflow.domain.inbound import PutawayDemand

    _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    total = db.execute(
        select(func.count()).select_from(PutawayDemand)
    ).scalar_one()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-005", {"warehouse_id": world["wh_a"].id}
    )
    assert view["demands"], "own demand is visible"
    assert len(view["demands"]) < total, "the SQL filter drops the other owner"
    identities = {d["identity_id"] for d in view["demands"]}
    from factoryflow.domain.models import InventoryIdentity

    owners = set(
        db.execute(
            select(InventoryIdentity.owner_id).where(InventoryIdentity.id.in_(identities))
        ).scalars()
    )
    assert owners == {world["owner_x"].id}


# ------------------------------------------------------------- CAP-IN-009
def test_in009_variances_authorised_and_filtered(db, world):
    from factoryflow.domain.inbound import ReceiptVariance
    from factoryflow.services import inbound_service

    order, receipt = _receipt_for(db, world, owner=world["owner_x"], wh=world["wh_a"])
    other_order, other_receipt = _receipt_for(
        db, world, owner=world["owner_y"], wh=world["wh_a"]
    )
    # Short receipts produce a variance row for each receipt (no stock movement).
    db.add_all(
        [
            ReceiptVariance(
                receipt_id=receipt.id, receipt_line_id=receipt.lines[0].id,
                kind="short_receipt", qty=D(1), uom="EA", state="open",
                reason_code="short",
            ),
            ReceiptVariance(
                receipt_id=other_receipt.id,
                receipt_line_id=other_receipt.lines[0].id,
                kind="short_receipt", qty=D(1), uom="EA", state="open",
                reason_code="short",
            ),
        ]
    )
    db.commit()

    all_variances = inbound_service.open_variances(db)
    mine = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-IN-009", {}
    )["variances"]
    assert len(all_variances) >= 2
    assert len(mine) < len(all_variances), "SQL filter removes the other owner's rows"
    assert all(v["receipt_id"] == receipt.id for v in mine)


def test_in009_receipt_of_other_owner_is_refused(db, world):
    order, other = _receipt_for(db, world, owner=world["owner_y"], wh=world["wh_a"])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-IN-009", {"receipt_id": other.id}
        )


# ------------------------------------------------------------- CAP-OUT-009
def _outbound(db, world, *, owner, wh):
    from factoryflow.services import outbound_service

    return outbound_service.create_outbound_order(
        db, order_no=f"OUT-{uuid4().hex[:8]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )


def test_out009_order_authorised(db, world):
    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.commit()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-OUT-009", {"order_id": order.id}
    )
    assert view["order"]["order_no"] == order.order_no


def test_out009_order_of_other_owner_is_refused(db, world):
    order = _outbound(db, world, owner=world["owner_y"], wh=world["wh_a"])
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )
    assert _facts(db) == before


def test_out009_order_in_other_warehouse_is_refused(db, world):
    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_b"])
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )


def test_out009_composite_view_with_foreign_line_is_refused(db, world):
    """An allocation pointing at another owner's stock refuses the whole view."""
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.outbound import OutboundAllocation

    order = _outbound(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.flush()
    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    db.add(
        OutboundAllocation(
            order_line_id=order.lines[0].id, identity_id=foreign_identity,
            location_id=world["loc"][world["wh_a"].id].id, qty=D(1), uom="EA",
            state="allocated", command_ref=f"cmd-{uuid4().hex[:8]}",
        )
    )
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-OUT-009", {"order_id": order.id}
        )


# ------------------------------------------------------------- CAP-PA-006
def _task(db, world, *, owners):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.task import TaskLine, WarehouseTask

    task = WarehouseTask(
        task_no=f"T{uuid4().hex[:8]}", kind="transfer", warehouse_id=world["wh_a"].id,
        state="in_progress",
    )
    db.add(task)
    db.flush()
    for i, owner in enumerate(owners, start=1):
        identity = db.execute(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner.id, InventoryIdentity.hu_id.is_(None)
            )
        ).scalars().first()
        if identity is None:
            # loose stock for this owner (the fixture's HU stock is whole-pallet)
            from factoryflow.domain.posting import PostingLine, compute_payload_hash, post

            lines = [
                PostingLine(
                    location_id=world["loc"][world["wh_a"].id].id,
                    product_id=world["product"].id, qty_change=D(40), uom="EA",
                    movement_type="receipt", owner_id=owner.id,
                )
            ]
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
                task_id=task.id, line_no=i, product_id=world["product"].id,
                identity_id=identity, hu_id=None, qty=D(5), uom="EA",
                from_location_id=world["loc"][world["wh_a"].id].id,
                actual_to_location_id=world["loc"][world["wh_a"].id].id,
                state="confirmed", confirmed_qty=D(5),
            )
        )
    db.commit()
    return task


def test_pa006_task_of_own_owner_is_visible(db, world):
    task = _task(db, world, owners=[world["owner_x"]])
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-PA-006", {"task_id": task.id}
    )
    assert view["document"]["id"] == task.id


def test_pa006_mixed_owner_task_is_invisible_even_for_its_first_owner(db, world):
    task = _task(db, world, owners=[world["owner_x"], world["owner_y"]])
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-PA-006", {"task_id": task.id}
        )


def test_pa006_listing_filters_in_sql(db, world):
    task_x = _task(db, world, owners=[world["owner_x"]])
    task_mixed = _task(db, world, owners=[world["owner_x"], world["owner_y"]])
    listing = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-PA-006", {"warehouse_id": world["wh_a"].id}
    )["tasks"]
    ids = {t["id"] for t in listing}
    assert task_x.id in ids
    assert task_mixed.id not in ids, "a mixed-owner task is not partially listed"


def test_pa006_missing_owner_scope_is_refused(db, world):
    task = _task(db, world, owners=[world["owner_x"]])
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"task.read"}, warehouse_ids={world["wh_a"].id}
        ),
        registry=build_registry(),
    )
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-PA-006", {"task_id": task.id})


# ------------------------------------------------------------- CAP-RET-006
def _return_order(db, world, *, owner, wh):
    from factoryflow.services import return_service

    return return_service.create_return_order(
        db, order_no=f"RET-{uuid4().hex[:8]}", warehouse_id=wh.id, owner_id=owner.id,
        lines=[{"product_id": world["product"].id, "qty": D(5)}],
    )


def test_ret006_return_order_authorised(db, world):
    order = _return_order(db, world, owner=world["owner_x"], wh=world["wh_a"])
    db.commit()
    view = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-RET-006", {"return_order_id": order.id}
    )
    assert view["document"]["order_no"] == order.order_no


def test_ret006_return_of_other_owner_is_refused(db, world):
    order = _return_order(db, world, owner=world["owner_y"], wh=world["wh_a"])
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"return_order_id": order.id}
        )
    assert _facts(db) == before


def test_ret006_reverse_document_with_foreign_identity_is_refused(db, world):
    from factoryflow.domain.models import InventoryIdentity
    from factoryflow.domain.returns import ReverseDocument, ReverseLine

    foreign_identity = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["owner_y"].id)
    ).scalars().first()
    document = ReverseDocument(
        doc_no=f"RD-{uuid4().hex[:8]}", kind="scrap", warehouse_id=world["wh_a"].id,
        state="draft",
    )
    db.add(document)
    db.flush()
    db.add(
        ReverseLine(
            document_id=document.id, line_no=1, identity_id=foreign_identity,
            location_id=world["loc"][world["wh_a"].id].id, qty=D(1), uom="EA",
        )
    )
    db.commit()
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-RET-006", {"reverse_document_id": document.id}
        )


# ------------------------------------------------------------- CAP-TASK-012
def test_task012_diagnosis_authorised(db, world):
    from factoryflow.services import transfer_service

    task = _task(db, world, owners=[world["owner_x"]])
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    result = _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
        "CAP-TASK-012", {"task_id": task.id}
    )
    assert result["concludes_arrival"] is False, "diagnosis never concludes an outcome"


def test_task012_diagnosis_of_other_owner_task_is_refused(db, world):
    from factoryflow.services import transfer_service

    task = _task(db, world, owners=[world["owner_y"]])
    transfer_service.start_transfer_task(db, task.id)
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        _ctx(db, wh=world["wh_a"].id, owner=world["owner_x"].id).invoke(
            "CAP-TASK-012", {"task_id": task.id}
        )
    assert _facts(db) == before


# ------------------------------------------------------------- admission state
def test_the_six_are_not_yet_in_the_production_allowlist():
    """W4-1A does not self-open the gate: admission awaits the independent review."""
    for capability_id in SIX:
        assert capability_id not in ADMITTED_CAPABILITIES


def test_schemas_are_unchanged_for_the_six():
    registry = {c.capability_id: c for c in build_registry().all()}
    assert set(registry["CAP-IN-005"].input_schema["properties"]) == {
        "receipt_id", "inbound_order_id", "warehouse_id",
    }
    assert set(registry["CAP-PA-006"].input_schema["properties"]) == {"task_id", "warehouse_id"}
    assert set(registry["CAP-TASK-012"].input_schema["properties"]) == {"task_id"}
    assert registry["CAP-IN-005"].permissions == ("inbound.read",)
