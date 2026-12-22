"""P0005.1 — the persisted approval platform and its transaction semantics."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.approvals import (
    ApprovalRequest,
    DatabaseApprovalVerifier,
    decide,
    describe,
    request_approval,
    revoke,
)
from factoryflow.capabilities.approval import ApprovalError, ApprovalToken
from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.security import PermissionDenied
from factoryflow.services import inbound_service, task_service
from factoryflow.services.inbound_service import InboundLineInput

D = Decimal


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def other_session():
    engine = create_engine(settings.database_url)
    return sessionmaker(bind=engine, expire_on_commit=False)()


@pytest.fixture()
def site(db):
    u = uuid4().hex[:6]
    s = Site(code=f"S{u}", name="Site")
    wh = Warehouse(code=f"W{u}", name="W")
    db.add_all([s, wh])
    db.flush()
    ox = Owner(code=f"OX{u}", name="Owner")
    oy = Owner(code=f"OY{u}", name="Other")
    db.add_all([ox, oy])
    db.flush()
    zone = Zone(warehouse_id=wh.id, code=f"Z{u}", name="Bulk", kind="bulk")
    db.add(zone)
    db.flush()
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="D", kind="dock", zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    db.add_all([dock, bin_a])
    db.flush()
    product = Product(sku=f"SKU{u}", name="W", uom="EA", owner_id=ox.id)
    db.add(product)
    db.commit()
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=ox.id, warehouse_id=wh.id,
        lines=[InboundLineInput(product_id=product.id, expected_qty=D(10))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id, dock_location_id=dock.id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(10), command_ref=uniq("c"))
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=wh.id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=bin_a.id)
    task_service.post_task(db, task.id)
    db.commit()
    identity = db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == product.id))
    return {"wh": wh, "ox": ox, "oy": oy, "bin": bin_a, "identity": identity, "task_id": task.id}


def scope_of(site):
    return {"task_id": site["task_id"], "warehouse_id": site["wh"].id, "action": "compensate"}


# --------------------------------------------------------------- lifecycle
def test_request_approve_verify_consume(db, site):
    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk", warehouse_id=site["wh"].id,
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    with pytest.raises(PermissionDenied):
        decide(db, approval_id=request.approval_id, approver="clerk", approve=True)
    db.rollback()

    decide(db, approval_id=request.approval_id, approver="supervisor", approve=True,
           note="ok", approver_warehouse_ids={site["wh"].id},
           approved_for="supervisor")
    db.commit()
    verifier = DatabaseApprovalVerifier(db)
    grant = verifier.verify(ApprovalToken(token=request.approval_id, signature=""))
    assert grant.capability_id == "CAP-MV-002" and grant.approver == "supervisor"
    assert grant.covers("CAP-MV-002", scope_of(site))

    verifier.consume(grant, executor="supervisor")
    db.commit()
    assert describe(db, request.approval_id)["status"] == "consumed"
    with pytest.raises(ApprovalError, match="already consumed"):
        verifier.verify(ApprovalToken(token=request.approval_id, signature=""))


def test_approver_scope_must_cover_the_request(db, site):
    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk", warehouse_id=site["wh"].id,
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    with pytest.raises(PermissionDenied):
        decide(db, approval_id=request.approval_id, approver="supervisor", approve=True,
               approver_warehouse_ids={site["wh"].id + 999})
    db.rollback()
    assert describe(db, request.approval_id)["status"] == "requested"


def test_rejected_and_revoked_are_not_usable(db, site):
    rejected = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                                requested_by="clerk",
                                authorised_warehouse_ids={site["wh"].id},
                                authorised_owner_ids={site["ox"].id})
    db.commit()
    decide(db, approval_id=rejected.approval_id, approver="boss", approve=False,
           approved_for="supervisor")
    db.commit()
    with pytest.raises(ApprovalError, match="not approved"):
        DatabaseApprovalVerifier(db).verify(
            ApprovalToken(token=rejected.approval_id, signature=""))

    revocable = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                                 requested_by="clerk",
                                 authorised_warehouse_ids={site["wh"].id},
                                 authorised_owner_ids={site["ox"].id},
                                 approved_for="supervisor")
    db.commit()
    decide(db, approval_id=revocable.approval_id, approver="boss", approve=True,
           approved_for="supervisor")
    db.commit()
    revoke(db, approval_id=revocable.approval_id, actor="boss")
    db.commit()
    with pytest.raises(ApprovalError, match="revoked"):
        DatabaseApprovalVerifier(db).verify(
            ApprovalToken(token=revocable.approval_id, signature=""))


def test_expired_approval_is_refused_and_marked(db, site):
    from datetime import datetime, timezone

    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk",
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    decide(db, approval_id=request.approval_id, approver="boss", approve=True,
           approved_for="supervisor")
    # Expire it after approval: the execution must recompute the validity window.
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.approval_id == request.approval_id))
    row.expires_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    db.commit()
    with pytest.raises(ApprovalError, match="expired"):
        DatabaseApprovalVerifier(db).verify(
            ApprovalToken(token=request.approval_id, signature=""))
    db.commit()
    assert describe(db, request.approval_id)["status"] == "expired"


def test_exactly_one_execution_can_consume(db, site):
    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk",
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    decide(db, approval_id=request.approval_id, approver="boss", approve=True,
           approved_for="supervisor")
    db.commit()

    first = other_session()
    second = other_session()
    try:
        grant_a = DatabaseApprovalVerifier(first).verify(
            ApprovalToken(token=request.approval_id, signature=""))
        grant_b = DatabaseApprovalVerifier(second).verify(
            ApprovalToken(token=request.approval_id, signature=""))
        DatabaseApprovalVerifier(first).consume(grant_a, executor="supervisor")
        first.commit()
        with pytest.raises(ApprovalError, match="could not be consumed"):
            DatabaseApprovalVerifier(second).consume(grant_b, executor="supervisor")
        second.rollback()
    finally:
        first.close()
        second.close()
    db.expire_all()
    assert describe(db, request.approval_id)["status"] == "consumed"
    assert describe(db, request.approval_id)["consumed_by"] == "supervisor"


def test_failed_execution_rolls_the_consumption_back(db, site):
    """Consumption rides the business transaction: no rollback, no "consumed but not applied"."""
    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk",
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    decide(db, approval_id=request.approval_id, approver="boss", approve=True,
           approved_for="supervisor")
    db.commit()
    verifier = DatabaseApprovalVerifier(db)
    grant = verifier.verify(ApprovalToken(token=request.approval_id, signature=""))
    verifier.consume(grant, executor="supervisor")
    db.rollback()                              # the business step failed
    assert describe(db, request.approval_id)["status"] == "approved"
    # ...and the approval is still usable after the rollback.
    grant = DatabaseApprovalVerifier(db).verify(
        ApprovalToken(token=request.approval_id, signature=""))
    assert grant.grant_id == request.approval_id


def test_a_revoked_approval_cannot_race_into_a_consumption(db, site):
    request = request_approval(db, capability_id="CAP-MV-002", scope=scope_of(site),
                               requested_by="clerk",
                               authorised_warehouse_ids={site["wh"].id},
                               authorised_owner_ids={site["ox"].id},
                               approved_for="supervisor")
    db.commit()
    decide(db, approval_id=request.approval_id, approver="boss", approve=True,
           approved_for="supervisor")
    db.commit()
    winner = other_session()
    try:
        grant = DatabaseApprovalVerifier(winner).verify(
            ApprovalToken(token=request.approval_id, signature=""))
        revoke(db, approval_id=request.approval_id, actor="boss")
        db.commit()
        with pytest.raises(ApprovalError, match="could not be consumed"):
            DatabaseApprovalVerifier(winner).consume(grant, executor="supervisor")
        winner.rollback()
    finally:
        winner.close()
    assert describe(db, request.approval_id)["status"] == "revoked"
