"""RP-01 W4-5 batch 3 — CAP-INV-015 (rebuild dry run) / CAP-INV-016 (approved apply).

Both stay unadmitted in this batch, so the isolated admission assembly drives them while
the real authorisation, approval and lock paths run underneath.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from factoryflow.capabilities.approval import InMemoryApprovalRegistry
from factoryflow.capabilities.contracts import build_registry
from factoryflow.config import settings
from factoryflow.domain.masterdata import Owner, Site, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.domain.reservation import ReservationRebuildRun
from factoryflow.security import ScopeViolation
from factoryflow.services import inbound_service, reservation_service, task_service
from factoryflow.services.inbound_service import InboundLineInput
from factoryflow.testing import TestAdmissionClient, verified_test_context

D = Decimal
DRY = "CAP-INV-015"
APPLY = "CAP-INV-016"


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
    dock = Location(warehouse_id=wh.id, code=f"D{u}", name="D", kind="dock", zone_id=zone.id)
    bin_a = Location(warehouse_id=wh.id, code=f"B{u}", name="B", kind="bulk",
                     zone_id=zone.id, pick_sequence=1)
    bin_b = Location(warehouse_id=wh.id, code=f"B2{u}", name="B2", kind="bulk",
                     zone_id=zone.id, pick_sequence=2)
    db.add_all([dock, bin_a, bin_b])
    db.flush()
    product = Product(sku=f"SKU{u}", name="W", uom="EA", owner_id=ox.id)
    db.add(product)
    db.commit()
    return {"wh": wh, "wh2": other, "ox": ox, "oy": oy, "dock": dock,
            "bin": bin_a, "bin2": bin_b, "product": product}


def stock(db, scene, *, owner=None, qty=10, location=None):
    owner = owner or scene["ox"]
    location = location or scene["bin"]
    order = inbound_service.create_inbound_order(
        db, order_no=uniq("IN"), owner_id=owner.id, warehouse_id=scene["wh"].id,
        lines=[InboundLineInput(product_id=scene["product"].id, expected_qty=D(qty))])
    inbound_service.dispatch_inbound_order(db, order.id)
    receipt = inbound_service.create_receipt(
        db, receipt_no=uniq("RCV"), inbound_order_id=order.id,
        dock_location_id=scene["dock"].id)
    inbound_service.register_arrival(db, receipt.id)
    inbound_service.confirm_receipt_line(
        db, receipt_id=receipt.id, line_no=1, qty=D(qty), command_ref=uniq("c"))
    db.commit()
    task = task_service.create_putaway_tasks(db, warehouse_id=scene["wh"].id)[0]
    task_service.assign_task(db, task.id, assignee="clerk")
    for line in task.lines:
        task_service.confirm_task_line(db, task_id=task.id, line_no=line.line_no,
                                       to_location_id=location.id)
    task_service.post_task(db, task.id)
    db.commit()
    return db.scalar(select(InventoryIdentity).where(
        InventoryIdentity.product_id == scene["product"].id,
        InventoryIdentity.owner_id == owner.id))


def reserve(db, scene, identity, qty, *, location=None):
    location = location or scene["bin"]
    group = ReservationGroup(source_type="outbound_order", source_id=uniq("O"),
                             source_line="1", generation=1, total_qty=D(qty),
                             allocated_qty=D(qty), uom="EA", state="open")
    db.add(group)
    db.flush()
    db.add(ReservationAllocation(group_id=group.id, location_id=location.id,
                                 identity_id=identity.id, qty=D(qty),
                                 fulfilled_qty=D(0), state="open"))
    db.commit()
    return group


def snapshot(db):
    return {
        "balances": sorted((b.location_id, b.identity_id, str(b.on_hand),
                            str(b.reserved), str(b.held))
                           for b in db.scalars(select(StockBalance)).all()),
        "ledger": sorted((r.identity_id, r.location_id, str(r.qty_change), r.movement_type)
                         for r in db.scalars(select(StockLedger)).all()),
        "runs": sorted((r.run_id, r.mode, r.warehouse_id, r.outcome)
                       for r in db.scalars(select(ReservationRebuildRun)).all()),
    }


def client(db, scene, *, owners=None, permissions=("stock.read", "stock.reconcile",
                                                  "stock.reconcile.apply"),
           verifier=None):
    return TestAdmissionClient(
        db, admitted={DRY, APPLY},
        context=verified_test_context(
            permissions=set(permissions), warehouse_ids={scene["wh"].id},
            owner_ids=set(owners or {scene["ox"].id})),
        registry=build_registry(), approval_verifier=verifier,
    )


def _scope(scene):
    from factoryflow.security.authorization import DataScope

    return DataScope(warehouse_ids=frozenset({scene["wh"].id}),
                     owner_ids=frozenset({scene["ox"].id}))


def _grant_obj(run, *, digest, count):
    """An already-verified grant object (the service re-checks the persisted run)."""
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(capability_id=APPLY, approver="qa",
                           scope={"run_id": run["run_id"], "digest": digest,
                                  "mismatch_count": count})
    return registry.verify(token)


def apply_grant(run, *, count, digest, registry=None):
    registry = registry or InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(
        capability_id=APPLY, approver="qa-lead",
        scope={"run_id": run["run_id"], "digest": digest, "mismatch_count": count,
               "warehouse_id": run.get("warehouse_id")},
        )
    return token, registry


# ------------------------------------------------------------------ legal paths
def test_dry_run_reports_the_real_difference_and_writes_nothing(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 4)          # allocation says 4, balance says 0
    before = snapshot(db)
    report = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["mode"] == "dry_run" and report["outcome"] == "ok"
    assert report["mismatch_count"] == 1
    entry = report["mismatches"][0]
    assert (entry["location_id"], entry["identity_id"]) == (site["bin"].id, identity.id)
    assert (D(entry["current"]), D(entry["expected"])) == (D(0), D(4))
    after = snapshot(db)
    assert after["balances"] == before["balances"], "dry run never touches balances"
    assert len(after["runs"]) == len(before["runs"]) + 1, "the run is persisted"
    assert after["runs"][-1][1] == "dry_run"


def test_apply_repairs_reserved_and_leaves_everything_else(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 4)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    before = snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"])
    result = client(db, site, verifier=registry).invoke(
        APPLY, {"warehouse_id": site["wh"].id, "reason": "repair",
                "approved_run_id": dry["run_id"],
                "approved_digest": dry["snapshot_digest"],
                "approved_mismatch_count": dry["mismatch_count"]},
        approval=token)
    db.commit()
    assert result["outcome"] == "ok" and result["keys_changed"] == 1
    balance = db.scalar(select(StockBalance).where(
        StockBalance.location_id == site["bin"].id,
        StockBalance.identity_id == identity.id))
    assert balance.reserved == D(4)
    after = snapshot(db)
    assert after["balances"] != before["balances"], "reserved changed"
    assert after["ledger"] == before["ledger"], "no ledger row is written"
    assert balance.on_hand == D(10) and balance.held == D(0)


def test_apply_is_idempotent(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 3)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"])
    payload = {"warehouse_id": site["wh"].id, "reason": "repair",
               "approved_run_id": dry["run_id"], "approved_digest": dry["snapshot_digest"],
               "approved_mismatch_count": dry["mismatch_count"]}
    client(db, site, verifier=registry).invoke(APPLY, payload, approval=token)
    db.commit()
    after_first = snapshot(db)
    second = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert second["mismatch_count"] == 0, "nothing left to repair"
    assert snapshot(db)["balances"] == after_first["balances"]


# --------------------------------------------------------------- authorisation
def test_partial_owner_scope_refuses_the_whole_warehouse(db, site):
    mine = stock(db, site, qty=10)
    theirs = stock(db, site, owner=site["oy"], qty=10)
    reserve(db, site, mine, 2)
    reserve(db, site, theirs, 3)
    before = snapshot(db)
    with pytest.raises(ScopeViolation) as refusal:
        client(db, site, owners={site["ox"].id}).invoke(
            DRY, {"warehouse_id": site["wh"].id})
    assert "owner outside the authorised scope" in refusal.value.internal_message
    db.rollback()
    assert snapshot(db) == before


def test_foreign_owner_without_difference_is_still_authorised(db, site):
    """A balance with no mismatch still takes part, so it still has to be in scope."""
    mine = stock(db, site, qty=10)
    theirs = stock(db, site, owner=site["oy"], qty=10)
    reserve(db, site, mine, 2)          # only *my* key mismatches
    before = snapshot(db)
    with pytest.raises(ScopeViolation):
        client(db, site, owners={site["ox"].id}).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.rollback()
    assert snapshot(db) == before


def test_foreign_owner_with_zero_balance_is_still_authorised(db, site):
    mine = stock(db, site, qty=10)
    theirs = stock(db, site, owner=site["oy"], qty=5)
    balance = db.scalar(select(StockBalance).where(StockBalance.identity_id == theirs.id))
    balance.on_hand = D(0)
    db.commit()
    reserve(db, site, mine, 2)
    with pytest.raises(ScopeViolation):
        client(db, site, owners={site["ox"].id}).invoke(DRY, {"warehouse_id": site["wh"].id})


def test_reservation_without_balance_is_reported_not_invented(db, site):
    identity = stock(db, site, qty=10)
    other = Location(warehouse_id=site["wh"].id, code=uniq("BX"), name="X", kind="bulk")
    db.add(other)
    db.flush()
    reserve(db, site, identity, 2, location=other)   # no balance at `other`
    db.commit()
    before = snapshot(db)
    report = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["outcome"] == "aborted"
    assert "reservation exists without a stock balance" in report["aborted_reason"]
    assert snapshot(db)["balances"] == before["balances"]


def test_missing_warehouse_id_is_refused(db, site):
    from factoryflow.domain.errors import ValidationError

    with pytest.raises(ValidationError, match="explicit warehouse_id"):
        reservation_service.rebuild_reserved(db, mode="dry_run")


def test_missing_scope_is_refused(db, site):
    """The capability path refuses a call without a verified data scope."""
    from factoryflow.capabilities.client import CapabilityClient
    from factoryflow.security import PermissionDenied

    identity = stock(db, site, qty=5)
    reserve(db, site, identity, 1)
    legacy = CapabilityClient(db, granted={"stock.read", "stock.reconcile"})
    with pytest.raises(PermissionDenied) as refusal:
        legacy.invoke(DRY, {"warehouse_id": site["wh"].id})
    assert "verified data scope" in refusal.value.internal_message


def test_run_of_another_warehouse_is_refused(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 2)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"])
    from factoryflow.security.authorization import DataScope

    wide = DataScope(warehouse_ids=frozenset({site["wh"].id, site["wh2"].id}),
                     owner_ids=frozenset({site["ox"].id}))
    # The run belongs to wh1; asking for wh2 cannot use it.
    report = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=site["wh2"].id, reason="wrong",
        authorized_by="qa", approved_run_id=dry["run_id"],
        approved_digest=dry["snapshot_digest"],
        approved_mismatch_count=dry["mismatch_count"],
        data_scope=wide, grant=registry.verify(token))
    assert report.outcome == "aborted"
    assert "different warehouse" in report.aborted_reason
    db.rollback()


def test_wrong_count_or_digest_is_refused(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 2)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    before = snapshot(db)
    for digest, count, needle in ((dry["snapshot_digest"], 99, "does not match"),
                                  ("0" * 64, dry["mismatch_count"], "digest does not match")):
        from factoryflow.security.authorization import DataScope

        report = reservation_service.rebuild_reserved(
            db, mode="apply", warehouse_id=site["wh"].id, reason="probe",
            authorized_by="qa", approved_run_id=dry["run_id"],
            approved_digest=digest, approved_mismatch_count=count,
            data_scope=DataScope(warehouse_ids=frozenset({site["wh"].id}),
                                 owner_ids=frozenset({site["ox"].id})),
            grant=_grant_obj(dry, digest=digest, count=count))
        assert report.outcome == "aborted" and needle in report.aborted_reason
        db.rollback()
    assert snapshot(db)["balances"] == before["balances"]


def test_stale_approval_after_the_data_changed_is_refused(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 2)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    # A later reservation changes the answer: the reviewed snapshot is stale.
    reserve(db, site, identity, 3)
    before = snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"])
    report = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=site["wh"].id, reason="probe",
        authorized_by="qa", approved_run_id=dry["run_id"],
        approved_digest=dry["snapshot_digest"],
        approved_mismatch_count=dry["mismatch_count"],
        data_scope=_scope(site), grant=registry.verify(token))
    assert report.outcome == "aborted"
    assert "changed since the dry run" in report.aborted_reason
    db.rollback()
    assert snapshot(db)["balances"] == before["balances"]
