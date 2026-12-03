"""RP-01 W4-5 — CAP-IN-011 (over-receipt accept) and CAP-MV-002 (movement compensation).

Both stay unadmitted, so the isolated test admission assembly drives them; the real
authorisation path still runs. Facts are compared field by field.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from factoryflow.capabilities.approval import InMemoryApprovalRegistry
from factoryflow.capabilities.contracts import build_registry
from factoryflow.config import settings
from factoryflow.domain.inbound import InboundOrder, Receipt, ReceiptVariance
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
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.security import ADMITTED_CAPABILITIES, ScopeViolation
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
PAIR = ("CAP-IN-011", "CAP-MV-002")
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
    wh2 = Warehouse(code=f"X{u}", name="Other")
    db.add_all([site, wh, wh2])
    db.flush()
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                    zone_id=zone.id, pick_sequence=2)
    bin_ = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                    zone_id=zone.id, pick_sequence=1)
    bin2 = Location(warehouse_id=wh.id, code=f"B2{u}", name="Bin2", kind="bulk",
                    zone_id=zone.id, pick_sequence=3)
    db.add_all([dock, bin_, bin2])
    db.flush()
    product = Product(sku=f"SKU{u}", name="P", uom="EA")
    db.add(product)
    db.commit()
    return dict(wh=wh, wh2=wh2, ox=ox, oy=oy, product=product, dock=dock, bin=bin_,
                bin2=bin2)


def _client(db, world, *, owners=None, permissions=("inbound.decide.over_receipt",
                                                   "task.compensate", "task.post",
                                                   "task.read", "inbound.read")):
    return TestAdmissionClient(
        db, admitted=set(PAIR),
        context=verified_test_context(
            permissions=set(permissions), warehouse_ids={world["wh"].id},
            owner_ids=set(owners or {world["ox"].id}),
        ),
        registry=build_registry(),
    )


def _facts(db):
    def rows(model, *cols):
        return [tuple(getattr(r, c) if not c.startswith("_str:") else str(getattr(r, c[5:]))
                      for c in cols)
                for r in db.execute(select(model).order_by(model.id)).scalars()]

    return dict(
        variances=[(v.id, v.state, str(v.qty)) for v in db.execute(
            select(ReceiptVariance).order_by(ReceiptVariance.id)).scalars()],
        ledger=[(row.id, row.identity_id, row.location_id, str(row.qty_change),
                 row.movement_type)
                for row in db.execute(select(StockLedger).order_by(StockLedger.id)).scalars()],
        ledger_count=db.execute(select(func.count()).select_from(StockLedger)).scalar_one(),
        balances=[(r.location_id, r.identity_id, str(r.on_hand), str(r.reserved),
                   str(r.held))
                  for r in db.execute(
                      select(StockBalance).order_by(StockBalance.location_id,
                                                    StockBalance.identity_id)).scalars()],
        tasks=[(t.id, t.state) for t in db.execute(
            select(WarehouseTask).order_by(WarehouseTask.id)).scalars()],
    )


# --------------------------------------------------------------- CAP-IN-011
def _variance(db, world, *, owner=None):
    from factoryflow.services import inbound_service
    from factoryflow.services.inbound_service import InboundLineInput

    owner = owner or world["ox"]
    order = inbound_service.create_inbound_order(
        db, order_no=f"IN-{uuid4().hex[:6]}", owner_id=owner.id,
        warehouse_id=world["wh"].id,
        lines=[InboundLineInput(product_id=world["product"].id, expected_qty=D(5))],
    )
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=f"RC-{uuid4().hex[:6]}", inbound_order_id=order.id,
        dock_location_id=world["dock"].id,
    )
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(8), command_ref=f"c-{uuid4().hex[:8]}",
        hu_allocations=[],
    )
    db.commit()
    variance = db.execute(
        select(ReceiptVariance).where(ReceiptVariance.receipt_id == receipt.id,
                                      ReceiptVariance.state == "open")
    ).scalars().first()
    assert variance is not None, "an over-receipt produces an open variance"
    return receipt, variance


def _mv_grant(db, task):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(capability_id="CAP-MV-002", approver="supervisor",
                           scope={"task_id": task.id})
    return token, registry


def _grant(db, variance):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(
        capability_id="CAP-IN-011", approver="duty-manager",
        scope={"variance_id": variance.id},
    )
    return token, registry


def test_in011_accepts_an_authorised_over_receipt(db, world):
    receipt, variance = _variance(db, world)
    token, registry = _grant(db, variance)
    client = TestAdmissionClient(
        db, admitted={"CAP-IN-011"},
        context=verified_test_context(
            permissions={"inbound.decide.over_receipt"}, warehouse_ids={world["wh"].id},
            owner_ids={world["ox"].id},
        ),
        registry=build_registry(), approval_verifier=registry,
    )
    before_ledger = _facts(db)["ledger_count"]
    result = client.invoke("CAP-IN-011", {"variance_id": variance.id,
                                          "reason": "supplier over-shipped"},
                           approval=token)
    db.commit()
    assert result["state"] == "accepted"
    row = db.get(ReceiptVariance, variance.id)
    assert row.state == "accepted"
    after = _facts(db)
    assert after["ledger_count"] == before_ledger + 1, "one acceptance movement"
    movement = [m for m in after["ledger"] if m[4] == "receipt_over_accepted"]
    assert movement and D(movement[-1][3]) == D(3), "the 3 excess units were stocked"


def test_in011_refuses_an_outside_owner(db, world):
    receipt, variance = _variance(db, world)
    token, registry = _grant(db, variance)
    client = TestAdmissionClient(
        db, admitted={"CAP-IN-011"},
        context=verified_test_context(
            permissions={"inbound.decide.over_receipt"}, warehouse_ids={world["wh"].id},
            owner_ids={world["oy"].id},
        ),
        registry=build_registry(), approval_verifier=registry,
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation) as refusal:
        client.invoke("CAP-IN-011", {"variance_id": variance.id, "reason": "reason for probe"},
                      approval=token)
    assert "owner" in refusal.value.internal_message
    assert _facts(db) == before
    assert db.get(ReceiptVariance, variance.id).state == "open"


def test_in011_refuses_a_variance_linked_to_another_receipt_line(db, world):
    receipt, variance = _variance(db, world)
    other_receipt, other_variance = _variance(db, world)
    variance.receipt_line_id = other_variance.receipt_line_id
    db.commit()
    token, registry = _grant(db, variance)
    client = TestAdmissionClient(
        db, admitted={"CAP-IN-011"},
        context=verified_test_context(
            permissions={"inbound.decide.over_receipt"}, warehouse_ids={world["wh"].id},
            owner_ids={world["ox"].id},
        ),
        registry=build_registry(), approval_verifier=registry,
    )
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        client.invoke("CAP-IN-011", {"variance_id": variance.id, "reason": "reason for probe"},
                      approval=token)
    assert _facts(db) == before


def test_in011_variance_changing_while_waiting_is_refused(db, world, monkeypatch):
    import factoryflow.services.inbound_service as svc

    receipt, variance = _variance(db, world)
    token, registry = _grant(db, variance)
    client = TestAdmissionClient(
        db, admitted={"CAP-IN-011"},
        context=verified_test_context(
            permissions={"inbound.decide.over_receipt"}, warehouse_ids={world["wh"].id},
            owner_ids={world["ox"].id},
        ),
        registry=build_registry(), approval_verifier=registry,
    )
    real = svc.acquire_write_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                other.get(ReceiptVariance, variance.id).state = "rejected"
                other.commit()
            finally:
                other.close()
            snap = other_session()
            try:
                state["snapshot"] = _facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(svc, "acquire_write_lock", hook)
    with pytest.raises(Exception):
        client.invoke("CAP-IN-011", {"variance_id": variance.id, "reason": "reason for probe"},
                      approval=token)
    db.rollback()
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert _facts(db) == state["snapshot"], "the refused call wrote nothing"


# --------------------------------------------------------------- CAP-MV-002
def _posted_transfer_task(db, world):
    """A task with one posted line and a confirmed arrival transit row."""
    identity_id = db.execute(
        select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["ox"].id)
    ).scalars().first()
    if identity_id is None:
        lines = [PostingLine(location_id=world["bin"].id, product_id=world["product"].id,
                             qty_change=D(10), uom="EA", movement_type="receipt",
                             owner_id=world["ox"].id)]
        post(db, command_ref=f"rcv-{uuid4().hex[:10]}",
             payload_hash=compute_payload_hash(lines), lines=lines)
        db.commit()
        identity_id = db.execute(
            select(InventoryIdentity.id).where(InventoryIdentity.owner_id == world["ox"].id)
        ).scalars().first()
    # The movement already happened: bin -2 and bin2 +2.
    moved = [
        PostingLine(location_id=world["bin"].id, product_id=world["product"].id,
                    qty_change=D(-2), uom="EA", movement_type="transfer",
                    identity_id=identity_id),
        PostingLine(location_id=world["bin2"].id, product_id=world["product"].id,
                    qty_change=D(2), uom="EA", movement_type="transfer",
                    identity_id=identity_id),
    ]
    post(db, command_ref=f"mv-{uuid4().hex[:10]}",
         payload_hash=compute_payload_hash(moved), lines=moved, conserving=True)
    db.commit()
    task = WarehouseTask(task_no=f"T{uuid4().hex[:8]}", kind="transfer",
                         warehouse_id=world["wh"].id, state="posted")
    db.add(task)
    db.flush()
    line = TaskLine(task_id=task.id, line_no=1, product_id=world["product"].id,
                    identity_id=identity_id, qty=D(2), uom="EA",
                    from_location_id=world["bin"].id,
                    actual_to_location_id=world["bin2"].id, state="posted",
                    confirmed_qty=D(2), posted_qty=D(2))
    db.add(line)
    db.flush()
    # The compensation reverses a confirmed arrival, so the transit row is part of the
    # business fact it targets.
    from factoryflow.domain.transfer import TaskTransit

    db.add(TaskTransit(task_line_id=line.id, identity_id=identity_id, qty=D(2),
                       quantity_source="FREE", from_location_id=world["bin"].id,
                       to_location_id=world["bin2"].id, state="CONFIRMED_ARRIVAL"))
    db.commit()
    return task


def _mv_client(db, world, *, owners=None, verifier=None):
    return TestAdmissionClient(
        db, admitted={"CAP-MV-002"},
        context=verified_test_context(
            permissions={"task.compensate"}, warehouse_ids={world["wh"].id},
            owner_ids=set(owners or {world["ox"].id}),
        ),
        registry=build_registry(),
        approval_verifier=verifier,
    )


def test_mv002_compensates_an_authorised_posted_task(db, world):
    task = _posted_transfer_task(db, world)
    before = _facts(db)
    token, registry = _mv_grant(db, task)
    client = _mv_client(db, world, verifier=registry)
    result = client.invoke("CAP-MV-002",
                           {"task_id": task.id, "reason": "wrong bin"},
                           approval=token)
    db.commit()
    assert result is not None
    db.refresh(task)
    assert task.state == "abandoned"
    after = _facts(db)
    assert after["ledger_count"] >= before["ledger_count"]


def test_mv002_refuses_another_owners_task(db, world):
    task = _posted_transfer_task(db, world)
    before = _facts(db)
    token, registry = _mv_grant(db, task)
    outsider = _mv_client(db, world, owners={world["oy"].id}, verifier=registry)
    with pytest.raises(ScopeViolation):
        outsider.invoke("CAP-MV-002", {"task_id": task.id, "reason": "wrong bin"},
                        approval=token)
    db.refresh(task)
    assert task.state == "posted"
    assert _facts(db) == before


def test_mv002_refuses_a_task_with_a_foreign_posted_line(db, world):
    from factoryflow.domain.models import InventoryIdentity as Identity

    task = _posted_transfer_task(db, world)
    db.add(Identity(owner_id=world["oy"].id, product_id=world["product"].id,
                    uom="EA", quality_status="BLOCKED"))
    db.flush()
    foreign = db.execute(
        select(Identity.id).where(Identity.quality_status == "BLOCKED",
                                  Identity.owner_id == world["oy"].id)
    ).scalars().first()
    db.add(TaskLine(task_id=task.id, line_no=2, product_id=world["product"].id,
                    identity_id=foreign, qty=D(1), uom="EA",
                    from_location_id=world["bin"].id, state="posted",
                    confirmed_qty=D(1), posted_qty=D(1)))
    db.commit()
    before = _facts(db)
    with pytest.raises(ScopeViolation):
        token, registry = _mv_grant(db, task)
        _mv_client(db, world, verifier=registry).invoke(
            "CAP-MV-002", {"task_id": task.id, "reason": "wrong bin"},
            approval=token,
        )
    assert _facts(db) == before


def test_mv002_task_state_changing_while_waiting_is_refused(db, world, monkeypatch):
    import factoryflow.services.transfer_service as svc

    task = _posted_transfer_task(db, world)
    real = svc.acquire_scope_lock
    state = {"reached": 0, "snapshot": None}

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            other = other_session()
            try:
                other.get(WarehouseTask, task.id).state = "in_progress"
                other.commit()
            finally:
                other.close()
            snap = other_session()
            try:
                state["snapshot"] = _facts(snap)
            finally:
                snap.close()
        return real(session, warehouse_id)

    monkeypatch.setattr(svc, "acquire_scope_lock", hook)
    with pytest.raises(Exception):
        token, registry = _mv_grant(db, task)
        _mv_client(db, world, verifier=registry).invoke(
            "CAP-MV-002", {"task_id": task.id, "reason": "wrong bin"},
            approval=token,
        )
    db.rollback()
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert _facts(db) == state["snapshot"]


def test_pair_stays_unadmitted(db, world):
    assert len(ADMITTED_CAPABILITIES) == 39
    for capability_id in PAIR:
        assert capability_id not in ADMITTED_CAPABILITIES
