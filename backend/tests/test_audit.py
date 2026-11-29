"""Audit tests (P0003.2 §七 / §8).

Covers persistence, append-only enforcement, sanitisation, separation from the
stock ledger, and — critically — that a failing audit write rolls back the
stock posting it is consistent with.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from factoryflow.audit import AuditError, AuditEvent, audit_trail, record_audit
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.observability.context import bind_business


def receipt(loc_id, prod_id, qty, **kw):
    return PostingLine(
        location_id=loc_id,
        product_id=prod_id,
        qty_change=Decimal(qty),
        uom="EA",
        movement_type="receipt",
        **kw,
    )


def do_post(session, lines, command_ref=None):
    """Post with a unique command ref so tests stay independent."""
    ref = command_ref or f"cmd-audit-{uuid.uuid4().hex[:12]}"
    return post(
        session,
        command_ref=ref,
        payload_hash=compute_payload_hash(lines),
        lines=lines,
    )


def ledger_rows(session, lid, pid) -> int:
    """Count ledger rows for this test's own location/product only."""
    return session.execute(
        select(func.count())
        .select_from(StockLedger)
        .where(
            StockLedger.location_id == lid,
            StockLedger.product_id == pid,
        )
    ).scalar()


# --- persistence ----------------------------------------------------------
def test_audit_event_is_persisted(db, structure):
    event = record_audit(
        db,
        action="stock.receipt",
        entity_type="location",
        entity_id=structure.location.id,
        actor_type="user",
        actor_id="op-017",
        metadata={"quantity": "10"},
    )
    db.commit()

    stored = db.execute(
        select(AuditEvent).where(AuditEvent.event_id == event.event_id)
    ).scalar_one()
    assert stored.action == "stock.receipt"
    assert stored.entity_type == "location"
    assert stored.entity_id == str(structure.location.id)
    assert stored.outcome == "success"
    assert stored.sanitized_metadata == {"quantity": "10"}
    assert stored.occurred_at is not None
    assert stored.occurred_at.tzinfo is not None


def test_all_required_fields_are_populated(db, structure):
    event = record_audit(
        db,
        action="stock.move",
        entity_type="stock_ledger",
        entity_id=1,
        actor_type="service",
        actor_id="posting",
        outcome="failure",
        reason_code="INSUFFICIENT_STOCK",
    )
    for field in (
        "event_id",
        "occurred_at",
        "actor_type",
        "actor_id",
        "action",
        "entity_type",
        "entity_id",
        "outcome",
        "reason_code",
    ):
        assert getattr(event, field) is not None, field


def test_correlation_id_defaults_to_context(db, structure):
    with bind_business(correlation_id="corr-audit-0001"):
        event = record_audit(
            db, action="a", entity_type="t", entity_id=1
        )
    assert event.correlation_id == "corr-audit-0001"


def test_audit_trail_is_ordered(db, structure):
    for index in range(3):
        record_audit(
            db,
            action=f"action-{index}",
            entity_type="location",
            entity_id=structure.location.id,
        )
    db.commit()
    trail = list(
        audit_trail(db, entity_type="location", entity_id=structure.location.id)
    )
    assert [e.action for e in trail] == ["action-0", "action-1", "action-2"]


# --- sanitisation ---------------------------------------------------------
def test_metadata_is_sanitized(db, structure):
    event = record_audit(
        db,
        action="login",
        entity_type="user",
        entity_id="op-017",
        metadata={
            "password": "hunter2",
            "authorization": "Bearer abc123",
            "note": "ok postgresql://u:topsecret@h/db",
            "quantity": "3",
        },
    )
    meta = event.sanitized_metadata
    assert meta["password"] == "[REDACTED]"
    assert meta["authorization"] == "[REDACTED]"
    assert "topsecret" not in meta["note"]
    assert meta["quantity"] == "3"


# --- validation -----------------------------------------------------------
def test_invalid_actor_type_is_rejected(db):
    with pytest.raises(AuditError, match="actor_type"):
        record_audit(db, action="a", entity_type="t", entity_id=1, actor_type="robot")


def test_invalid_outcome_is_rejected(db):
    with pytest.raises(AuditError, match="outcome"):
        record_audit(db, action="a", entity_type="t", entity_id=1, outcome="maybe")


def test_missing_action_is_rejected(db):
    with pytest.raises(AuditError):
        record_audit(db, action="", entity_type="t", entity_id=1)


# --- append-only ----------------------------------------------------------
def test_audit_rows_cannot_be_updated(db, structure):
    record_audit(db, action="a", entity_type="t", entity_id=1)
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(update(AuditEvent).values(action="tampered"))
        db.commit()


def test_audit_rows_cannot_be_deleted(db, structure):
    record_audit(db, action="a", entity_type="t", entity_id=1)
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(delete(AuditEvent))
        db.commit()


# --- separation from the stock ledger ------------------------------------
def test_audit_is_not_a_ledger_substitute(db, structure):
    """Audit rows must not grow stock; the ledger stays the only stock record."""
    lid, pid = structure.location.id, structure.product.id
    do_post(db, [receipt(lid, pid, "10")])
    record_audit(
        db,
        action="stock.receipt",
        entity_type="stock_ledger",
        entity_id=1,
        metadata={"quantity": "10"},
    )
    db.flush()

    ledger_count = ledger_rows(db, lid, pid)
    audit_count = db.execute(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.entity_type == "stock_ledger",
            AuditEvent.entity_id == "1",
        )
    ).scalar()
    on_hand = db.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar()

    assert ledger_count == 1
    assert audit_count == 1
    # Deleting the audit trail would be blocked, but even conceptually the
    # balance derives from the ledger, not from audit metadata.
    assert on_hand == Decimal("10")


# --- strong consistency ---------------------------------------------------
def test_audit_failure_rolls_back_the_posting(db, structure):
    """No "stock committed but required audit missing" state is possible."""
    lid, pid = structure.location.id, structure.product.id

    with pytest.raises(AuditError):
        do_post(db, [receipt(lid, pid, "10")])
        # Same session/transaction: audit must be part of the same commit.
        record_audit(db, action="", entity_type="t", entity_id=1)

    db.rollback()

    assert ledger_rows(db, lid, pid) == 0, (
        "stock must not survive a failed required audit"
    )


def test_posting_and_audit_share_one_transaction(db, structure):
    """Both rows become visible together inside the same transaction.

    The transaction is rolled back instead of committed so this test leaves no
    stock behind for other tests (the ledger is append-only by design).
    """
    lid, pid = structure.location.id, structure.product.id
    do_post(db, [receipt(lid, pid, "10")])
    event = record_audit(
        db,
        action="stock.receipt",
        entity_type="stock_ledger",
        entity_id=1,
        metadata={"quantity": "10"},
    )
    db.flush()

    assert db.get(AuditEvent, event.id) is not None
    assert ledger_rows(db, lid, pid) == 1
    db.rollback()
    assert ledger_rows(db, lid, pid) == 0


def test_audit_violation_does_not_persist_partial_posting(db, structure):
    """A DB-level audit failure also aborts the posting in the same txn."""
    lid, pid = structure.location.id, structure.product.id

    duplicate = f"dup-{uuid.uuid4().hex[:12]}"
    with pytest.raises(Exception):
        do_post(db, [receipt(lid, pid, "10")])
        # Force a database-level failure on the audit insert (unique event_id).
        for _ in range(2):
            db.add(
                AuditEvent(
                    event_id=duplicate,
                    actor_type="service",
                    actor_id="a",
                    action="x",
                    entity_type="t",
                    entity_id="1",
                    outcome="success",
                    sanitized_metadata={},
                )
            )
        db.commit()
    db.rollback()

    assert ledger_rows(db, lid, pid) == 0
