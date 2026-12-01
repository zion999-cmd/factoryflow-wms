"""P0004.1 domain foundation tests.

Covers the scenario list mandated by P0004.1 §八:

  S1  same SKU, different owner isolation
  S2  same lot, different quality status isolation
  S3  one demand line allocated across two locations
  S4  re-allocation after cancel uses generation
  S5  replayed release does not touch a newer reservation
  S6  concurrent reservation never over-allocates
  S7  HU load / move / split / merge / repack conservation
  S8  HU content reconciles with balances and ledger
  S9  reserved rebuild is mutually exclusive with writers
  S10 migration keeps stock and ledger history consistent (drill covered in ops)
  S11 capability contract ↔ permission ↔ error code ↔ help document
"""

from __future__ import annotations

import threading
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.capabilities import CapabilityRegistry, ContractError, SideEffect, validate_input
from factoryflow.security.authorization import DataScope
from factoryflow.testing import verified_test_context
from factoryflow.capabilities.client import CapabilityClient
from factoryflow.capabilities.contracts import build_registry
from factoryflow.domain.errors import IdempotencyConflict
from factoryflow.domain.hu import HandlingUnit, HuRelation
from factoryflow.domain.models import InventoryIdentity, StockBalance, StockLedger
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.errors import DataIntegrityError, ValidationError
from factoryflow.services import hu_service, inventory_service, masterdata_service, reservation_service


def ref(prefix: str = "cmd") -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def receipt(session, structure, qty, *, owner_id=None, quality="AVAILABLE", hu_id=None, batch=None):
    lines = [
        PostingLine(
            location_id=structure.loc_a.id,
            product_id=structure.product.id,
            qty_change=Decimal(str(qty)),
            uom="EA",
            movement_type="receipt",
            owner_id=owner_id or structure.owner.id,
            quality_status=quality,
            hu_id=hu_id,
            batch=batch,
        )
    ]
    return post(
        session,
        command_ref=ref("rcv"),
        payload_hash=compute_payload_hash(lines),
        lines=lines,
    )


# --------------------------------------------------------------------- S1
def test_s1_same_sku_different_owner_is_isolated(db, structure):
    other_owner = masterdata_service.create_owner(db, code="OWNER-B", name="Second owner")
    receipt(db, structure, 100)
    receipt(db, structure, 40, owner_id=other_owner.id)
    db.commit()

    # RP-01 W3: the service requires an explicit data scope. This test asks for
    # *both* owners on purpose, so the scope is deliberately the full set under
    # test; the isolation being asserted is the identity split, not the filter.
    scope = DataScope(
        warehouse_ids=frozenset({structure.warehouse.id}),
        owner_ids=frozenset({structure.owner.id, other_owner.id}),
    )
    rows = inventory_service.stock_by_product(
        db, product_id=structure.product.id, scope=scope
    )
    by_owner = {}
    for row in rows:
        by_owner.setdefault(row["owner_id"], Decimal(0))
        by_owner[row["owner_id"]] += Decimal(row["on_hand"])

    assert by_owner[structure.owner.id] == Decimal("100")
    assert by_owner[other_owner.id] == Decimal("40")
    assert len({r["identity_id"] for r in rows}) == 2, "owners must not share an identity"


# --------------------------------------------------------------------- S2
def test_s2_same_lot_different_quality_is_isolated(db, structure):
    receipt(db, structure, 60, quality="AVAILABLE", batch="L-1")
    receipt(db, structure, 25, quality="QUARANTINE", batch="L-1")
    db.commit()

    scope = DataScope(
        warehouse_ids=frozenset({structure.warehouse.id}),
        owner_ids=frozenset({structure.owner.id}),
    )
    rows = inventory_service.stock_by_product(
        db, product_id=structure.product.id, scope=scope
    )
    assert len(rows) == 2
    statuses = {r["quality_status"] for r in rows}
    assert statuses == {"AVAILABLE", "QUARANTINE"}

    # The quarantined slice is never allocatable, regardless of quantity.
    quarantine = next(r for r in rows if r["quality_status"] == "QUARANTINE")
    available = inventory_service.available(
        db, location_id=quarantine["location_id"], identity_id=quarantine["identity_id"]
    )
    assert available.allocatable == Decimal(0)
    assert available.reason == "quality_gate"

    # Moving between quality states is a conserving transition, not an UPDATE.
    avail_row = next(r for r in rows if r["quality_status"] == "AVAILABLE")
    before = inventory_service.total_on_hand(db, product_id=structure.product.id)
    lines = [
        PostingLine(location_id=avail_row["location_id"], product_id=structure.product.id,
                    qty_change=Decimal("-10"), uom="EA", movement_type="quality_out",
                    identity_id=avail_row["identity_id"]),
        PostingLine(location_id=avail_row["location_id"], product_id=structure.product.id,
                    qty_change=Decimal("10"), uom="EA", movement_type="quality_in",
                    owner_id=structure.owner.id, quality_status="BLOCKED", batch="L-1"),
    ]
    post(db, command_ref=ref("q"), payload_hash=compute_payload_hash(lines), lines=lines,
         conserving=True)
    db.commit()
    assert inventory_service.total_on_hand(db, product_id=structure.product.id) == before


# --------------------------------------------------------------------- S3
def test_s3_one_demand_line_allocates_across_two_locations(db, structure):
    # 30 at loc_a, 30 at loc_b: a 50-unit demand must split across both.
    receipt(db, structure, 60)
    db.commit()
    lines = [
        PostingLine(location_id=structure.loc_a.id, product_id=structure.product.id,
                    qty_change=Decimal("-30"), uom="EA", movement_type="move",
                    owner_id=structure.owner.id),
        PostingLine(location_id=structure.loc_b.id, product_id=structure.product.id,
                    qty_change=Decimal("30"), uom="EA", movement_type="move",
                    owner_id=structure.owner.id),
    ]
    post(db, command_ref=ref("mv"), payload_hash=compute_payload_hash(lines), lines=lines,
         conserving=True)
    db.commit()

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-1", source_line="1",
        product_id=structure.product.id, qty="50", uom="EA",
        command_ref=ref("rsv"), owner_id=structure.owner.id,
        warehouse_id=structure.warehouse.id,
    )
    db.commit()

    allocs = db.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
    ).scalars().all()
    assert len(allocs) == 2, "one demand line must be able to span two balance keys"
    assert sum(a.qty for a in allocs) == Decimal("50")
    assert {a.location_id for a in allocs} == {structure.loc_a.id, structure.loc_b.id}
    assert group.generation == 1


# --------------------------------------------------------------------- S4
def test_s4_reallocation_after_cancel_uses_next_generation(db, structure):
    receipt(db, structure, 100)
    db.commit()

    first = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-2", source_line="1",
        product_id=structure.product.id, qty="40", uom="EA", command_ref=ref("rsv"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    reservation_service.release(db, group_id=first.id, command_ref=ref("rel"),
                                warehouse_id=structure.warehouse.id)
    db.commit()

    second = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-2", source_line="1",
        product_id=structure.product.id, qty="40", uom="EA", command_ref=ref("rsv"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    assert second.generation == 2, "re-allocation must advance the generation"
    assert first.state == "released"
    assert second.id != first.id


# --------------------------------------------------------------------- S5
def test_s5_replayed_release_does_not_eat_a_newer_reservation(db, structure):
    """The exact defect Q7's `max(0, reserved - qty)` cannot prevent."""
    receipt(db, structure, 100)
    db.commit()

    r1 = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-3", source_line="1",
        product_id=structure.product.id, qty="40", uom="EA", command_ref=ref("r1"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    release_cmd = "rel-once"
    reservation_service.release(db, group_id=r1.id, command_ref=release_cmd,
                                warehouse_id=structure.warehouse.id)
    db.commit()
    assert _reserved(db, structure) == Decimal(0)

    # A brand new reservation appears afterwards.
    r2 = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-3", source_line="2",
        product_id=structure.product.id, qty="40", uom="EA", command_ref=ref("r2"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert _reserved(db, structure) == Decimal("40")

    # Replay the *first* release command — it must be a no-op.
    reservation_service.release(db, group_id=r1.id, command_ref=release_cmd,
                                warehouse_id=structure.warehouse.id)
    db.commit()
    assert _reserved(db, structure) == Decimal("40"), "replay must not touch r2"
    assert r2.state == "open"


def test_s5_release_with_different_payload_hash_conflicts(db, structure):
    receipt(db, structure, 100)
    db.commit()
    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-4", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    cmd = "rel-conflict"
    reservation_service.release(db, group_id=group.id, command_ref=cmd,
                                payload_hash="hash-a", warehouse_id=structure.warehouse.id)
    db.commit()
    with pytest.raises(IdempotencyConflict) as excinfo:
        reservation_service.release(db, group_id=group.id, command_ref=cmd,
                                    payload_hash="hash-b",
                                    warehouse_id=structure.warehouse.id)
    assert excinfo.value.code == "IDEMPOTENCY_CONFLICT"


# --------------------------------------------------------------------- S6
def test_s6_concurrent_reservations_never_over_allocate(engine, structure):
    session = Session(engine)
    receipt(session, structure, 100)
    session.commit()
    session.close()

    results: list = [None, None]

    def worker(index: int) -> None:
        s = Session(engine)
        try:
            reservation_service.create_reservation(
                s, source_type="outbound", source_id=f"OUT-C{index}", source_line="1",
                product_id=structure.product.id, qty="70", uom="EA",
                command_ref=ref(f"c{index}"), owner_id=structure.owner.id,
                warehouse_id=structure.warehouse.id,
            )
            s.commit()
            results[index] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            results[index] = type(exc).__name__
        finally:
            s.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    s = Session(engine)
    total_reserved = s.execute(
        select(StockBalance.reserved).where(StockBalance.product_id == structure.product.id)
    ).scalars().all()
    reserved_sum = sum(total_reserved, Decimal(0))
    on_hand = s.execute(
        select(StockBalance.on_hand).where(StockBalance.product_id == structure.product.id)
    ).scalars().all()
    s.close()

    assert reserved_sum <= sum(on_hand, Decimal(0)), "reservations must never exceed on-hand"
    assert reserved_sum <= Decimal("100")
    # At least one caller reached a decision (ok or an explicit domain error).
    assert all(r is not None for r in results), results


# --------------------------------------------------------------------- S7
def test_s7_hu_load_move_split_merge_repack_conserve_quantity(db, structure):
    receipt(db, structure, 100, batch="L-7")
    db.commit()

    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()

    hu_a = hu_service.create_hu(
        db, code="HU-A", owner_id=structure.owner.id, hu_type="pallet",
        warehouse_id=structure.warehouse.id,
    )
    hu_b = hu_service.create_hu(
        db, code="HU-B", owner_id=structure.owner.id, hu_type="pallet",
        warehouse_id=structure.warehouse.id,
    )
    db.commit()

    total = inventory_service.total_on_hand(db, product_id=structure.product.id)

    # load 60 into HU-A
    hu_service.load(db, hu=hu_a, location_id=structure.loc_a.id,
                    identity_id=identity.id, qty=Decimal("60"), command_ref=ref("load"))
    db.commit()
    assert inventory_service.total_on_hand(db, product_id=structure.product.id) == total
    assert hu_service.content_total(db, hu_a) == Decimal("60")

    # move the whole HU (family) to loc_b — quantity unchanged
    hu_service.move(db, hu=hu_a, to_location_id=structure.loc_b.id, command_ref=ref("humv"))
    db.commit()
    assert hu_service.content_total(db, hu_a) == Decimal("60")
    assert inventory_service.total_on_hand(db, product_id=structure.product.id) == total

    loaded_identity = next(
        item["identity_id"] for item in hu_service.contents(db, hu_a)
    )
    # split 20 into HU-B
    hu_service.split(db, hu=hu_a, identity_id=loaded_identity, qty=Decimal("20"),
                     new_hu=hu_b, command_ref=ref("split"))
    db.commit()
    assert hu_service.content_total(db, hu_a) == Decimal("40")
    assert hu_service.content_total(db, hu_b) == Decimal("20")

    # merge HU-B back into HU-A
    hu_service.merge_hus(db, sources=[hu_b], target=hu_a, command_ref=ref("merge"))
    db.commit()
    assert hu_service.content_total(db, hu_a) == Decimal("60")
    assert hu_service.content_total(db, hu_b) == Decimal("0")

    # repack onto a carton
    carton = hu_service.create_hu(
        db, code="CTN-1", owner_id=structure.owner.id, hu_type="carton",
        warehouse_id=structure.warehouse.id,
    )
    db.commit()
    merged_identity = next(item["identity_id"] for item in hu_service.contents(db, hu_a))
    hu_service.repack(db, from_hu=hu_a, to_hu=carton, identity_id=merged_identity,
                      qty=Decimal("60"), command_ref=ref("repack"))
    db.commit()
    assert hu_service.content_total(db, carton) == Decimal("60")
    assert hu_service.content_total(db, hu_a) == Decimal("0")
    assert inventory_service.total_on_hand(db, product_id=structure.product.id) == total

    kinds = [r.kind for r in db.execute(
        select(HuRelation).where(
            (HuRelation.from_hu_id.in_([hu_a.id, hu_b.id, carton.id]))
            | (HuRelation.to_hu_id.in_([hu_a.id, hu_b.id, carton.id]))
        ).order_by(HuRelation.id)
    ).scalars()]
    assert {"load", "split", "merge", "repack"} <= set(kinds)


# --------------------------------------------------------------------- S8
def test_s8_hu_content_reconciles_with_ledger(db, structure):
    receipt(db, structure, 40, batch="L-8")
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()
    hu = hu_service.create_hu(
        db, code="HU-R", owner_id=structure.owner.id, warehouse_id=structure.warehouse.id
    )
    db.commit()
    hu_service.load(db, hu=hu, location_id=structure.loc_a.id, identity_id=identity.id,
                    qty=Decimal("40"), command_ref=ref("load"))
    db.commit()

    items = hu_service.contents(db, hu)
    ledger_sum = db.execute(
        select(StockLedger.qty_change).where(StockLedger.hu_id == hu.id)
    ).scalars().all()
    assert sum(items_qty(items), Decimal(0)) == sum(ledger_sum, Decimal(0))
    assert hu_service.reconcile_hus(db, warehouse_id=structure.warehouse.id) == []
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


# --------------------------------------------------------------------- S9
def test_s9_rebuild_dry_run_then_authorised_apply(db, structure):
    receipt(db, structure, 100)
    db.commit()
    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-9", source_line="1",
        product_id=structure.product.id, qty="30", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    # Corrupt reserved to simulate drift, then rebuild.
    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.reserved = Decimal("99")
    db.commit()

    dry = reservation_service.rebuild_reserved(db, mode="dry_run",
                                              warehouse_id=structure.warehouse.id)
    # §3: an apply may only reference a *persisted* dry run.
    reservation_service.record_run(db, dry, warehouse_id=structure.warehouse.id)
    db.commit()
    assert dry.mismatch_count == 1
    assert dry.keys_changed == 0
    assert dry.snapshot_digest, "dry run must return a snapshot digest"
    assert _reserved(db, structure) == Decimal("99"), "dry run must not write"

    # Apply without the reviewed run/digest is a caller error, not an abort.
    with pytest.raises(ValidationError, match="approved_run_id"):
        reservation_service.rebuild_reserved(
            db, mode="apply", warehouse_id=structure.warehouse.id,
            authorized_by="admin", reason="p0004.1 test",
        )
    db.rollback()
    assert _reserved(db, structure) == Decimal("99")

    # Omitting warehouse_id must not let a caller skip the advisory lock.
    with pytest.raises(ValidationError, match="warehouse_id"):
        reservation_service.rebuild_reserved(db, mode="dry_run", warehouse_id=None)
    db.rollback()

    # (a) A digest that does not match the persisted run is refused.
    mismatched = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="p0004.1 test",
        approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest="0" * 64,
    )
    db.commit()
    assert mismatched.outcome == "aborted"
    assert "persisted dry run" in (mismatched.aborted_reason or "")
    assert _reserved(db, structure) == Decimal("99"), "refused apply must not write"

    # (b) Genuine staleness: data changed after the reviewed dry run.
    balance.reserved = Decimal("55")
    db.commit()
    stale = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="p0004.1 test",
        approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert stale.outcome == "aborted" and "stale" in (stale.aborted_reason or "")
    assert _reserved(db, structure) == Decimal("55")
    balance.reserved = Decimal("99")
    db.commit()

    applied = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="p0004.1 test",
        approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert applied.outcome == "ok"
    assert applied.keys_changed == 1
    assert _reserved(db, structure) == Decimal("30")
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


def test_s9_rebuild_aborts_when_expected_exceeds_on_hand(db, structure):
    receipt(db, structure, 10)
    db.commit()
    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-9b", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    # Simulate corruption: on_hand drops below the reservation.
    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.on_hand = Decimal("5")
    db.commit()

    dry = reservation_service.rebuild_reserved(
        db, mode="dry_run", warehouse_id=structure.warehouse.id
    )
    reservation_service.record_run(db, dry, warehouse_id=structure.warehouse.id)
    db.commit()
    report = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="drill", approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert report.outcome == "aborted"
    assert "expected > on_hand" in (report.aborted_reason or "")


# --------------------------------------------------------------------- S10
def test_s10_new_ledger_rows_carry_identity_and_owner(db, structure):
    receipt(db, structure, 12, batch="L-10")
    db.commit()
    row = db.execute(select(StockLedger).order_by(StockLedger.id.desc())).scalars().first()
    assert row.identity_id is not None
    assert row.owner_id == structure.owner.id
    identity = db.get(InventoryIdentity, row.identity_id)
    assert identity.product_id == structure.product.id
    assert identity.quality_status == "AVAILABLE"


# --------------------------------------------------------------------- S11
def test_s11_capability_contracts_are_valid_and_discoverable(db, structure):
    registry = build_registry()
    assert len(registry.all()) >= 6

    manifest = registry.manifest()
    assert all("capability_id" in item and "input_schema" in item for item in manifest)

    read_only = registry.by_side_effect(SideEffect.READ)
    assert read_only, "at least one read-only capability must exist"

    # RP-01 W3 compat: the read surface now needs a verified, scoped context; the
    # assertions about discovery and permission enforcement are unchanged.
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"stock.read"},
            warehouse_ids={structure.warehouse.id},
            owner_ids={structure.owner.id},
        ),
        registry=registry,
    )
    discovered = client.discover(side_effect=SideEffect.READ)
    assert discovered

    # Permissions are enforced. An *admitted* capability is used so that the
    # permission check (not the W4-0 admission gate) is what refuses.
    with pytest.raises(ContractError, match="missing permissions"):
        client.invoke("CAP-OUT-002", {"order_id": 1, "command_ref": "cmd-perm-check-0001"})

    # Read-only surface refuses a write capability even with the permission.
    strict = CapabilityClient(db, granted={"masterdata.write"}, registry=registry)
    with pytest.raises(ContractError):
        strict.invoke_read_only("CAP-MD-008", {"warehouse_id": structure.warehouse.id,
                                               "code": "Z9", "name": "Zone", "kind": "bulk"})

    # HIGH_RISK must require confirmation.
    assert client.requires_confirmation("CAP-INV-016") is True

    # Input validation rejects bad payloads before any side effect.
    contract = registry.get("CAP-INV-014")
    with pytest.raises(ContractError):
        validate_input(contract, {"location_id": structure.loc_a.id})

    # A real read invocation returns the declared shape.
    result = client.invoke("CAP-MD-001", {"product_id": structure.product.id})
    assert "rows" in result


def test_s11_manifest_matches_help_docs(db):
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    registry = build_registry()
    for contract in registry.all():
        doc = root / "docs" / contract.documentation_ref
        assert doc.exists(), f"{contract.capability_id} help doc missing: {contract.documentation_ref}"
        text = doc.read_text(encoding="utf-8")
        assert contract.capability_id in text
        assert contract.contract_version in text


# ------------------------------------------------------------------ helpers
def _reserved(session: Session, structure) -> Decimal:
    rows = session.execute(
        select(StockBalance.reserved).where(
            StockBalance.product_id == structure.product.id
        )
    ).scalars().all()
    return sum(rows, Decimal(0))


def items_qty(items) -> list[Decimal]:
    return [Decimal(item["qty"]) for item in items]
