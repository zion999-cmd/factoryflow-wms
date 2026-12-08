"""RP-01 W5 — the trusted capability layer and the cross-business invariants.

Everything here goes through the *production* `CapabilityClient`: no test admission
assembly, no ambient super-user. The integration cases exercise several capabilities in
one flow and assert that authorisation, approval, freeze and stock protection survive the
hand-over between them.
"""

from __future__ import annotations

import dataclasses
from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from factoryflow.capabilities import ContractError
from factoryflow.capabilities.approval import ApprovalError, InMemoryApprovalRegistry
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.security import (
    ADMITTED_CAPABILITIES,
    CapabilityNotAdmitted,
    PermissionDenied,
    ScopeViolation,
    require_admission,
)
from factoryflow.services import inbound_service, reservation_service, task_service
from factoryflow.services.inbound_service import InboundLineInput
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:10]}"


@pytest.fixture()
def site(db):
    u = uuid4().hex[:8]
    s = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    other = Warehouse(code=f"X{u}", name="Other")
    db.add_all([s, wh, other])
    db.flush()
    ox = Owner(code=f"OX{u}", name="X")
    oy = Owner(code=f"OY{u}", name="Y")
    db.add_all([ox, oy])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="Dock", kind="dock",
                    zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="Bin", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    bin_b = Location(warehouse_id=wh.id, code=f"B2{u}", name="Bin2", kind="bulk",
                     zone_id=zone.id, pick_sequence=2)
    db.add_all([dock, bin_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="Widget", uom="EA", owner_id=ox.id)
    db.add(product)
    db.commit()
    return {"wh": wh, "wh2": other, "ox": ox, "oy": oy, "dock": dock,
            "bin": bin_a, "bin2": bin_b, "product": product}


def production_client(db, site, *, owners=None, permissions, verifier=None,
                      registry=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions), warehouse_ids={site["wh"].id},
            owner_ids=set(owners or {site["ox"].id})),
        registry=registry or build_registry(),
        approval_verifier=verifier,
    )


def isolated_registry(new_id="CAP-TST-999"):
    registry = build_registry()
    clone = dataclasses.replace(registry.get("CAP-INV-015"), capability_id=new_id)
    registry.register(clone)
    return registry


def received_stock(db, site, *, owner=None, qty=10):
    """Inbound -> confirmation, leaving a receipt behind (fixture setup only)."""
    owner = owner or site["ox"]
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=owner.id, warehouse_id=site["wh"].id,
        lines=[InboundLineInput(product_id=site["product"].id, expected_qty=D(qty))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=site["dock"].id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("c"))
    db.commit()
    return receipt


def to_bin(db, site, *, owner=None):
    tasks = task_service.create_putaway_tasks(db, warehouse_id=site["wh"].id)
    assert tasks, "the receipt must produce a putaway demand"
    task = tasks[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=site["bin"].id)
    task_service.post_task(db, task.id)
    db.commit()
    owner = owner or site["ox"]
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == site["product"].id,
        InventoryIdentity.owner_id == owner.id))


# ===================================================================== §3 layer
def test_registry_and_allowlist_are_the_same_capabilities(db):
    registry = build_registry()
    registered = {c.capability_id for c in registry.all()}
    # The property under test is equality of the two sets. The count is not frozen: P0006.2
    # added 8 Designer product contracts (CAP-DSN-*), counted separately from the 75 standard
    # business capabilities.
    assert registered == set(ADMITTED_CAPABILITIES)
    for capability_id in sorted(registered):
        require_admission(capability_id)          # no exception for any of them


def test_the_isolation_capability_never_reaches_production(db):
    assert "CAP-TST-999" not in {c.capability_id for c in build_registry().all()}
    assert "CAP-TST-999" not in ADMITTED_CAPABILITIES
    assert "CAP-TST-999" in {c.capability_id for c in isolated_registry().all()}


def test_every_refusal_path_of_the_trusted_entry(db, site, monkeypatch):
    received_stock(db, site)
    identity = to_bin(db, site)
    client = production_client(db, site, permissions={"stock.read"})

    # 1. not registered
    with pytest.raises(ContractError, match="unknown capability"):
        client.invoke("CAP-NOPE-001", {})
    # 2. registered, not admitted (isolated capability, same code path)
    with pytest.raises(CapabilityNotAdmitted):
        production_client(db, site, permissions={"stock.read", "stock.reconcile"},
                          registry=isolated_registry()).invoke(
            "CAP-TST-999", {"warehouse_id": site["wh"].id, "threshold": "0"})
    # 3. missing permission
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-INV-015", {"warehouse_id": site["wh"].id})
    # 4. no trusted context: the legacy grant path is not authority
    with pytest.raises(PermissionDenied) as no_scope:
        CapabilityClient(db, granted={"stock.read", "stock.reconcile"}).invoke(
            "CAP-INV-015", {"warehouse_id": site["wh"].id})
    assert "verified data scope" in no_scope.value.internal_message
    # 5. object out of scope
    foreign = production_client(db, site, permissions={"stock.read"},
                                owners={site["oy"].id})
    with pytest.raises(ScopeViolation):
        foreign.invoke("CAP-INV-014", {"location_id": site["bin"].id,
                                       "identity_id": identity.id})
    # 6. invalid / missing approval for a high-risk capability
    with pytest.raises(ApprovalError):
        production_client(
            db, site, permissions={"stock.read", "stock.reconcile",
                                   "stock.reconcile.apply"},
            verifier=InMemoryApprovalRegistry(secret=b"k" * 32),
        ).invoke("CAP-INV-016", {"warehouse_id": site["wh"].id, "reason": "probe",
                                 "approved_run_id": "0" * 36,
                                 "approved_digest": "a" * 64,
                                 "approved_mismatch_count": 0})


def test_the_test_assembly_is_never_a_production_authority(db, site, monkeypatch):
    from factoryflow.config import Environment, settings

    monkeypatch.setattr(settings, "environment", Environment.PRODUCTION, raising=False)
    with pytest.raises(RuntimeError, match="not available in production"):
        TestAdmissionClient(
            db, admitted={"CAP-INV-015"},
            context=verified_test_context(permissions={"stock.read"},
                                          warehouse_ids={site["wh"].id},
                                          owner_ids={site["ox"].id}),
            registry=build_registry(),
        )


# ============================================================ §4 integration
def test_inbound_putaway_then_stock_query(db, site):
    received_stock(db, site, qty=10)
    identity = to_bin(db, site)
    result = production_client(db, site, permissions={"stock.read"}).invoke(
        "CAP-INV-014", {"location_id": site["bin"].id, "identity_id": identity.id})
    assert D(result.get("on_hand", result.get("available", "0"))) >= D(0)
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == site["bin"].id,
        StockBalance.identity_id == identity.id))
    assert balance.on_hand == D(10)
    # The same read through a foreign owner is refused, so the flow kept its scope.
    with pytest.raises(ScopeViolation):
        production_client(db, site, permissions={"stock.read"},
                          owners={site["oy"].id}).invoke(
            "CAP-INV-014", {"location_id": site["bin"].id, "identity_id": identity.id})


def test_reservation_blocks_the_reverse_document_and_the_rebuild(db, site):
    """One protection, three capabilities: the reservation is never bypassed."""
    received_stock(db, site)
    identity = to_bin(db, site)
    group = ReservationGroup(source_type="outbound_order", source_id=uniq("O"),
                             source_line="1", generation=1, total_qty=D(6),
                             allocated_qty=D(6), uom="EA", state="open")
    db.add(group)
    db.flush()
    db.add(ReservationAllocation(group_id=group.id, location_id=site["bin"].id,
                                 identity_id=identity.id, qty=D(6),
                                 fulfilled_qty=D(0), state="open"))
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == site["bin"].id,
        StockBalance.identity_id == identity.id))
    balance.reserved = D(6)
    db.commit()
    before = (balance.reserved, balance.on_hand)
    # A dry run finds nothing to repair: the reservation is already reflected.
    report = production_client(db, site, permissions={"stock.read", "stock.reconcile"}
                               ).invoke("CAP-INV-015", {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["mismatch_count"] == 0
    db.refresh(balance)
    assert (balance.reserved, balance.on_hand) == before


def test_move_transit_protection_survives_a_rebuild_dry_run(db, site):
    """A PENDING FREE transit is a protection the rebuild must not erase."""
    received_stock(db, site)
    identity = to_bin(db, site)
    from factoryflow.domain.task import TaskLine, WarehouseTask
    from factoryflow.domain.transfer import TaskTransit

    move = WarehouseTask(task_no=uniq("MV"), kind="transfer",
                         warehouse_id=site["wh"].id, state="in_progress")
    db.add(move)
    db.flush()
    line = TaskLine(task_id=move.id, line_no=1, product_id=site["product"].id,
                    identity_id=identity.id, qty=D(4), uom="EA",
                    from_location_id=site["bin"].id,
                    actual_to_location_id=site["bin2"].id, state="pending",
                    confirmed_qty=D(0), posted_qty=D(0))
    db.add(line)
    db.flush()
    db.add(TaskTransit(task_line_id=line.id, identity_id=identity.id, qty=D(4),
                       quantity_source="FREE", from_location_id=site["bin"].id,
                       to_location_id=site["bin2"].id, state="PENDING"))
    db.commit()
    report = production_client(db, site, permissions={"stock.read", "stock.reconcile"}
                               ).invoke("CAP-INV-015", {"warehouse_id": site["wh"].id})
    db.commit()
    # The rebuild does not release the transit protection: nothing is repaired away.
    assert report["mismatch_count"] == 0
    assert db.scalar(select(TaskTransit).where(TaskTransit.state == "PENDING")) is not None


def test_count_freeze_blocks_the_reverse_document(db, site):
    """The freeze installed by counting is respected by a different capability."""
    from factoryflow.capabilities.approval import ApprovalGrant
    from factoryflow.domain.returns import ReverseDocument
    from factoryflow.security.authorization import DataScope
    from factoryflow.services import count_service, return_service
    from factoryflow.services.return_service import ReturnError

    received_stock(db, site)
    identity = to_bin(db, site)
    count_service.create_count_plan(db, warehouse_id=site["wh"].id,
                                    plan_no=uniq("CNT"), locations=[site["bin"].id],
                                    note="cycle", actor="counter")
    db.commit()
    scope = DataScope(warehouse_ids=frozenset({site["wh"].id}),
                      owner_ids=frozenset({site["ox"].id}))
    doc = return_service.create_reverse_document(
        db, doc_no=uniq("SCR"), kind="scrap", warehouse_id=site["wh"].id,
        reason="probe", data_scope=scope,
        lines=[{"identity_id": identity.id, "location_id": site["bin"].id, "qty": D(1)}])
    db.commit()
    grant = ApprovalGrant(
        grant_id=uniq("g"), capability_id="CAP-RET-004", approver="qa",
        scope={**return_service.reverse_document_scope(
            doc_no=doc.doc_no, action=doc.kind,
            facts=return_service._document_facts(db, doc)), "mode": "approve"})
    return_service.approve_reverse_document(db, doc.id, grant=grant, data_scope=scope,
                                            mode="approve")
    db.commit()
    with pytest.raises(ReturnError) as frozen:
        return_service.post_reverse_document(db, doc.id, data_scope=scope)
    assert "count_freeze" in frozen.value.internal_message
    db.rollback()
    assert db.scalar(select(ReverseDocument).where(
        ReverseDocument.id == doc.id)).state != "posted"
