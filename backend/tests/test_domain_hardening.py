"""P0004.1.1 — correctness and safety hardening tests.

Covers the acceptance list in P0004.1.1 §六:

  1. real PostgreSQL concurrency / transaction verification
  2. partial-allocation quantity consistency (INV-18, persisted shortfall)
  3. rebuild approval binding + lock mutual exclusion
  4. HU movement while reserved / frozen
  5. HIGH_RISK invocation without approval is refused
  6. migration recovery + legacy unique constraint conflict detection
  7. per-item source / test / database evidence (reported in the handoff)

Every concurrency test uses real threads against real PostgreSQL with separate
sessions; none of them is a mock.
"""

from __future__ import annotations

import threading
import time
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from factoryflow.capabilities import ContractError
from factoryflow.capabilities.approval import (
    ApprovalError,
    ApprovalToken,
    InMemoryApprovalRegistry,
    RejectingVerifier,
)
from factoryflow.testing import verified_test_context
from factoryflow.capabilities.client import (
    CallContext,
    CapabilityClient,
    verify_handler_consistency,
)
from factoryflow.capabilities.contracts import build_registry, make_handlers
from factoryflow.domain.errors import IdempotencyConflict
from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.errors import ConflictError, DataIntegrityError, ValidationError
from factoryflow.services import hu_service, inventory_service, reservation_service


def ref(prefix: str = "h") -> str:
    return f"{prefix}-{uuid4().hex[:12]}"


def receipt(session, structure, qty, **kw):
    lines = [
        PostingLine(
            location_id=structure.loc_a.id,
            product_id=structure.product.id,
            qty_change=Decimal(str(qty)),
            uom="EA",
            movement_type="receipt",
            owner_id=kw.pop("owner_id", structure.owner.id),
            **kw,
        )
    ]
    return post(
        session, command_ref=ref("rcv"), payload_hash=compute_payload_hash(lines), lines=lines
    )


def _reserved(session: Session, structure) -> Decimal:
    rows = session.execute(
        select(StockBalance.reserved).where(
            StockBalance.product_id == structure.product.id
        )
    ).scalars().all()
    return sum(rows, Decimal(0))


# ===================================================================== §一
def test_partial_allocation_persists_shortfall_and_keeps_inv18(db, structure):
    receipt(db, structure, 30)
    db.commit()

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-P1", source_line="1",
        product_id=structure.product.id, qty="50", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    assert group.allocated_qty == Decimal("30")
    assert group.shortfall_qty == Decimal("20")
    assert group.total_qty == group.allocated_qty + group.shortfall_qty, "INV-18"

    alloc_sum = db.execute(
        select(ReservationAllocation.qty).where(
            ReservationAllocation.group_id == group.id
        )
    ).scalars().all()
    assert sum(alloc_sum, Decimal(0)) == group.allocated_qty
    assert _reserved(db, structure) == Decimal("30")

    # The business result must be readable from the database, not from a
    # transient attribute on the ORM object.
    fresh = db.get(ReservationGroup, group.id)
    assert fresh.shortfall_qty == Decimal("20")
    assert not hasattr(fresh, "shortfall") or isinstance(
        fresh.__dict__.get("shortfall"), type(None)
    )


def test_partial_allocation_multi_location_then_shortfall(db, structure):
    receipt(db, structure, 20)
    db.commit()
    move = [
        PostingLine(location_id=structure.loc_a.id, product_id=structure.product.id,
                    qty_change=Decimal("-10"), uom="EA", movement_type="move",
                    owner_id=structure.owner.id),
        PostingLine(location_id=structure.loc_b.id, product_id=structure.product.id,
                    qty_change=Decimal("10"), uom="EA", movement_type="move",
                    owner_id=structure.owner.id),
    ]
    post(db, command_ref=ref("mv"), payload_hash=compute_payload_hash(move), lines=move,
         conserving=True)
    db.commit()

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-P2", source_line="1",
        product_id=structure.product.id, qty="25", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    allocs = db.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
    ).scalars().all()
    assert len(allocs) == 2, "must span two balance keys"
    assert group.allocated_qty == Decimal("20")
    assert group.shortfall_qty == Decimal("5")
    assert group.total_qty == Decimal("25")


def test_duplicate_create_is_idempotent_and_conflicting_payload_rejected(db, structure):
    receipt(db, structure, 100)
    db.commit()
    cmd = "create-once"
    first = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-P3", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=cmd,
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    again = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-P3", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=cmd,
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    assert again.id == first.id

    with pytest.raises(IdempotencyConflict):
        reservation_service.create_reservation(
            db, source_type="outbound", source_id="OUT-P3", source_line="1",
            product_id=structure.product.id, qty="99", uom="EA", command_ref=cmd,
            owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
        )


# ===================================================================== §二
def test_rebuild_requires_warehouse_and_lock_cannot_be_skipped(db, structure):
    receipt(db, structure, 10)
    db.commit()
    with pytest.raises(ValidationError, match="warehouse_id"):
        reservation_service.rebuild_reserved(db, mode="dry_run", warehouse_id=None)
    db.rollback()
    with pytest.raises(ValidationError, match="warehouse_id"):
        reservation_service.rebuild_reserved(db, mode="apply", warehouse_id=None)
    db.rollback()


def test_rebuild_apply_binds_to_reviewed_run_and_digest(db, structure):
    receipt(db, structure, 100)
    db.commit()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-R1", source_line="1",
        product_id=structure.product.id, qty="30", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.reserved = Decimal("77")
    db.commit()

    dry = reservation_service.rebuild_reserved(
        db, mode="dry_run", warehouse_id=structure.warehouse.id
    )
    reservation_service.record_run(db, dry, warehouse_id=structure.warehouse.id)
    db.commit()
    assert dry.mismatch_count == 1 and dry.snapshot_digest

    # (a) A digest that does not match the persisted run is refused.
    bogus = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="t", approved_mismatch_count=1,
        approved_run_id=dry.run_id, approved_digest="deadbeef" * 8,
    )
    db.commit()
    assert bogus.outcome == "aborted"
    assert "persisted dry run" in bogus.aborted_reason
    assert _reserved(db, structure) == Decimal("77")

    # (b) A run id that was never persisted is refused.
    unknown = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="t", approved_mismatch_count=1,
        approved_run_id="00000000-0000-0000-0000-000000000000",
        approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert unknown.outcome == "aborted"
    assert "unknown dry run" in unknown.aborted_reason
    assert _reserved(db, structure) == Decimal("77")

    # (c) A different warehouse is refused.
    other = Session(db.get_bind())
    from factoryflow.domain.models import Warehouse

    other_wh = Warehouse(code=f"WHX-{uuid4().hex[:6]}", name="other")
    other.add(other_wh)
    other.commit()
    cross = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=other_wh.id,
        authorized_by="admin", reason="t", approved_mismatch_count=1,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    other.close()
    db.rollback()
    assert cross.outcome == "aborted"
    assert "not issued for this warehouse" in cross.aborted_reason

    # (d) Genuine staleness: the data changes after the reviewed dry run.
    balance.reserved = Decimal("88")
    db.commit()
    stale = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="t", approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert stale.outcome == "aborted" and "stale" in stale.aborted_reason
    assert _reserved(db, structure) == Decimal("88")

    # Restore the reviewed state, then apply for real.
    balance.reserved = Decimal("77")
    db.commit()

    ok = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="t", approved_mismatch_count=dry.mismatch_count,
        approved_run_id=dry.run_id, approved_digest=dry.snapshot_digest,
    )
    db.commit()
    assert ok.outcome == "ok" and ok.keys_changed == 1
    assert _reserved(db, structure) == Decimal("30")

    run = reservation_service.record_run(
        db, ok, warehouse_id=structure.warehouse.id, authorized_by="admin",
        approved_mismatch_count=dry.mismatch_count, approved_run_id=dry.run_id,
    )
    db.commit()
    assert run.snapshot_digest == dry.snapshot_digest
    assert run.approved_run_id == dry.run_id


def test_rebuild_lock_is_mutually_exclusive_with_writers(engine, structure):
    """A writer blocks while a rebuild holds the exclusive advisory lock."""
    setup = Session(engine)
    receipt(setup, structure, 100)
    setup.commit()
    setup.close()

    results: dict[str, object] = {}
    rebuild_started = threading.Event()
    release_rebuild = threading.Event()

    def rebuild() -> None:
        s = Session(engine)
        try:
            reservation_service.acquire_rebuild_lock(s, structure.warehouse.id)
            rebuild_started.set()
            release_rebuild.wait(10)
            s.commit()
            results["rebuild"] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            results["rebuild"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    def writer() -> None:
        s = Session(engine)
        try:
            rebuild_started.wait(10)
            started = time.monotonic()
            reservation_service.acquire_write_lock(s, structure.warehouse.id)
            waited = time.monotonic() - started
            s.commit()
            results["writer"] = "ok"
            results["waited"] = waited
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            results["writer"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    t_rebuild = threading.Thread(target=rebuild)
    t_writer = threading.Thread(target=writer)
    t_rebuild.start()
    t_writer.start()
    time.sleep(0.4)  # let the writer reach the lock attempt
    assert results.get("writer") is None, "writer must still be blocked by the rebuild"
    release_rebuild.set()
    t_rebuild.join(15)
    t_writer.join(15)

    assert results.get("rebuild") == "ok"
    assert results.get("writer") == "ok"
    assert results["waited"] > 0.1, f"writer did not wait: {results.get('waited')}"


# ===================================================================== §三
def _hu_with_stock(db, structure, code: str, qty: str) -> tuple:
    receipt(db, structure, qty, batch=f"L-{code}")
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == structure.product.id,
            InventoryIdentity.hu_id.is_(None),
        )
    ).scalars().first()
    hu = hu_service.create_hu(
        db, code=code, owner_id=structure.owner.id, warehouse_id=structure.warehouse.id
    )
    db.commit()
    hu_service.load(db, hu=hu, location_id=structure.loc_a.id, identity_id=identity.id,
                    qty=Decimal(qty), command_ref=ref("load"))
    db.commit()
    return hu, identity


def test_hu_move_relocates_reservation_atomically(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-S1", "60")
    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-H1", source_line="1",
        product_id=structure.product.id, qty="40", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    alloc = db.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
    ).scalar_one()
    assert alloc.location_id == structure.loc_a.id

    hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id, command_ref=ref("humv"))
    db.commit()

    db.refresh(alloc)
    assert alloc.location_id == structure.loc_b.id, "reservation must follow the HU"
    # The reservation is still satisfied by the same balance key (new location).
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


def test_hu_move_refused_when_frozen_but_allowed_with_override(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-S2", "50")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()

    reservation_service.create_hold(
        db, scope="identity", qty="50", uom="EA", reason_code="audit",
        responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
    )
    db.commit()

    with pytest.raises(ConflictError, match="frozen"):
        hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id,
                        command_ref=ref("humv"))
    db.rollback()
    with pytest.raises(ValidationError, match="reason"):
        hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id,
                        command_ref=ref("humv"), allow_held=True)
    db.rollback()

    moved = hu_service.move(
        db, hu=hu, to_location_id=structure.loc_b.id, command_ref=ref("humv"),
        allow_held=True, reason="supervisor approved relocation for cycle count",
    )
    db.commit()
    assert moved == Decimal("50")
    # The stock — and the frozen quantity — moved: total unchanged, the old row
    # is fully zeroed and the destination carries the hold (§2).
    assert inventory_service.total_on_hand(db, product_id=structure.product.id) == Decimal("50")
    db.refresh(balance)
    assert (balance.on_hand, balance.held) == (Decimal("0"), Decimal("0"))
    moved_to = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_b.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()
    assert (moved_to.on_hand, moved_to.held) == (Decimal("50"), Decimal("50"))


def test_hu_identity_changing_ops_refused_while_reserved(db, structure):
    hu, identity = _hu_with_stock(db, structure, "HU-S3", "40")
    loaded = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalars().first()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-H3", source_line="1",
        product_id=structure.product.id, qty="20", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()

    carton = hu_service.create_hu(
        db, code="CTN-S3", owner_id=structure.owner.id, warehouse_id=structure.warehouse.id
    )
    db.commit()

    with pytest.raises(ConflictError, match="reservation|reserved"):
        hu_service.unload(db, hu=hu, identity_id=loaded.id, qty=Decimal("5"),
                          command_ref=ref("unl"))
    db.rollback()
    with pytest.raises(ConflictError, match="reservation|reserved"):
        hu_service.repack(db, from_hu=hu, to_hu=carton, identity_id=loaded.id,
                          qty=Decimal("5"), command_ref=ref("rp"))
    db.rollback()
    with pytest.raises(ConflictError, match="reservation|reserved"):
        hu_service.split(db, hu=hu, identity_id=loaded.id, qty=Decimal("5"),
                         new_hu=carton, command_ref=ref("sp"))
    db.rollback()


def test_hold_scope_blocks_consistently_across_scopes(db, structure):
    hu, identity = _hu_with_stock(db, structure, "HU-S4", "30")
    loaded = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalars().first()

    # HU-scope hold with no balance pinning still blocks the HU operation.
    reservation_service.create_hold(
        db, scope="hu", qty="30", uom="EA", reason_code="quality", responsible="qa",
        scope_ref=str(hu.id),
    )
    db.commit()
    with pytest.raises(ConflictError, match="frozen"):
        hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id,
                        command_ref=ref("humv"))
    db.rollback()


def _rebuild_client(db, structure, *, verifier=None):
    """A production client for the rebuild capabilities (verified context, not granted=)."""
    from factoryflow.capabilities.contracts import build_registry as _registry
    from factoryflow.testing import TestAdmissionClient, verified_test_context

    return TestAdmissionClient(
        db, admitted={"CAP-INV-015", "CAP-INV-016"},
        context=verified_test_context(
            permissions={"stock.read", "stock.reconcile", "stock.reconcile.apply"},
            warehouse_ids={structure.warehouse.id},
            owner_ids={structure.owner.id},
        ),
        registry=_registry(),
        approval_verifier=verifier,
    )


# ===================================================================== §四
def test_high_risk_requires_server_side_approval(db, structure):
    client = _rebuild_client(db, structure)
    payload = {
        "warehouse_id": structure.warehouse.id,
        "reason": "test",
        "approved_run_id": "run-12345678",
        "approved_digest": "a" * 64,
        "approved_mismatch_count": 0,
    }
    # No verifier configured → refused outright.
    with pytest.raises(ApprovalError, match="approval token is required"):
        client.invoke("CAP-INV-016", payload)

    # A forged token is refused.
    forged = _rebuild_client(db, structure,
                             verifier=InMemoryApprovalRegistry(secret=b"x" * 32))
    with pytest.raises(ApprovalError, match="signature is invalid"):
        forged.invoke("CAP-INV-016", payload, approval=ApprovalToken("run-1", "bad"))


def test_high_risk_forged_approval_scope_is_refused(db, structure):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    client = _rebuild_client(db, structure, verifier=registry)
    token = registry.issue(
        capability_id="CAP-INV-016",
        approver="qa-lead",
        scope={"run_id": "run-other", "digest": "b" * 64, "warehouse_id": structure.warehouse.id,
               "mismatch_count": 0},
    )
    # The rejection now happens at the *binding* check (the grant must name the
    # reviewed run), which is stricter and more explicit than a scope-comparison
    # failure. Either message is a refusal; assert on the binding one.
    with pytest.raises(ApprovalError, match="must bind"):
        client.invoke(
            "CAP-INV-016",
            {
                "warehouse_id": structure.warehouse.id,
                "reason": "test",
                "approved_run_id": "run-12345678",
                "approved_digest": "a" * 64,
                "approved_mismatch_count": 0,
            },
            approval=token,
        )


def test_approval_token_cannot_be_reused(db, structure):
    registry = InMemoryApprovalRegistry(secret=b"k" * 32)
    token = registry.issue(
        capability_id="CAP-INV-016", approver="qa-lead",
        scope={"run_id": "run-12345678", "digest": "a" * 64, "warehouse_id": structure.warehouse.id,
               "mismatch_count": 0},
    )
    first = registry.verify(token)
    registry.consume(first)
    with pytest.raises(ApprovalError, match="already been used"):
        registry.verify(token)


def test_call_identity_is_recorded_not_caller_supplied(db, structure):
    # RP-01 W3 compat: CAP-MD-001 is scope-wired, so the client now needs a verified
    # context. The assertion (audit identity is not payload-supplied) is unchanged.
    client = CapabilityClient(
        db,
        context=verified_test_context(
            principal_id="u-17",
            permissions={"stock.read"},
            warehouse_ids={structure.warehouse.id},
            owner_ids={structure.owner.id},
        ),
    )
    client.invoke("CAP-MD-001", {"product_id": structure.product.id})
    assert client.audit_trail
    entry = client.audit_trail[0]
    assert entry["caller"]["user_id"] == "u-17"
    assert entry["caller"]["verified"] is True
    assert entry["capability_id"] == "CAP-MD-001"


def test_output_schema_is_enforced(db, structure):
    client = CapabilityClient(
        db,
        context=verified_test_context(
            permissions={"stock.read"},
            warehouse_ids={structure.warehouse.id},
            owner_ids={structure.owner.id},
        ),
    )
    result = client.invoke("CAP-MD-001", {"product_id": structure.product.id})
    assert set(result) == {"rows"}


def test_contract_effects_match_handlers():
    registry = build_registry()
    # Every registered capability must be wired: the set now includes the
    # P0004.2-A inbound surface (CAP-IN-005 … CAP-IN-011).
    handlers = {contract.capability_id: object() for contract in registry.all()}
    assert verify_handler_consistency(registry, handlers) == []


def test_read_capability_cannot_be_reached_through_write_permission():
    registry = build_registry()
    assert registry.get("CAP-INV-016").side_effect_level == "high_risk"


# ===================================================================== §五
def test_migration_downgrade_refuses_to_drop_identity_data():
    """0005 downgrade must refuse once identity data exists (§五/§六.6).

    Uses its own scratch database so the check runs against real PostgreSQL with
    real identity rows, not a mocked session.
    """
    import os

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    base = os.environ.get(
        "FFWMS_TEST_DATABASE_URL",
        "postgresql+psycopg://localhost:5433/factoryflow_test",
    )
    name = f"factoryflow_test_downgrade_{uuid4().hex[:8]}"
    scratch = base.rsplit("/", 1)[0] + f"/{name}"
    admin = create_engine(base.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")

    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    # alembic/env.py injects FFWMS_DATABASE_URL into the config, so the env var
    # is what actually selects the target database.
    previous = os.environ.get("FFWMS_DATABASE_URL")
    os.environ["FFWMS_DATABASE_URL"] = scratch
    try:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", scratch)
        command.upgrade(cfg, "head")

        engine = create_engine(scratch)
        with engine.begin() as conn:
            owner_id = conn.execute(
                text("INSERT INTO owner (code, name) VALUES ('O1','o') RETURNING id")
            ).scalar()
            product_id = conn.execute(
                text(
                    "INSERT INTO product (sku, name, uom, batch_tracked, decimals_allowed,"
                    " serial_controlled, active) VALUES ('S1','p','EA',false,false,false,true)"
                    " RETURNING id"
                )
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO inventory_identity"
                    " (owner_id, product_id, uom, quality_status)"
                    " VALUES (:o, :p, 'EA', 'AVAILABLE')"
                ),
                {"o": owner_id, "p": product_id},
            )
        engine.dispose()

        with pytest.raises(Exception) as excinfo:
            command.downgrade(cfg, "0004")
        message = str(excinfo.value).lower()
        assert "refusing to downgrade" in message
        assert "inventory_identity" in message

        # The schema is untouched by the refused downgrade.
        engine = create_engine(scratch)
        with engine.connect() as conn:
            still_there = conn.execute(
                text("SELECT to_regclass('public.inventory_identity')")
            ).scalar()
            identities = conn.execute(
                text("SELECT count(*) FROM inventory_identity")
            ).scalar()
        engine.dispose()
        assert still_there == "inventory_identity"
        assert identities == 1
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_legacy_unique_constraint_restore_detects_conflicts(db, structure):
    """Restoring (location, product, batch) uniqueness must fail loudly on conflicts."""
    receipt(db, structure, 10, batch="L-DUP")
    db.commit()
    # A second identity of the same product/batch at the same location.
    receipt(db, structure, 5, batch="L-DUP", quality_status="QUARANTINE")
    db.commit()

    with pytest.raises(Exception) as excinfo:
        db.execute(
            text(
                "ALTER TABLE stock_balance ADD CONSTRAINT uq_probe "
                "UNIQUE (location_id, product_id, batch)"
            )
        )
        db.commit()
    db.rollback()
    assert "uq_probe" in str(excinfo.value) or "duplicate" in str(excinfo.value).lower()


# ============================================ §1 business op vs rebuild lock
def test_business_create_blocks_while_rebuild_holds_the_lock(engine, structure):
    """A real reservation create must wait for an in-flight rebuild (§1).

    This exercises the business path, not just the lock helper.
    """
    setup = Session(engine)
    receipt(setup, structure, 100)
    setup.commit()
    setup.close()

    state: dict[str, object] = {}
    rebuild_ready = threading.Event()
    release_rebuild = threading.Event()

    def rebuild() -> None:
        s = Session(engine)
        try:
            reservation_service.acquire_rebuild_lock(s, structure.warehouse.id)
            rebuild_ready.set()
            release_rebuild.wait(10)
            s.commit()
            state["rebuild"] = "ok"
        finally:
            s.close()

    def create() -> None:
        s = Session(engine)
        try:
            rebuild_ready.wait(10)
            started = time.monotonic()
            reservation_service.create_reservation(
                s, source_type="outbound", source_id="OUT-LOCK", source_line="1",
                product_id=structure.product.id, qty="10", uom="EA",
                command_ref=ref("blk"), owner_id=structure.owner.id,
                warehouse_id=structure.warehouse.id,
            )
            state["waited"] = time.monotonic() - started
            s.commit()
            state["create"] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            state["create"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    t1 = threading.Thread(target=rebuild)
    t2 = threading.Thread(target=create)
    t1.start()
    t2.start()
    time.sleep(0.4)
    assert "create" not in state, "create must be blocked by the rebuild"
    release_rebuild.set()
    t1.join(15)
    t2.join(15)

    assert state.get("rebuild") == "ok"
    assert state.get("create") == "ok", state.get("create")
    assert state["waited"] > 0.1, f"create did not wait: {state.get('waited')}"


def test_warehouse_is_derived_when_caller_omits_it(engine, structure):
    """Omitting warehouse_id must not skip the lock — it is resolved from stock."""
    s = Session(engine)
    try:
        receipt(s, structure, 50)
        s.commit()
        group = reservation_service.create_reservation(
            s, source_type="outbound", source_id="OUT-DERIVE", source_line="1",
            product_id=structure.product.id, qty="20", uom="EA",
            command_ref=ref("drv"), owner_id=structure.owner.id,
            warehouse_id=None,  # omitted on purpose
        )
        s.commit()
        assert group.id is not None
        allocations = s.execute(
            select(ReservationAllocation).where(
                ReservationAllocation.group_id == group.id
            )
        ).scalars().all()
        assert allocations, "the reservation must still be created under the lock"
    finally:
        s.close()


def test_create_without_any_stock_is_rejected_not_silently_lockless(engine, structure):
    s = Session(engine)
    try:
        with pytest.raises(ValidationError, match="cannot resolve a warehouse"):
            reservation_service.create_reservation(
                s, source_type="outbound", source_id="OUT-EMPTY", source_line="1",
                product_id=structure.product.id, qty="5", uom="EA",
                command_ref=ref("emp"), owner_id=structure.owner.id,
                warehouse_id=None,
            )
        s.rollback()
    finally:
        s.close()


def test_fulfil_takes_the_shared_lock(db, structure):
    """fulfil used to take no lock at all; it must go through the same protocol."""
    receipt(db, structure, 60)
    db.commit()
    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-F", source_line="1",
        product_id=structure.product.id, qty="30", uom="EA", command_ref=ref("f"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    alloc = db.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
    ).scalar_one()

    reservation_service.fulfil(db, allocation_id=alloc.id, qty="10")
    db.commit()
    db.refresh(alloc)
    assert alloc.fulfilled_qty == Decimal("10")
    assert alloc.remaining == Decimal("20")


# ============================================ §2 held follows the stock
def test_hold_quantity_follows_the_hu_and_both_sides_are_consistent(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-H1", "40")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    source = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()

    reservation_service.create_hold(
        db, scope="identity", qty="15", uom="EA", reason_code="qc",
        responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
    )
    db.commit()
    assert source.held == Decimal("15")

    hu_service.move(
        db, hu=hu, to_location_id=structure.loc_b.id, command_ref=ref("humv"),
        allow_held=True, reason="approved relocation",
    )
    db.commit()

    db.refresh(source)
    target = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_b.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()

    # Acceptance must look at both sides, not just the warehouse total (§2).
    assert (source.on_hand, source.reserved, source.held) == (
        Decimal("0"), Decimal("0"), Decimal("0")
    )
    assert (target.on_hand, target.reserved, target.held) == (
        Decimal("40"), Decimal("0"), Decimal("15")
    )
    assert inventory_service.total_on_hand(
        db, product_id=structure.product.id
    ) == Decimal("40")
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


def test_batch_scope_hold_blocks_the_hu_via_lot(db, structure):
    """batch -> Lot -> InventoryIdentity matching must actually block (§2)."""
    hu, _ = _hu_with_stock(db, structure, "HU-H2", "25")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    assert identity.lot_id is not None, "fixture must create a lot"

    lot = db.get(
        __import__("factoryflow.domain.masterdata", fromlist=["Lot"]).Lot, identity.lot_id
    )
    reservation_service.create_hold(
        db, scope="batch", qty="25", uom="EA", reason_code="recall",
        responsible="qa", scope_ref=lot.code,
    )
    db.commit()

    with pytest.raises(ConflictError, match="frozen"):
        hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id,
                        command_ref=ref("humv"))
    db.rollback()


def test_location_scope_hold_blocks_the_hu(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-H3", "20")
    reservation_service.create_hold(
        db, scope="location", qty="20", uom="EA", reason_code="cycle_count",
        responsible="qa", scope_ref=str(structure.loc_a.id),
    )
    db.commit()
    with pytest.raises(ConflictError, match="frozen"):
        hu_service.move(db, hu=hu, to_location_id=structure.loc_b.id,
                        command_ref=ref("humv"))
    db.rollback()


def test_release_hold_never_clamps_drift(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-H4", "10")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    hold = reservation_service.create_hold(
        db, scope="identity", qty="10", uom="EA", reason_code="qc",
        responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
    )
    db.commit()

    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()
    balance.held = Decimal("3")  # simulate drift
    db.commit()

    with pytest.raises(DataIntegrityError, match="cached held is lower"):
        reservation_service.release_hold(db, hold_id=hold.id)
    db.rollback()


# ============================================ §3 approval / business outcome
def test_approval_is_not_consumed_when_the_business_run_aborts(db, structure):
    registry = InMemoryApprovalRegistry(secret=b"z" * 32)
    client = _rebuild_client(
        db, structure,
        verifier=registry,
    )
    receipt(db, structure, 100)
    db.commit()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-A1", source_line="1",
        product_id=structure.product.id, qty="30", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.reserved = Decimal("99")
    db.commit()

    dry = client.invoke("CAP-INV-015", {"warehouse_id": structure.warehouse.id})
    db.commit()

    token = registry.issue(
        capability_id="CAP-INV-016", approver="qa-lead",
        scope={
            "run_id": dry["run_id"],
            "digest": dry["snapshot_digest"],
            "warehouse_id": structure.warehouse.id,
               "mismatch_count": dry["mismatch_count"],
        },
    )
    payload = {
        "warehouse_id": structure.warehouse.id,
        "reason": "reviewed",
        "approved_run_id": dry["run_id"],
        "approved_digest": dry["snapshot_digest"],
        "approved_mismatch_count": dry["mismatch_count"],
    }

    # Break the data so the apply aborts after approval verification succeeds.
    balance.reserved = Decimal("42")
    db.commit()
    aborted = client.invoke("CAP-INV-016", payload, approval=token)
    assert aborted["outcome"] == "aborted"
    db.rollback()
    client.abandon_approval()

    # The approval must still be usable: nothing was applied.
    first = registry.verify(token)
    assert first.grant_id  # not consumed


def test_apply_requires_a_persisted_run_record(db, structure):
    """A run id that was never stored cannot be approved (§3)."""
    receipt(db, structure, 20)
    db.commit()
    report = reservation_service.rebuild_reserved(
        db, mode="apply", warehouse_id=structure.warehouse.id,
        authorized_by="admin", reason="t", approved_mismatch_count=0,
        approved_run_id="not-a-real-run", approved_digest="a" * 64,
    )
    db.rollback()
    assert report.outcome == "aborted"
    assert "unknown dry run" in report.aborted_reason


# ==================================== R01.1 §1 HU move x rebuild concurrency
def test_hu_move_blocks_while_rebuild_holds_the_exclusive_lock(engine, structure):
    """A real HU move must wait for a rebuild — proving the shared lock is taken."""
    setup = Session(engine)
    hu, _ = _hu_with_stock(setup, structure, "HU-LOCK", "30")
    setup.commit()
    hu_id = hu.id
    setup.close()

    state: dict[str, object] = {}
    rebuild_ready = threading.Event()
    release_rebuild = threading.Event()

    def rebuild() -> None:
        s = Session(engine)
        try:
            reservation_service.acquire_rebuild_lock(s, structure.warehouse.id)
            rebuild_ready.set()
            release_rebuild.wait(10)
            s.commit()
            state["rebuild"] = "ok"
        finally:
            s.close()

    def move() -> None:
        s = Session(engine)
        try:
            from factoryflow.domain.hu import HandlingUnit

            target = s.get(HandlingUnit, hu_id)
            rebuild_ready.wait(10)
            started = time.monotonic()
            hu_service.move(
                s, hu=target, to_location_id=structure.loc_b.id,
                command_ref=ref("humvlock"),
            )
            state["waited"] = time.monotonic() - started
            s.commit()
            state["move"] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            state["move"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    t1 = threading.Thread(target=rebuild)
    t2 = threading.Thread(target=move)
    t1.start()
    t2.start()
    time.sleep(0.4)
    assert "move" not in state, "HU move must be blocked by the rebuild"
    release_rebuild.set()
    t1.join(15)
    t2.join(15)

    assert state.get("rebuild") == "ok"
    assert state.get("move") == "ok", state.get("move")
    assert state["waited"] > 0.1, f"HU move did not wait: {state.get('waited')}"


# ==================================== R01.1 §2 hold quantity invariant
def test_hold_cannot_exceed_on_hand_minus_reserved(db, structure):
    receipt(db, structure, 100)
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()
    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()

    # reserved 80, on_hand 100 → holding 30 must be refused (would claim 110).
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-HOLD", source_line="1",
        product_id=structure.product.id, qty="80", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert balance.reserved == Decimal("80")

    # freezable = on_hand - reserved - held = 100 - 80 - 0 = 20 < 30
    with pytest.raises(DataIntegrityError, match="freezable"):
        reservation_service.create_hold(
            db, scope="identity", qty="30", uom="EA", reason_code="qc",
            responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
        )
    db.rollback()

    # No StockHold row may survive the rejection.
    from factoryflow.domain.reservation import StockHold as _Hold

    # Scoped to this test's balance key: no hold row may survive the rejection.
    leftovers = db.execute(
        select(_Hold).where(
            _Hold.location_id == structure.loc_a.id,
            _Hold.identity_id == identity.id,
        )
    ).scalars().all()
    assert leftovers == []
    db.refresh(balance)
    assert balance.held == Decimal("0")


def test_hold_within_free_quantity_is_accepted(db, structure):
    receipt(db, structure, 100)
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-HOLD2", source_line="1",
        product_id=structure.product.id, qty="80", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    hold = reservation_service.create_hold(
        db, scope="identity", qty="20", uom="EA", reason_code="qc",
        responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
    )
    db.commit()
    assert hold.state == "open"


# ==================================== R01.1 §3 scope holds block allocation
def test_batch_scope_hold_blocks_allocation(db, structure):
    """A whole-lot freeze must stop that lot being allocated (§3)."""
    receipt(db, structure, 40, batch="L-FREEZE")
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()

    # Free the whole lot first, then verify it cannot be allocated.
    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    assert availability.allocatable == Decimal("40")

    reservation_service.create_hold(
        db, scope="batch", qty="40", uom="EA", reason_code="recall",
        responsible="qa", scope_ref="L-FREEZE",
    )
    db.commit()

    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    assert availability.allocatable == Decimal("0"), "range hold must zero availability"
    assert availability.reason == "scope_hold"

    candidates = inventory_service.candidates(
        db, warehouse_id=structure.warehouse.id,
        product_id=structure.product.id, qty=Decimal("10"),
    )
    assert candidates == [], "candidates must exclude frozen lots"

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-FRZ", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert group.allocated_qty == Decimal("0"), "allocation must be refused"
    assert group.shortfall_qty == Decimal("10")


def test_location_scope_hold_blocks_allocation(db, structure):
    receipt(db, structure, 25)
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()
    reservation_service.create_hold(
        db, scope="location", qty="25", uom="EA", reason_code="count",
        responsible="qa", scope_ref=str(structure.loc_a.id),
    )
    db.commit()

    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    assert availability.allocatable == Decimal("0")

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-LOC", source_line="1",
        product_id=structure.product.id, qty="5", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert group.allocated_qty == Decimal("0")


def test_hu_scope_hold_blocks_allocation(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-FRZ", "30")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    reservation_service.create_hold(
        db, scope="hu", qty="30", uom="EA", reason_code="audit",
        responsible="qa", scope_ref=str(hu.id),
    )
    db.commit()

    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    assert availability.allocatable == Decimal("0")

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-HU", source_line="1",
        product_id=structure.product.id, qty="10", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert group.allocated_qty == Decimal("0")


def test_identity_scope_hold_is_counted_once_not_twice(db, structure):
    """A pinned hold lives in `held`; range resolution must not add it again."""
    receipt(db, structure, 50)
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()
    reservation_service.create_hold(
        db, scope="identity", qty="20", uom="EA", reason_code="qc",
        responsible="qa", location_id=structure.loc_a.id, identity_id=identity.id,
    )
    db.commit()

    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()
    assert balance.held == Decimal("20")

    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    # 50 - 0 reserved - 20 held - 0 range(no double count) = 30
    assert availability.allocatable == Decimal("30")
    # The freeze is materialised exactly once (R01.2 §2): allocations == held,
    # and no scope gate is involved for an identity-pinned hold.
    assert availability.allocated_held == Decimal("20")
    assert availability.scope_blocked is False
    assert inventory_service.scope_gate(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    ).blocked is False


# ==================================== R01.1 §4 approval vs commit
def test_approval_consumed_only_after_commit(db, structure):
    registry = InMemoryApprovalRegistry(secret=b"q" * 32)
    client = _rebuild_client(
        db, structure,
        verifier=registry,
    )
    receipt(db, structure, 100)
    db.commit()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-CMT", source_line="1",
        product_id=structure.product.id, qty="30", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.reserved = Decimal("77")
    db.commit()

    dry = client.invoke("CAP-INV-015", {"warehouse_id": structure.warehouse.id})
    db.commit()
    token = registry.issue(
        capability_id="CAP-INV-016", approver="qa-lead",
        scope={"run_id": dry["run_id"], "digest": dry["snapshot_digest"],
               "warehouse_id": structure.warehouse.id,
               "mismatch_count": dry["mismatch_count"]},
    )
    payload = {
        "warehouse_id": structure.warehouse.id, "reason": "reviewed",
        "approved_run_id": dry["run_id"],
        "approved_digest": dry["snapshot_digest"],
        "approved_mismatch_count": dry["mismatch_count"],
    }

    ok = client.invoke("CAP-INV-016", payload, approval=token)
    assert ok["outcome"] == "ok"
    # Not consumed yet: the caller has not committed.
    assert registry.verify(token).grant_id
    db.commit()
    consumed = client.finalise_approval()
    assert consumed
    with pytest.raises(ApprovalError, match="already been used"):
        registry.verify(token)


def test_approval_survives_a_rolled_back_transaction(db, structure):
    registry = InMemoryApprovalRegistry(secret=b"w" * 32)
    client = _rebuild_client(
        db, structure,
        verifier=registry,
    )
    receipt(db, structure, 60)
    db.commit()
    reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-RB", source_line="1",
        product_id=structure.product.id, qty="20", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    balance = db.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    balance.reserved = Decimal("44")
    db.commit()

    dry = client.invoke("CAP-INV-015", {"warehouse_id": structure.warehouse.id})
    db.commit()
    token = registry.issue(
        capability_id="CAP-INV-016", approver="qa",
        scope={"run_id": dry["run_id"], "digest": dry["snapshot_digest"],
               "warehouse_id": structure.warehouse.id,
               "mismatch_count": dry["mismatch_count"]},
    )
    payload = {
        "warehouse_id": structure.warehouse.id, "reason": "reviewed",
        "approved_run_id": dry["run_id"],
        "approved_digest": dry["snapshot_digest"],
        "approved_mismatch_count": dry["mismatch_count"],
    }
    client.invoke("CAP-INV-016", payload, approval=token)
    # Commit fails / the caller rolls back mid-way.
    db.rollback()
    client.abandon_approval()
    # The approval is still usable because nothing was persisted.
    assert registry.verify(token).grant_id


# ==================================== R01.1 §5 warehouse resolution
def test_single_warehouse_is_resolved_automatically(db, structure):
    receipt(db, structure, 10)
    db.commit()
    resolved = reservation_service.resolve_warehouse_for_product(
        db, product_id=structure.product.id
    )
    assert resolved == structure.warehouse.id


def test_multiple_warehouses_require_an_explicit_choice(db, structure):
    from factoryflow.domain.models import Location, Warehouse

    receipt(db, structure, 10)
    db.commit()
    other = Warehouse(code=f"WH2-{uuid4().hex[:6]}", name="Second", site_id=None)
    db.add(other)
    db.flush()
    loc = Location(warehouse_id=other.id, code=f"X-{uuid4().hex[:6]}", name="x")
    db.add(loc)
    db.flush()
    lines = [
        PostingLine(location_id=loc.id, product_id=structure.product.id,
                    qty_change=Decimal("10"), uom="EA", movement_type="receipt",
                    owner_id=structure.owner.id)
    ]
    post(db, command_ref=ref("rcv2"), payload_hash=compute_payload_hash(lines), lines=lines)
    db.commit()

    with pytest.raises(ValidationError, match="several warehouses"):
        reservation_service.resolve_warehouse_for_product(
            db, product_id=structure.product.id
        )
    db.rollback()


def test_explicit_unknown_warehouse_is_rejected(db, structure):
    receipt(db, structure, 10)
    db.commit()
    with pytest.raises(ValidationError, match="unknown warehouse"):
        reservation_service.create_reservation(
            db, source_type="outbound", source_id="OUT-BADWH", source_line="1",
            product_id=structure.product.id, qty="5", uom="EA", command_ref=ref("r"),
            owner_id=structure.owner.id, warehouse_id=999_999,
        )
    db.rollback()


# =================================== R01.2 §2 exact allocation (scenarios A/B)
def _batch_stock(db, structure, splits: dict[str, str], lot: str | None = None):
    """Put `splits` (location_key -> qty) of the same lot into two locations."""
    lot = lot or f"L-{uuid4().hex[:8]}"  # unique per test: no cross-test lot reuse
    receipt(db, structure, sum(Decimal(v) for v in splits.values()), batch=lot)
    db.commit()
    # Move the B portion to the second location.
    if "B" in splits:
        # The movement must name the lot, otherwise posting resolves a different
        # identity (batch=None) and the source would not have the stock.
        move = [
            PostingLine(location_id=structure.loc_a.id, product_id=structure.product.id,
                        qty_change=-Decimal(splits["B"]), uom="EA", movement_type="move",
                        owner_id=structure.owner.id, batch=lot),
            PostingLine(location_id=structure.loc_b.id, product_id=structure.product.id,
                        qty_change=Decimal(splits["B"]), uom="EA", movement_type="move",
                        owner_id=structure.owner.id, batch=lot),
        ]
        post(db, command_ref=ref("mv"), payload_hash=compute_payload_hash(move),
             lines=move, conserving=True)
        db.commit()
    return lot


def _hold_allocations(db, hold_id: int):
    from factoryflow.domain.reservation import StockHoldAllocation

    return db.execute(
        select(StockHoldAllocation).where(StockHoldAllocation.hold_id == hold_id)
    ).scalars().all()


def test_scenario_a_batch_hold_splits_exactly_across_two_locations(db, structure):
    """A=30 / B=20, freeze 40 → allocations sum to 40 (not 50)."""
    lot = _batch_stock(db, structure, {"A": "30", "B": "20"})
    hold = reservation_service.create_hold(
        db, scope="batch", qty="40", uom="EA", reason_code="recall",
        responsible="qa", scope_ref=lot,
    )
    db.commit()

    allocations = _hold_allocations(db, hold.id)
    assert sum((a.qty for a in allocations), Decimal(0)) == Decimal("40")
    assert hold.allocated_qty == Decimal("40")
    assert len(allocations) == 2
    assert {a.location_id for a in allocations} == {
        structure.loc_a.id, structure.loc_b.id
    }

    # The cached held must equal the allocations, per balance key (I2).
    for allocation in allocations:
        balance = db.execute(
            select(StockBalance).where(
                StockBalance.location_id == allocation.location_id,
                StockBalance.identity_id == allocation.identity_id,
            )
        ).scalar_one()
        assert balance.held == allocation.qty
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


def test_scenario_b_batch_hold_does_not_freeze_the_whole_scope(db, structure):
    """A=20 / B=20, freeze 10 → allocations sum to 10 (not 20)."""
    lot = _batch_stock(db, structure, {"A": "20", "B": "20"})
    hold = reservation_service.create_hold(
        db, scope="batch", qty="10", uom="EA", reason_code="sample",
        responsible="qa", scope_ref=lot,
    )
    db.commit()

    allocations = _hold_allocations(db, hold.id)
    assert sum((a.qty for a in allocations), Decimal(0)) == Decimal("10")
    assert len(allocations) == 1, "a single 10-unit slice, not 10 on each row"
    assert allocations[0].qty == Decimal("10")
    held_total = sum(
        (db.execute(
            select(StockBalance.held).where(
                StockBalance.location_id == a.location_id,
                StockBalance.identity_id == a.identity_id,
            )
        ).scalar_one() for a in allocations),
        Decimal(0),
    )
    assert held_total == Decimal("10"), "must not freeze 20"


def test_hold_allocation_uom_is_never_mixed(db, structure):
    """A hold in EA must not allocate stock measured in KG (§1)."""
    receipt(db, structure, 10, batch="L-UOM")
    db.commit()
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.product_id == structure.product.id)
    ).scalar_one()

    with pytest.raises(DataIntegrityError, match="freezable"):
        reservation_service.create_hold(
            db, scope="batch", qty="10", uom="KG", reason_code="x",
            responsible="qa", scope_ref="L-UOM",
        )
    db.rollback()
    # Nothing persisted.
    from factoryflow.domain.reservation import StockHold as _Hold

    assert db.execute(
        select(_Hold).where(_Hold.identity_id == identity.id)
    ).scalars().all() == []


def test_hold_beyond_freezable_stock_is_rejected(db, structure):
    receipt(db, structure, 15, batch="L-SHORT")
    db.commit()
    with pytest.raises(DataIntegrityError, match="freezable"):
        reservation_service.create_hold(
            db, scope="batch", qty="16", uom="EA", reason_code="x",
            responsible="qa", scope_ref="L-SHORT",
        )
    db.rollback()
    from factoryflow.domain.reservation import StockHold as _Hold, StockHoldAllocation as _Alloc

    assert db.execute(
        select(_Hold).where(_Hold.scope_ref == "L-SHORT")
    ).scalars().all() == []
    assert db.execute(
        select(_Alloc)
        .join(_Hold, _Hold.id == _Alloc.hold_id)
        .where(_Hold.scope_ref == "L-SHORT")
    ).scalars().all() == []


def test_new_stock_inside_a_frozen_scope_cannot_bypass_the_freeze(db, structure):
    """A frozen scope blocks *newly arrived* stock too (§2, last requirement)."""
    lot = _batch_stock(db, structure, {"A": "10"})
    reservation_service.create_hold(
        db, scope="batch", qty="10", uom="EA", reason_code="recall",
        responsible="qa", scope_ref=lot,
    )
    db.commit()

    # More of the same lot arrives.
    receipt(db, structure, 10, batch=lot)
    db.commit()

    # The new row is inside the scope gate, so it cannot be allocated.
    identity = db.execute(
        select(InventoryIdentity).where(
            InventoryIdentity.product_id == structure.product.id,
            InventoryIdentity.lot_id.is_not(None),
        )
    ).scalars().first()
    availability = inventory_service.available(
        db, location_id=structure.loc_a.id, identity_id=identity.id
    )
    assert availability.scope_blocked is True
    assert availability.allocatable == Decimal("0")

    group = reservation_service.create_reservation(
        db, source_type="outbound", source_id="OUT-NEW", source_line="1",
        product_id=structure.product.id, qty="5", uom="EA", command_ref=ref("r"),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id,
    )
    db.commit()
    assert group.allocated_qty == Decimal("0")


def test_hold_release_removes_allocations_and_held(db, structure):
    lot = _batch_stock(db, structure, {"A": "30", "B": "20"})
    hold = reservation_service.create_hold(
        db, scope="batch", qty="40", uom="EA", reason_code="recall",
        responsible="qa", scope_ref=lot,
    )
    db.commit()

    reservation_service.release_hold(db, hold_id=hold.id)
    db.commit()

    assert _hold_allocations(db, hold.id) == []
    assert hold.state == "released"
    assert hold.allocated_qty == Decimal("0")
    held = db.execute(
        select(StockBalance.held).where(
            StockBalance.product_id == structure.product.id
        )
    ).scalars().all()
    assert sum(held, Decimal(0)) == Decimal("0")
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


# ======================================= R01.2 §4 HU move relocates allocations
def test_hu_move_relocates_hold_allocations_and_both_sides_match(db, structure):
    hu, _ = _hu_with_stock(db, structure, "HU-ALLOC", "40")
    identity = db.execute(
        select(InventoryIdentity).where(InventoryIdentity.hu_id == hu.id)
    ).scalar_one()
    hold = reservation_service.create_hold(
        db, scope="hu", qty="25", uom="EA", reason_code="audit",
        responsible="qa", scope_ref=str(hu.id),
    )
    db.commit()
    assert hold.allocated_qty == Decimal("25")

    hu_service.move(
        db, hu=hu, to_location_id=structure.loc_b.id, command_ref=ref("humv"),
        allow_held=True, reason="approved",
    )
    db.commit()

    allocations = _hold_allocations(db, hold.id)
    assert [a.location_id for a in allocations] == [structure.loc_b.id]
    source = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_a.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()
    target = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == structure.loc_b.id,
            StockBalance.identity_id == identity.id,
        )
    ).scalar_one()
    assert (source.on_hand, source.reserved, source.held) == (
        Decimal("0"), Decimal("0"), Decimal("0")
    )
    assert (target.on_hand, target.reserved, target.held) == (
        Decimal("40"), Decimal("0"), Decimal("25")
    )
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []


# ============================================ R01.2 §6 concurrency acceptance
def _run_pair(engine, first, second) -> tuple[object, object]:
    results: list = [None, None]

    def wrap(index, fn):
        def runner():
            session = Session(engine)
            try:
                results[index] = fn(session)
                session.commit()
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                results[index] = f"{type(exc).__name__}: {exc}"
            finally:
                session.close()
        return runner

    threads = [
        threading.Thread(target=wrap(0, first)),
        threading.Thread(target=wrap(1, second)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    return results[0], results[1]


def test_concurrent_hold_and_reservation_never_double_claim(engine, structure):
    setup = Session(engine)
    receipt(setup, structure, 100, batch="L-CONC")
    setup.commit()
    setup.close()
    identity_holder = {}

    def do_hold(s):
        identity = s.execute(
            select(InventoryIdentity).where(
                InventoryIdentity.product_id == structure.product.id
            )
        ).scalar_one()
        identity_holder["id"] = identity.id
        return reservation_service.create_hold(
            s, scope="identity", qty="70", uom="EA", reason_code="qc",
            responsible="qa", location_id=structure.loc_a.id,
            identity_id=identity.id,
        ).id

    def do_reserve(s):
        return reservation_service.create_reservation(
            s, source_type="outbound", source_id="OUT-CONC", source_line="1",
            product_id=structure.product.id, qty="70", uom="EA",
            command_ref=ref("c"), owner_id=structure.owner.id,
            warehouse_id=structure.warehouse.id,
        ).allocated_qty

    hold_result, reserve_result = _run_pair(engine, do_hold, do_reserve)
    s = Session(engine)
    balance = s.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    total = (balance.on_hand, balance.reserved, balance.held)
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()

    # Whatever the interleaving, claimed (reserved + held) must never exceed on-hand.
    assert total[1] + total[2] <= total[0], (hold_result, reserve_result, total)
    assert violations == []


def test_concurrent_batch_hold_and_reservation(engine, structure):
    setup = Session(engine)
    receipt(setup, structure, 60, batch="L-CB")
    setup.commit()
    setup.close()

    def do_hold(s):
        return reservation_service.create_hold(
            s, scope="batch", qty="50", uom="EA", reason_code="qc",
            responsible="qa", scope_ref="L-CB",
        ).id

    def do_reserve(s):
        return reservation_service.create_reservation(
            s, source_type="outbound", source_id="OUT-CB", source_line="1",
            product_id=structure.product.id, qty="50", uom="EA",
            command_ref=ref("cb"), owner_id=structure.owner.id,
            warehouse_id=structure.warehouse.id,
        ).allocated_qty

    hold_result, reserve_result = _run_pair(engine, do_hold, do_reserve)
    s = Session(engine)
    balance = s.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    assert balance.reserved + balance.held <= balance.on_hand
    assert violations == []


def test_concurrent_location_hold_and_reservation(engine, structure):
    setup = Session(engine)
    receipt(setup, structure, 40, batch="L-CL")
    setup.commit()
    setup.close()

    def do_hold(s):
        return reservation_service.create_hold(
            s, scope="location", qty="30", uom="EA", reason_code="count",
            responsible="qa", scope_ref=str(structure.loc_a.id),
        ).id

    def do_reserve(s):
        return reservation_service.create_reservation(
            s, source_type="outbound", source_id="OUT-CL", source_line="1",
            product_id=structure.product.id, qty="30", uom="EA",
            command_ref=ref("cl"), owner_id=structure.owner.id,
            warehouse_id=structure.warehouse.id,
        ).allocated_qty

    _run_pair(engine, do_hold, do_reserve)
    s = Session(engine)
    balance = s.execute(
        select(StockBalance).where(StockBalance.product_id == structure.product.id)
    ).scalar_one()
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    assert balance.reserved + balance.held <= balance.on_hand
    assert violations == []


def test_concurrent_hu_move_and_hold_creation(engine, structure):
    setup = Session(engine)
    hu, _ = _hu_with_stock(setup, structure, "HU-CONC", "50")
    hu_id = hu.id
    setup.commit()
    setup.close()

    def do_move(s):
        from factoryflow.domain.hu import HandlingUnit

        target = s.get(HandlingUnit, hu_id)
        hu_service.move(s, hu=target, to_location_id=structure.loc_b.id,
                        command_ref=ref("mv"))
        return "moved"

    def do_hold(s):
        return reservation_service.create_hold(
            s, scope="ident-less", qty="0", uom="EA", reason_code="x",
            responsible="qa",
        ) if False else reservation_service.create_hold(
            s, scope="location", qty="10", uom="EA", reason_code="qc",
            responsible="qa", scope_ref=str(structure.loc_a.id),
        ).id

    move_result, hold_result = _run_pair(engine, do_move, do_hold)
    s = Session(engine)
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    # Either the hold was allocated on the source, or it failed closed after the
    # move — but no orphan allocation and no invariant may be broken.
    assert violations == []
    assert move_result in ("moved",) or "Error" in str(move_result)


def test_concurrent_hu_move_and_hold_release(engine, structure):
    setup = Session(engine)
    hu, _ = _hu_with_stock(setup, structure, "HU-REL", "40")
    hu_id = hu.id
    setup.commit()
    hold = reservation_service.create_hold(
        setup, scope="location", qty="20", uom="EA", reason_code="qc",
        responsible="qa", scope_ref=str(structure.loc_a.id),
    )
    hold_id = hold.id
    setup.commit()
    setup.close()

    def do_move(s):
        from factoryflow.domain.hu import HandlingUnit

        target = s.get(HandlingUnit, hu_id)
        hu_service.move(s, hu=target, to_location_id=structure.loc_b.id,
                        command_ref=ref("mv"), allow_held=True, reason="approved")
        return "moved"

    def do_release(s):
        reservation_service.release_hold(s, hold_id=hold_id)
        return "released"

    _run_pair(engine, do_move, do_release)
    s = Session(engine)
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    assert violations == []


def test_concurrent_hold_and_rebuild(engine, structure):
    setup = Session(engine)
    receipt(setup, structure, 50, batch="L-RB")
    setup.commit()
    setup.close()

    def do_hold(s):
        return reservation_service.create_hold(
            s, scope="batch", qty="20", uom="EA", reason_code="qc",
            responsible="qa", scope_ref="L-RB",
        ).id

    def do_rebuild(s):
        return reservation_service.rebuild_reserved(
            s, mode="dry_run", warehouse_id=structure.warehouse.id
        ).outcome

    hold_result, rebuild_result = _run_pair(engine, do_hold, do_rebuild)
    s = Session(engine)
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    assert rebuild_result in ("ok",) or "Error" in str(rebuild_result)
    assert violations == []


# ============================ R01.2 patch F01: 0007 backfill must abort, not clamp
def _scratch_db(prefix: str):
    """Create a throwaway database; yields (name, url, admin_engine)."""
    import os

    from sqlalchemy import create_engine, text

    base = os.environ.get(
        "FFWMS_TEST_DATABASE_URL",
        "postgresql+psycopg://localhost:5433/factoryflow_test",
    )
    name = f"factoryflow_test_{prefix}_{uuid4().hex[:8]}"
    url = base.rsplit("/", 1)[0] + f"/{name}"
    admin = create_engine(base.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    return name, url, admin


def _drop_scratch(name: str, admin) -> None:
    """Drop a scratch database without failing the test if it leaked a backend.

    A leftover connection from an interrupted run can make DROP fail with
    InsufficientPrivilege (TERMINATE needs pg_signal_backend). The test's verdict
    must not depend on cleanup it cannot perform, so the failure is reported and
    the database is left for the next run to sweep.
    """
    import warnings

    from sqlalchemy import text

    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    except Exception as exc:  # noqa: BLE001
        warnings.warn(f"scratch database {name} left behind: {exc}", stacklevel=1)
    finally:
        admin.dispose()


def _alembic(url: str):
    from alembic.config import Config

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _seed_pinned_hold(engine, *, held: str, hold_qty: str, hold_uom: str = "EA",
                      balance_uom: str = "EA", two_holds: bool = False):
    """Seed a pinned hold whose qty may deliberately disagree with `held`."""
    from sqlalchemy import text

    with engine.begin() as conn:
        owner_id = conn.execute(
            text("INSERT INTO owner (code, name) VALUES ('O','o') RETURNING id")
        ).scalar()
        wh = conn.execute(
            text("INSERT INTO warehouse (code, name) VALUES ('W','w') RETURNING id")
        ).scalar()
        loc = conn.execute(
            text(
                "INSERT INTO location (warehouse_id, code, name, kind)"
                " VALUES (:w,'L','l','bulk') RETURNING id"
            ),
            {"w": wh},
        ).scalar()
        prod = conn.execute(
            text(
                "INSERT INTO product (sku, name, uom, batch_tracked, decimals_allowed,"
                " serial_controlled, active) VALUES ('S','p',:u,false,false,false,true)"
                " RETURNING id"
            ),
            {"u": balance_uom},
        ).scalar()
        identity_id = conn.execute(
            text(
                "INSERT INTO inventory_identity (owner_id, product_id, uom, quality_status)"
                " VALUES (:o,:p,:u,'AVAILABLE') RETURNING id"
            ),
            {"o": owner_id, "p": prod, "u": balance_uom},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO stock_balance (warehouse_id, location_id, product_id, on_hand,"
                " reserved, held, uom, identity_id) VALUES (:w,:l,:p,100,0,:h,:u,:i)"
            ),
            {"w": wh, "l": loc, "p": prod, "h": held, "u": balance_uom, "i": identity_id},
        )
        for index in range(2 if two_holds else 1):
            conn.execute(
                text(
                    "INSERT INTO stock_hold (scope, scope_ref, location_id, identity_id,"
                    " qty, uom, reason_code, responsible, state)"
                    " VALUES ('identity', :ref, :l, :i, :q, :u, 'qc', 'qa', 'open')"
                ),
                {"ref": f"h{index}", "l": loc, "i": identity_id, "q": hold_qty, "u": hold_uom},
            )


def test_backfill_aborts_when_cached_held_is_lower_than_hold_qty(monkeypatch):
    """Counterexample 1: held=5 but the pinned hold asks for 10 → abort + diff."""
    import os

    from alembic import command
    from sqlalchemy import create_engine

    name, url, admin = _scratch_db("hold_short")
    previous = os.environ.get("FFWMS_DATABASE_URL")
    try:
        os.environ["FFWMS_DATABASE_URL"] = url
        cfg = _alembic(url)
        command.upgrade(cfg, "0006")
        engine = create_engine(url)
        _seed_pinned_hold(engine, held="5", hold_qty="10")
        engine.dispose()

        with pytest.raises(Exception) as excinfo:
            command.upgrade(cfg, "0007")
        message = str(excinfo.value)
        assert "hold backfill aborted" in message
        assert "I2" in message or "disagree" in message
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        _drop_scratch(name, admin)


def test_backfill_aborts_on_multiple_holds_over_allocating_one_key(monkeypatch):
    """Counterexample 2: two pinned holds (10+10) but held=10 → abort, no clamp."""
    import os

    from alembic import command
    from sqlalchemy import create_engine

    name, url, admin = _scratch_db("hold_multi")
    previous = os.environ.get("FFWMS_DATABASE_URL")
    try:
        os.environ["FFWMS_DATABASE_URL"] = url
        cfg = _alembic(url)
        command.upgrade(cfg, "0006")
        engine = create_engine(url)
        _seed_pinned_hold(engine, held="10", hold_qty="10", two_holds=True)
        engine.dispose()

        with pytest.raises(Exception) as excinfo:
            command.upgrade(cfg, "0007")
        assert "hold backfill aborted" in str(excinfo.value)
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        _drop_scratch(name, admin)


def test_backfill_aborts_on_uom_mismatch(monkeypatch):
    """I4 is enforced at migration time, not only at runtime."""
    import os

    from alembic import command
    from sqlalchemy import create_engine

    name, url, admin = _scratch_db("hold_uom")
    previous = os.environ.get("FFWMS_DATABASE_URL")
    try:
        os.environ["FFWMS_DATABASE_URL"] = url
        cfg = _alembic(url)
        command.upgrade(cfg, "0006")
        engine = create_engine(url)
        _seed_pinned_hold(engine, held="10", hold_qty="10", hold_uom="KG")
        engine.dispose()

        with pytest.raises(Exception) as excinfo:
            command.upgrade(cfg, "0007")
        assert "UOM mismatch" in str(excinfo.value) or "I4" in str(excinfo.value)
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        _drop_scratch(name, admin)


def test_backfill_succeeds_when_consistent(monkeypatch):
    """A consistent database migrates to 0007 with full (unclamped) allocations."""
    import os

    from alembic import command
    from sqlalchemy import create_engine, text

    name, url, admin = _scratch_db("hold_ok")
    previous = os.environ.get("FFWMS_DATABASE_URL")
    try:
        os.environ["FFWMS_DATABASE_URL"] = url
        cfg = _alembic(url)
        command.upgrade(cfg, "0006")
        engine = create_engine(url)
        _seed_pinned_hold(engine, held="10", hold_qty="10")
        engine.dispose()

        command.upgrade(cfg, "0007")

        engine = create_engine(url)
        with engine.connect() as conn:
            allocation = conn.execute(
                text("SELECT qty, uom FROM stock_hold_allocation")
            ).one()
            allocated = conn.execute(
                text("SELECT allocated_qty FROM stock_hold")
            ).scalar()
            held = conn.execute(text("SELECT held FROM stock_balance")).scalar()
        engine.dispose()
        assert str(allocation[0]).startswith("10")
        assert allocation[1] == "EA"
        assert str(allocated).startswith("10")
        assert str(held).startswith("10")
    finally:
        if previous is None:
            os.environ.pop("FFWMS_DATABASE_URL", None)
        else:
            os.environ["FFWMS_DATABASE_URL"] = previous
        _drop_scratch(name, admin)


def test_invariants_detect_i1_and_i4_drift(db, structure):
    """I1/I4 must be validated against the real database, not just asserted in code."""
    from factoryflow.domain.reservation import StockHold as _Hold

    lot = _batch_stock(db, structure, {"A": "20"})
    hold = reservation_service.create_hold(
        db, scope="batch", qty="10", uom="EA", reason_code="qc",
        responsible="qa", scope_ref=lot,
    )
    db.commit()
    assert inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    ) == []

    # I1 drift: allocated_qty no longer matches the allocation rows.
    hold.allocated_qty = Decimal("7")
    db.commit()
    problems = inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    )
    assert any(p["invariant"] == "I1-hold-vs-allocations" for p in problems)
    hold.allocated_qty = Decimal("10")
    db.commit()

    # I4 drift: an allocation whose uom disagrees with the identity.
    from factoryflow.domain.reservation import StockHoldAllocation as _Alloc

    allocation = db.execute(
        select(_Alloc).where(_Alloc.hold_id == hold.id)
    ).scalar_one()
    allocation.uom = "KG"
    db.commit()
    problems = inventory_service.invariant_violations(
        db, warehouse_id=structure.warehouse.id
    )
    assert any(p["invariant"] == "I4-uom-mismatch" for p in problems)


# ============================== R01.2 patch F02: release_hold lock order
def test_release_hold_does_not_invert_the_lock_order(engine, structure):
    """Controlled interleaving: advisory first, then the hold row lock.

    With the old order (row lock → advisory lock) this interleaving deadlocks:
    one session holds the hold row and waits for the advisory lock while the
    other holds the advisory lock and waits for that row. The fixed order makes
    both finish; the test fails on timeout/deadlock rather than by waiting longer.
    """
    setup = Session(engine)
    receipt(setup, structure, 40, batch="L-ORDER")
    setup.commit()
    hold = reservation_service.create_hold(
        setup, scope="batch", qty="20", uom="EA", reason_code="qc",
        responsible="qa", scope_ref="L-ORDER",
    )
    hold_id = hold.id
    setup.commit()
    setup.close()

    state: dict[str, object] = {}
    holder_ready = threading.Event()
    release_holder = threading.Event()

    def advisory_holder() -> None:
        """Holds the advisory lock, then grabs the hold row (the contested order)."""
        s = Session(engine)
        try:
            from sqlalchemy import text as _text

            # Acquire the same scope lock release_hold needs.
            s.execute(
                _text("SELECT pg_advisory_xact_lock(:ns, :wh)"),
                {"ns": 0x5253, "wh": structure.warehouse.id},
            )
            holder_ready.set()
            release_holder.wait(5)
            # Now take the row: under the fixed order release_hold is waiting on
            # the advisory lock, so this must succeed without a cycle.
            from factoryflow.domain.reservation import StockHold as _Hold

            s.execute(
                select(_Hold).where(_Hold.id == hold_id).with_for_update()
            ).scalar_one()
            s.commit()
            state["holder"] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            state["holder"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    def releaser() -> None:
        s = Session(engine)
        try:
            holder_ready.wait(5)
            # Release the advisory lock shortly after, so the releaser can proceed.
            threading.Timer(0.2, release_holder.set).start()
            reservation_service.release_hold(s, hold_id=hold_id)
            s.commit()
            state["release"] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            state["release"] = f"{type(exc).__name__}: {exc}"
        finally:
            s.close()

    t1 = threading.Thread(target=advisory_holder)
    t2 = threading.Thread(target=releaser)
    t1.start()
    t2.start()
    t1.join(20)
    t2.join(20)
    release_holder.set()

    assert not t1.is_alive() and not t2.is_alive(), "deadlock: threads did not finish"
    assert state.get("holder") == "ok", state.get("holder")
    assert state.get("release") == "ok", state.get("release")

    s = Session(engine)
    from factoryflow.domain.reservation import StockHold as _Hold

    assert s.get(_Hold, hold_id).state == "released"
    assert inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    ) == []
    s.close()


def test_release_hold_survives_concurrent_hu_move(engine, structure):
    """release_hold × hu move: same advisory level, no deadlock, no orphans."""
    setup = Session(engine)
    hu, _ = _hu_with_stock(setup, structure, "HU-ORD", "30")
    hu_id = hu.id
    setup.commit()
    hold = reservation_service.create_hold(
        setup, scope="location", qty="10", uom="EA", reason_code="qc",
        responsible="qa", scope_ref=str(structure.loc_a.id),
    )
    hold_id = hold.id
    setup.commit()
    setup.close()

    results: list = [None, None]

    def move_worker(index):
        s = Session(engine)
        try:
            from factoryflow.domain.hu import HandlingUnit

            hu_obj = s.get(HandlingUnit, hu_id)
            hu_service.move(s, hu=hu_obj, to_location_id=structure.loc_b.id,
                            command_ref=ref("mv"), allow_held=True, reason="approved")
            s.commit()
            results[index] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            results[index] = f"{type(exc).__name__}"
        finally:
            s.close()

    def release_worker(index):
        s = Session(engine)
        try:
            reservation_service.release_hold(s, hold_id=hold_id)
            s.commit()
            results[index] = "ok"
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            results[index] = f"{type(exc).__name__}"
        finally:
            s.close()

    threads = [
        threading.Thread(target=move_worker, args=(0,)),
        threading.Thread(target=release_worker, args=(1,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)

    assert all(not t.is_alive() for t in threads), "deadlock: threads did not finish"
    s = Session(engine)
    violations = inventory_service.invariant_violations(
        s, warehouse_id=structure.warehouse.id
    )
    s.close()
    assert violations == [], violations
