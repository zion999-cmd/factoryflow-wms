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
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.testing import verified_test_context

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
        "balances": sorted(
            ((b.location_id, b.identity_id, str(b.on_hand), str(b.reserved),
              str(b.held)) for b in db.scalars(select(StockBalance)).all()),
            key=lambda row: (row[0] or -1, row[1] or -1)),
        "ledger": sorted(
            ((r.identity_id, r.location_id, str(r.qty_change), r.movement_type)
             for r in db.scalars(select(StockLedger)).all()),
            key=lambda row: (row[0] or -1, row[1] or -1, row[2], row[3] or '')),
        "runs": sorted(((r.run_id, r.mode, r.warehouse_id, r.outcome)
                        for r in db.scalars(select(ReservationRebuildRun)).all()),
                       key=lambda row: (str(row[0]), str(row[1]), row[2] or -1,
                                        str(row[3]))),
    }


def client(db, scene, *, owners=None, permissions=("stock.read", "stock.reconcile",
                                                  "stock.reconcile.apply"),
           verifier=None):
    return CapabilityClient(
        db,
        context=verified_test_context(
            permissions=set(permissions), warehouse_ids={scene["wh"].id},
            owner_ids=set(owners or {scene["ox"].id})),
        registry=build_registry(), approval_verifier=verifier,
    )


def _scope(scene):
    from factoryflow.security.authorization import DataScope

    return DataScope(warehouse_ids=frozenset({scene["wh"].id}),
                     owner_ids=frozenset({scene["ox"].id}))


def _grant_obj(run, *, digest, count, warehouse_id):
    """An already-verified grant object (the service re-checks the persisted run)."""
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(capability_id=APPLY, approver="qa",
                           scope={"run_id": run["run_id"], "digest": digest,
                                  "mismatch_count": count,
                                  "warehouse_id": warehouse_id})
    return registry.verify(token)


def apply_grant(run, *, count, digest, warehouse_id, registry=None):
    registry = registry or InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(
        capability_id=APPLY, approver="qa-lead",
        scope={"run_id": run["run_id"], "digest": digest, "mismatch_count": count,
               "warehouse_id": warehouse_id},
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
    mine = [r for r in after["runs"] if r[0] == report["run_id"]]
    assert mine and mine[0][1] == "dry_run", "this run is persisted as a dry run"
    assert len(after["runs"]) == len(before["runs"]) + 1


def test_apply_repairs_reserved_and_leaves_everything_else(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 4)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    before = snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"], warehouse_id=site["wh"].id)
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
                                  digest=dry["snapshot_digest"], warehouse_id=site["wh"].id)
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
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh2"].id)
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
    assert "not issued for this warehouse" in report.aborted_reason
    # The refusal must not name the warehouse the run really belongs to.
    assert str(site["wh"].id) not in report.aborted_reason
    assert str(site["wh2"].id) not in report.aborted_reason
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
            grant=_grant_obj(dry, digest=digest, count=count,
                                  warehouse_id=site["wh"].id))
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
                                  digest=dry["snapshot_digest"], warehouse_id=site["wh"].id)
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


# ===== W4-5 batch 3 final evidence =========================================
def full_snapshot(db):
    from factoryflow.domain.reservation import StockHold, StockHoldAllocation

    return {
        **snapshot(db),
        "groups": sorted((g.id, g.state, str(g.total_qty), str(g.allocated_qty))
                         for g in db.scalars(select(ReservationGroup)).all()),
        "allocations": sorted((a.id, a.location_id, a.identity_id, str(a.qty),
                               str(a.fulfilled_qty), a.state)
                              for a in db.scalars(select(ReservationAllocation)).all()),
        "holds": sorted((h.id, h.scope, str(h.qty), str(h.allocated_qty), h.state,
                         h.reason_code)
                        for h in db.scalars(select(StockHold)).all()),
    }


def _scope_of(scene):
    from factoryflow.security.authorization import DataScope

    return DataScope(warehouse_ids=frozenset({scene["wh"].id}),
                     owner_ids=frozenset({scene["ox"].id, scene["oy"].id}))


def _apply(db, scene, dry, *, registry, token=None, threshold=0, digest=None, count=None):
    token = token or apply_grant(dry, count=dry["mismatch_count"],
                                 digest=dry["snapshot_digest"],
                                 warehouse_id=scene["wh"].id)[0]
    return reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=scene["wh"].id, reason="repair",
        authorized_by="qa", approved_run_id=dry["run_id"],
        approved_digest=digest or dry["snapshot_digest"],
        approved_mismatch_count=count if count is not None else dry["mismatch_count"],
        threshold=threshold, data_scope=_scope_of(scene),
        grant=registry.verify(token))


def test_multi_owner_warehouse_dry_run_and_apply_with_full_scope(db, site):
    mine = stock(db, site, qty=10)
    theirs = stock(db, site, owner=site["oy"], qty=10)
    reserve(db, site, mine, 2)
    reserve(db, site, theirs, 3)
    before = full_snapshot(db)
    dry = client(db, site, owners={site["ox"].id, site["oy"].id}).invoke(
        DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert dry["mismatch_count"] == 2
    assert full_snapshot(db)["balances"] == before["balances"]
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh"].id)
    result = client(db, site, owners={site["ox"].id, site["oy"].id},
                    verifier=registry).invoke(
        APPLY, {"warehouse_id": site["wh"].id, "reason": "repair",
                "approved_run_id": dry["run_id"],
                "approved_digest": dry["snapshot_digest"],
                "approved_mismatch_count": dry["mismatch_count"]},
        approval=token)
    db.commit()
    assert result["keys_changed"] == 2
    after = full_snapshot(db)
    assert after["allocations"] == before["allocations"], "allocations untouched"
    assert after["groups"] == before["groups"], "groups untouched"
    assert after["ledger"] == before["ledger"]
    reserved = {(b[0], b[1]): b[3] for b in after["balances"]}
    assert reserved[(site["bin"].id, mine.id)] == "2.0000"
    assert reserved[(site["bin"].id, theirs.id)] == "3.0000"


def test_apply_with_partial_owner_scope_is_refused(db, site):
    mine = stock(db, site, qty=10)
    theirs = stock(db, site, owner=site["oy"], qty=10)
    reserve(db, site, mine, 2)
    reserve(db, site, theirs, 3)
    dry = client(db, site, owners={site["ox"].id, site["oy"].id}).invoke(
        DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    before = full_snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh"].id)
    with pytest.raises(ScopeViolation):
        client(db, site, owners={site["ox"].id}, verifier=registry).invoke(
            APPLY, {"warehouse_id": site["wh"].id, "reason": "repair",
                    "approved_run_id": dry["run_id"],
                    "approved_digest": dry["snapshot_digest"],
                    "approved_mismatch_count": dry["mismatch_count"]},
            approval=token)
    db.rollback()
    assert full_snapshot(db) == before


def test_grant_missing_the_warehouse_binding_is_refused(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 2)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(capability_id=APPLY, approver="qa",
                           scope={"run_id": dry["run_id"],
                                  "digest": dry["snapshot_digest"],
                                  "mismatch_count": dry["mismatch_count"]})
    before = full_snapshot(db)
    with pytest.raises(PermissionError, match="warehouse_id"):
        _apply(db, site, dry, registry=registry, token=token)
    db.rollback()
    assert full_snapshot(db) == before


def test_aborted_run_cannot_be_executed(db, site):
    """A dry run that itself aborted is not evidence an apply may execute."""
    identity = stock(db, site, qty=10)
    other = Location(warehouse_id=site["wh"].id, code=uniq("BX"), name="X", kind="bulk")
    db.add(other)
    db.flush()
    reserve(db, site, identity, 2, location=other)     # no balance: dry run aborts
    db.commit()
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert dry["outcome"] == "aborted"
    before = full_snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh"].id)
    report = _apply(db, site, dry, registry=registry, token=token)
    assert report.outcome == "aborted"
    db.rollback()
    assert full_snapshot(db) == before


def test_threshold_cannot_be_loosened_or_negative(db, site):
    from factoryflow.domain.errors import ValidationError

    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 2)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id, "threshold": 1})
    db.commit()
    before = full_snapshot(db)
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh"].id)
    report = _apply(db, site, dry, registry=registry, token=token, threshold=0)
    assert report.outcome == "aborted" and "looser" in report.aborted_reason
    db.rollback()
    with pytest.raises(ValidationError, match="threshold cannot be negative"):
        reservation_service.rebuild_reserved(
            db, mode="dry_run", warehouse_id=site["wh"].id, threshold=-1,
            data_scope=_scope_of(site))
    assert full_snapshot(db) == before


def test_repaired_reserved_may_not_exceed_on_hand_with_protections(db, site):
    """held + free transit stay part of the balance: a repair may not overrun them."""
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 9)
    from factoryflow.domain.models import StockBalance as _Balance

    balance = db.scalar(select(_Balance).where(_Balance.identity_id == identity.id))
    balance.held = D(4)                     # 9 + 4 > 10: cannot be repaired safely
    db.commit()
    before = full_snapshot(db)
    report = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["outcome"] == "aborted"
    assert "holds" in report["aborted_reason"] or "exceeds" in report["aborted_reason"]
    assert full_snapshot(db)["balances"] == before["balances"]


def test_fatal_and_mismatch_on_one_key_produce_a_stable_report(db, site):
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 20)          # expected 20 > on_hand 10
    db.commit()
    first = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    second = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert first["outcome"] == second["outcome"] == "aborted"
    assert first["snapshot_digest"] == second["snapshot_digest"], "digest is stable"
    assert first["mismatch_count"] == second["mismatch_count"] == 1


def test_missing_permission_is_refused(db, site):
    from factoryflow.capabilities import ContractError

    identity = stock(db, site, qty=5)
    reserve(db, site, identity, 1)
    with pytest.raises(ContractError, match="missing permissions"):
        client(db, site, permissions={"stock.read"}).invoke(
            APPLY, {"warehouse_id": site["wh"].id, "reason": "repair",
                    "approved_run_id": "0" * 36, "approved_digest": "a" * 64,
                    "approved_mismatch_count": 0})


# ===== W5 entrance conditions: transit protection, per-row facts, replay =====
def _pending_transit(db, site, identity, qty, *, source="RESERVED"):
    from factoryflow.domain.task import TaskLine, WarehouseTask
    from factoryflow.domain.transfer import TaskTransit

    task = WarehouseTask(task_no=uniq("MV"), kind="transfer",
                         warehouse_id=site["wh"].id, state="in_progress")
    db.add(task)
    db.flush()
    line = TaskLine(task_id=task.id, line_no=1, product_id=site["product"].id,
                    identity_id=identity.id, qty=D(qty), uom="EA",
                    from_location_id=site["bin"].id,
                    actual_to_location_id=site["bin2"].id, state="pending",
                    confirmed_qty=D(0), posted_qty=D(0))
    db.add(line)
    db.flush()
    db.add(TaskTransit(task_line_id=line.id, identity_id=identity.id, qty=D(qty),
                       quantity_source=source, from_location_id=site["bin"].id,
                       to_location_id=site["bin2"].id, state="PENDING"))
    db.commit()


def test_reserved_transit_above_the_rebuilt_value_aborts(db, site):
    """A pending RESERVED claim may not be released by the rebuild."""
    identity = stock(db, site, qty=10)
    _pending_transit(db, site, identity, 6, source="RESERVED")
    before = full_snapshot(db)
    report = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["outcome"] == "aborted"
    assert "cannot be repaired safely" in report["aborted_reason"]
    assert full_snapshot(db)["balances"] == before["balances"]


def test_one_broken_allocation_is_not_cancelled_out_by_a_healthy_one(db, site):
    """The aggregate looks right; one row is impossible. The run must abort."""
    identity = stock(db, site, qty=10)
    good = reserve(db, site, identity, 4)
    bad = reserve(db, site, identity, 4)
    allocation = db.scalar(select(ReservationAllocation).where(
        ReservationAllocation.group_id == bad.id))
    allocation.fulfilled_qty = D(6)         # fulfilled > qty: remaining -2
    db.commit()
    before = full_snapshot(db)
    report = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    assert report["outcome"] == "aborted"
    assert "allocation_over_fulfilled" in report["aborted_reason"]
    assert full_snapshot(db)["balances"] == before["balances"]
    assert good.id != bad.id


def test_real_competing_transaction_adds_out_of_scope_stock_before_the_lock(
    db, site, monkeypatch
):
    """B commits out-of-scope stock while A waits for the lock; the locked view refuses.

    The warehouse starts inside A's scope - asserted, not assumed - and B is a real
    independent PostgreSQL session whose commit happens inside the lock hook, before A
    acquires the exclusive rebuild lock. A then refuses through the production client,
    and the snapshot taken after B's commit proves A itself changed nothing.
    """
    import factoryflow.services.reservation_service as svc
    from factoryflow.security.authorization import DataScope

    mine = stock(db, site, qty=10)
    reserve(db, site, mine, 2)
    scope = DataScope(warehouse_ids=frozenset({site["wh"].id}),
                      owner_ids=frozenset({site["ox"].id}))
    # 1. A's initial facts really are inside its scope: only its own stock exists.
    before = full_snapshot(db)
    # Owners of stock that actually sits in *this* warehouse.
    from factoryflow.domain.models import Location as _Loc

    owners_before = set(db.scalars(
        select(InventoryIdentity.owner_id)
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .join(_Loc, _Loc.id == StockBalance.location_id)
        .where(_Loc.warehouse_id == site["wh"].id)
    ).all())
    assert owners_before == {site["ox"].id}, owners_before
    assert db.scalar(select(ReservationAllocation).where(
        ReservationAllocation.location_id.in_(
            select(_Loc.id).where(_Loc.warehouse_id == site["wh"].id)))) is not None
    from factoryflow.domain.models import Location as _L2

    warehouse_allocs = db.scalars(
        select(ReservationAllocation).where(ReservationAllocation.location_id.in_(
            select(_L2.id).where(_L2.warehouse_id == site["wh"].id)))
    ).all()
    assert len(warehouse_allocs) == 1, warehouse_allocs

    state = {"reached": 0, "snapshot": None, "foreign_identity": None}
    real_lock = svc.acquire_rebuild_lock

    def hook(session, warehouse_id):
        state["reached"] += 1
        if state["reached"] == 1:
            concurrent = _other_session()
            try:
                # 2. B adds another owner's stock *and* its reservation, then commits.
                foreign = stock(concurrent, site, owner=site["oy"], qty=5)
                reserve(concurrent, site, foreign, 3)
                state["foreign_identity"] = foreign.id
            finally:
                concurrent.close()
            snap = _other_session()
            try:
                state["snapshot"] = full_snapshot(snap)
            finally:
                snap.close()
        return real_lock(session, warehouse_id)

    monkeypatch.setattr(svc, "acquire_rebuild_lock", hook)
    # 3. A runs through the production capability client, not the service directly.
    with pytest.raises(ScopeViolation):
        client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})   # scope: own owner only
    db.rollback()

    # 4. A wrote nothing: the balances/allocations/ledger/runs equal B's committed state.
    assert state["reached"] >= 1 and state["snapshot"] is not None
    assert full_snapshot(db) == state["snapshot"], "A added no balance, reservation or run"
    assert len(state["snapshot"]["ledger"]) > len(before["ledger"]), "B's own stock wrote rows"
    assert full_snapshot(db)["ledger"] == state["snapshot"]["ledger"], "A wrote no ledger row"
    assert state["foreign_identity"] is not None
    # The foreign stock B committed is what made A refuse.
    assert db.scalar(select(ReservationAllocation).where(
        ReservationAllocation.identity_id == state["foreign_identity"])) is not None


def test_repeated_apply_does_not_change_stock_twice(db, site):
    """The same apply request is executed twice through the capability, not a dry run."""
    identity = stock(db, site, qty=10)
    reserve(db, site, identity, 3)
    dry = client(db, site).invoke(DRY, {"warehouse_id": site["wh"].id})
    db.commit()
    token, registry = apply_grant(dry, count=dry["mismatch_count"],
                                  digest=dry["snapshot_digest"],
                                  warehouse_id=site["wh"].id)
    payload = {"warehouse_id": site["wh"].id, "reason": "repair",
               "approved_run_id": dry["run_id"], "approved_digest": dry["snapshot_digest"],
               "approved_mismatch_count": dry["mismatch_count"]}
    first = client(db, site, verifier=registry).invoke(APPLY, payload, approval=token)
    db.commit()
    assert first["outcome"] == "ok" and first["keys_changed"] == 1
    after_first = full_snapshot(db)

    # The same business request again: the reviewed snapshot no longer matches the
    # data (nothing left to repair), so the apply is safely refused or aborted.
    refused: str | None = None
    try:
        second = client(db, site, verifier=registry).invoke(APPLY, payload, approval=token)
    except Exception as exc:                      # a refusal is equally acceptable
        refused = type(exc).__name__
    else:
        db.commit()
        refused = f"outcome={second['outcome']}"
        assert second["outcome"] == "aborted", second
        assert second["keys_changed"] == 0
    db.rollback()
    assert refused is not None
    after_second = full_snapshot(db)
    assert after_second["balances"] == after_first["balances"], "reserved not changed twice"
    assert after_second["ledger"] == after_first["ledger"], "no second movement"
    assert after_second["allocations"] == after_first["allocations"]
    assert after_second["groups"] == after_first["groups"]


def _other_session():
    from sqlalchemy.orm import sessionmaker

    global _ENGINE
    if _ENGINE is None:
        _ENGINE = create_engine(settings.database_url)
    return sessionmaker(bind=_ENGINE, expire_on_commit=False)()


_ENGINE = None
