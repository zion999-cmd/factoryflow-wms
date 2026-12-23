"""Posting service tests: idempotency, multi-line moves, conservation, append-only
ledger, balance rebuild, concurrency and unit-of-measure validation.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from factoryflow.domain.errors import (
    IdempotencyConflict,
    InsufficientStock,
    UomMismatch,
)
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.posting import (
    PostingLine,
    compute_payload_hash,
    move,
    post,
    rebuild_balances,
)


def receipt(loc_id, prod_id, qty, **kw):
    return PostingLine(
        location_id=loc_id,
        product_id=prod_id,
        qty_change=Decimal(qty),
        uom="EA",
        movement_type="receipt",
        **kw,
    )


def do_post(db, lines, *, command_ref=None, payload_hash=None, conserving=False):
    ref = command_ref or f"cmd-{uuid4().hex}"
    h = payload_hash or compute_payload_hash(lines)
    return post(db, command_ref=ref, payload_hash=h, lines=lines, conserving=conserving)


def snapshot(db, product_id: int | None = None):
    """Balances for the product under test (other tests commit their own stock,
    so an unscoped snapshot would be order-dependent — this is isolation, not a
    weaker assertion: the values for the tested keys are still exact)."""
    stmt = select(StockBalance)
    if product_id is not None:
        stmt = stmt.where(StockBalance.product_id == product_id)
    rows = db.execute(stmt).scalars().all()
    return {(r.location_id, r.product_id, r.batch): r.on_hand for r in rows}


def _on_hand(db, loc_id, prod_id):
    return db.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == loc_id, StockBalance.product_id == prod_id
        )
    ).scalar()


def _total(db, prod_id):
    return db.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.product_id == prod_id
        )
    ).scalar()


def _run_in_threads(fn, n):
    results = [None] * n
    threads = [threading.Thread(target=fn, args=(i, results)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


# --- baseline behaviours (updated to the idempotent post() API) ---


def test_receipt_creates_ledger_and_balance(db, structure):
    result = do_post(db, [receipt(structure.location.id, structure.product.id, "120")])
    db.commit()
    assert result.replayed is False
    assert len(result.ledger_rows) == 1
    assert result.ledger_rows[0].command_id == result.command_id
    assert snapshot(db, structure.product.id) == {
        (structure.location.id, structure.product.id, None): Decimal("120")
    }


def test_stock_cannot_go_negative(db, structure):
    do_post(db, [receipt(structure.location.id, structure.product.id, "10")])
    with pytest.raises(InsufficientStock):
        do_post(
            db,
            [
                PostingLine(
                    location_id=structure.location.id,
                    product_id=structure.product.id,
                    qty_change=Decimal("-10.001"),
                    uom="EA",
                    movement_type="adjust",
                )
            ],
        )


def test_ledger_rows_cannot_be_updated(db, structure):
    do_post(db, [receipt(structure.location.id, structure.product.id, "10")])
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(update(StockLedger).values(qty_change=Decimal("11")))
        db.commit()


def test_ledger_rows_cannot_be_deleted(db, structure):
    do_post(db, [receipt(structure.location.id, structure.product.id, "10")])
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(delete(StockLedger))
        db.commit()


# --- idempotency (acceptance 5) ---


def test_idempotent_replay_returns_existing_result(db, structure):
    lines = [receipt(structure.location.id, structure.product.id, "10")]
    ref = "cmd-replay"
    h = compute_payload_hash(lines)

    r1 = post(db, command_ref=ref, payload_hash=h, lines=lines)
    db.commit()
    r2 = post(db, command_ref=ref, payload_hash=h, lines=lines)

    assert r1.replayed is False
    assert r2.replayed is True
    assert r2.command_id == r1.command_id
    assert len(r2.ledger_rows) == 1
    assert _on_hand(db, structure.location.id, structure.product.id) == Decimal("10")


def test_idempotent_conflict_on_different_content(db, structure):
    ref = "cmd-conflict"
    post(
        db,
        command_ref=ref,
        payload_hash="hash-A",
        lines=[receipt(structure.location.id, structure.product.id, "10")],
    )
    db.commit()
    with pytest.raises(IdempotencyConflict):
        post(
            db,
            command_ref=ref,
            payload_hash="hash-B",
            lines=[receipt(structure.location.id, structure.product.id, "5")],
        )


# --- multi-line moves (acceptance 1, 2) ---


def test_multi_line_move_conserves(db, two_locations):
    a, b, p = (
        two_locations.loc_a.id,
        two_locations.loc_b.id,
        two_locations.product.id,
    )
    do_post(db, [receipt(a, p, "100")])
    db.commit()

    result = move(
        db,
        command_ref="mv-1",
        from_location_id=a,
        to_location_id=b,
        product_id=p,
        qty="30",
        uom="EA",
    )
    db.commit()

    assert result.replayed is False
    assert len(result.ledger_rows) == 2
    assert _on_hand(db, a, p) == Decimal("70")
    assert _on_hand(db, b, p) == Decimal("30")
    assert _total(db, p) == Decimal("100")


def test_cross_location_failure_rolls_back(db, two_locations):
    a, p = two_locations.loc_a.id, two_locations.product.id
    do_post(db, [receipt(a, p, "50")])
    db.commit()

    with pytest.raises(ValueError):
        move(
            db,
            command_ref="mv-fail",
            from_location_id=a,
            to_location_id=999_999,
            product_id=p,
            qty="20",
            uom="EA",
        )

    # source must not have been deducted (whole transaction rolled back)
    assert _on_hand(db, a, p) == Decimal("50")


def test_conserving_posting_must_net_zero(db, structure):
    with pytest.raises(ValueError):
        post(
            db,
            command_ref="bad-conserve",
            payload_hash="h",
            lines=[receipt(structure.location.id, structure.product.id, "5")],
            conserving=True,
        )


# --- unit of measure (acceptance 6) ---


def test_uom_mismatch_rejected(db, structure):
    with pytest.raises(UomMismatch):
        do_post(
            db,
            [
                PostingLine(
                    location_id=structure.location.id,
                    product_id=structure.product.id,
                    qty_change=Decimal("5"),
                    uom="KG",
                    movement_type="receipt",
                )
            ],
        )


# --- rebuild (acceptance 7) ---


def test_balances_rebuild_exactly_from_ledger(db, structure):
    # This case intentionally receives 30.5 base units.
    structure.product.decimals_allowed = True
    db.flush()
    lid, pid = structure.location.id, structure.product.id
    do_post(db, [receipt(lid, pid, "120")])
    do_post(db, [receipt(lid, pid, "30.5")])
    do_post(
        db,
        [
            PostingLine(
                location_id=lid,
                product_id=pid,
                qty_change=Decimal("-48"),
                uom="EA",
                movement_type="adjust",
            )
        ],
    )
    db.commit()

    pid = structure.product.id
    before = snapshot(db, pid)
    db.execute(
        update(StockBalance)
        .where(StockBalance.product_id == pid)
        .values(on_hand=Decimal("999"))
    )
    db.execute(delete(StockBalance).where(StockBalance.product_id == pid))
    db.commit()
    assert snapshot(db, pid) != before

    rebuild_balances(db)
    db.commit()
    assert snapshot(db, pid) == before


def test_rebuild_preserves_reserved(db, structure):
    lid, pid = structure.location.id, structure.product.id
    do_post(db, [receipt(lid, pid, "50")])
    db.commit()

    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar_one()
    from factoryflow.services import reservation_service
    reservation_service.create_reservation(
        db, source_type="outbound", source_id=str(uuid4()), source_line="1",
        product_id=pid, qty="7", uom="EA", command_ref=str(uuid4()),
        owner_id=structure.owner.id, warehouse_id=structure.warehouse.id)
    db.refresh(balance)
    assert balance.reserved == Decimal("7")
    db.commit()

    rebuild_balances(db)
    db.commit()

    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar_one()
    assert balance.on_hand == Decimal("50")
    assert balance.reserved == Decimal("7")


def test_rebuild_reserved_refuses_while_source_missing(db):
    """Reserved must not be silently zeroed before its source exists."""
    from factoryflow.domain.posting import rebuild_reserved

    with pytest.raises(NotImplementedError):
        rebuild_reserved(db)


def test_balance_uom_agrees_with_ledger_after_rebuild(db, structure):
    """One balance key carries exactly one uom, matching the product uom."""
    lid, pid = structure.location.id, structure.product.id
    do_post(db, [receipt(lid, pid, "12")])
    db.commit()
    rebuild_balances(db)
    db.commit()

    balance = db.execute(
        select(StockBalance).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar_one()
    ledger_uoms = set(
        db.execute(
            select(StockLedger.uom).where(
                StockLedger.location_id == lid, StockLedger.product_id == pid
            )
        ).scalars()
    )
    assert ledger_uoms == {balance.uom} == {structure.product.uom}


def test_quantity_scale_beyond_supported_precision_rejected(db, structure):
    with pytest.raises(ValueError, match="scale"):
        do_post(
            db,
            [receipt(structure.location.id, structure.product.id, "1.00001")],
        )


# --- concurrency (acceptance 3, 4) ---


def test_concurrent_first_receipt_does_not_lose_qty(engine, structure):
    lid, pid = structure.location.id, structure.product.id

    def worker(idx, results):
        session = Session(engine)
        try:
            do_post(session, [receipt(lid, pid, "100", actor=f"op-{idx}")])
            session.commit()
            results[idx] = ("ok", None)
        except Exception as exc:  # pragma: no cover
            session.rollback()
            results[idx] = ("err", f"{type(exc).__name__}: {exc}")
        finally:
            session.close()

    results = _run_in_threads(worker, 2)
    assert results[0][0] == "ok", results
    assert results[1][0] == "ok", results

    session = Session(engine)
    n = session.execute(
        select(func.count()).select_from(StockBalance).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar()
    on_hand = _on_hand(session, lid, pid)
    session.close()
    assert n == 1
    assert on_hand == Decimal("200")


def test_concurrent_deduction_no_oversell(engine, structure):
    lid, pid = structure.location.id, structure.product.id
    session = Session(engine)
    do_post(session, [receipt(lid, pid, "10")])
    session.commit()
    session.close()

    def worker(idx, results):
        session = Session(engine)
        try:
            do_post(
                session,
                [
                    PostingLine(
                        location_id=lid,
                        product_id=pid,
                        qty_change=Decimal("-6"),
                        uom="EA",
                        movement_type="move",
                        actor=f"op-{idx}",
                    )
                ],
            )
            session.commit()
            results[idx] = ("ok", None)
        except InsufficientStock as exc:
            session.rollback()
            results[idx] = ("InsufficientStock", str(exc.on_hand))
        finally:
            session.close()

    results = _run_in_threads(worker, 2)
    assert [r[0] for r in results].count("ok") == 1
    assert [r[0] for r in results].count("InsufficientStock") == 1

    session = Session(engine)
    on_hand = _on_hand(session, lid, pid)
    session.close()
    assert on_hand == Decimal("4")


def test_concurrent_deduction_both_succeed(engine, structure):
    lid, pid = structure.location.id, structure.product.id
    session = Session(engine)
    do_post(session, [receipt(lid, pid, "100")])
    session.commit()
    session.close()

    def worker(idx, results):
        session = Session(engine)
        try:
            do_post(
                session,
                [
                    PostingLine(
                        location_id=lid,
                        product_id=pid,
                        qty_change=Decimal("-40"),
                        uom="EA",
                        movement_type="move",
                        actor=f"op-{idx}",
                    )
                ],
            )
            session.commit()
            results[idx] = "ok"
        except Exception as exc:  # pragma: no cover
            session.rollback()
            results[idx] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()

    results = _run_in_threads(worker, 2)
    assert results == ["ok", "ok"]

    session = Session(engine)
    on_hand = _on_hand(session, lid, pid)
    session.close()
    assert on_hand == Decimal("20")


def test_concurrent_opposing_moves_do_not_deadlock(engine, two_locations):
    """A->B and B->A concurrently: deterministic lock order avoids deadlock."""
    a, b, p = (
        two_locations.loc_a.id,
        two_locations.loc_b.id,
        two_locations.product.id,
    )
    session = Session(engine)
    do_post(session, [receipt(a, p, "100")])
    do_post(session, [receipt(b, p, "100")])
    session.commit()
    session.close()

    def worker(idx, results):
        src, dst = (a, b) if idx == 0 else (b, a)
        session = Session(engine)
        try:
            move(
                session,
                command_ref=f"opp-{idx}",
                from_location_id=src,
                to_location_id=dst,
                product_id=p,
                qty="25",
                uom="EA",
            )
            session.commit()
            results[idx] = "ok"
        except Exception as exc:  # pragma: no cover
            session.rollback()
            results[idx] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()

    results = _run_in_threads(worker, 2)
    assert results == ["ok", "ok"], results

    session = Session(engine)
    assert _total(session, p) == Decimal("200")
    session.close()
