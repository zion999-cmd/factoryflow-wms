"""Posting service tests: append-only ledger, balance rebuild, concurrency and
idempotency. The concurrency tests exercise the RB-001 first-balance fix for
real against PostgreSQL.
"""

from __future__ import annotations

import threading
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from factoryflow.domain.errors import InsufficientStock
from factoryflow.domain.models import StockBalance, StockLedger
from factoryflow.domain.posting import PostingLine, post, rebuild_balances


def receipt(loc_id, prod_id, qty, **kw):
    return PostingLine(
        location_id=loc_id,
        product_id=prod_id,
        qty_change=Decimal(qty),
        uom="EA",
        movement_type="receipt",
        **kw,
    )


def snapshot(db):
    rows = db.execute(select(StockBalance)).scalars().all()
    return {(r.location_id, r.product_id, r.batch): r.on_hand for r in rows}


def test_receipt_creates_ledger_and_balance(db, structure):
    rows = post(db, [receipt(structure.location.id, structure.product.id, "120")])
    db.commit()
    assert len(rows) == 1
    assert snapshot(db) == {
        (structure.location.id, structure.product.id, None): Decimal("120")
    }


def test_stock_cannot_go_negative(db, structure):
    post(db, [receipt(structure.location.id, structure.product.id, "10")])
    with pytest.raises(InsufficientStock):
        post(
            db,
            [
                PostingLine(
                    location_id=structure.location.id,
                    product_id=structure.product.id,
                    qty_change=Decimal("-10.001"),
                    uom="EA",
                    movement_type="move",
                )
            ],
        )


def test_ledger_rows_cannot_be_updated(db, structure):
    post(db, [receipt(structure.location.id, structure.product.id, "10")])
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(update(StockLedger).values(qty_change=Decimal("11")))
        db.commit()


def test_ledger_rows_cannot_be_deleted(db, structure):
    post(db, [receipt(structure.location.id, structure.product.id, "10")])
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(delete(StockLedger))
        db.commit()


def test_balances_rebuild_exactly_from_ledger(db, structure):
    lid, pid = structure.location.id, structure.product.id
    post(db, [receipt(lid, pid, "120")])
    post(db, [receipt(lid, pid, "30.5")])
    post(
        db,
        [
            PostingLine(
                location_id=lid,
                product_id=pid,
                qty_change=Decimal("-48"),
                uom="EA",
                movement_type="move",
            )
        ],
    )
    db.commit()

    before = snapshot(db)
    # Corrupt the materialised table, then prove the ledger alone restores it.
    db.execute(update(StockBalance).values(on_hand=Decimal("999")))
    db.execute(delete(StockBalance))
    db.commit()
    assert snapshot(db) != before

    rebuild_balances(db)
    db.commit()
    assert snapshot(db) == before


def _run_in_threads(fn, n):
    results = [None] * n
    threads = [threading.Thread(target=fn, args=(i, results)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_first_receipt_does_not_lose_qty(engine, structure):
    """RB-001 fix: two concurrent first receipts must not lose a posting."""
    lid, pid = structure.location.id, structure.product.id

    def worker(idx, results):
        session = Session(engine)
        try:
            post(session, [receipt(lid, pid, "100", actor=f"op-{idx}")])
            session.commit()
            results[idx] = ("ok", None)
        except Exception as exc:  # pragma: no cover - should not happen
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
    on_hand = session.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar()
    session.close()
    assert n == 1
    assert on_hand == Decimal("200")


def test_concurrent_deduction_no_oversell(engine, structure):
    """Balance 10, two threads each -6: exactly one succeeds, never negative."""
    lid, pid = structure.location.id, structure.product.id
    session = Session(engine)
    post(session, [receipt(lid, pid, "10")])
    session.commit()
    session.close()

    def worker(idx, results):
        session = Session(engine)
        try:
            post(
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
    ok = [r for r in results if r[0] == "ok"]
    short = [r for r in results if r[0] == "InsufficientStock"]
    assert len(ok) == 1
    assert len(short) == 1

    session = Session(engine)
    on_hand = session.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar()
    session.close()
    assert on_hand == Decimal("4")


def test_concurrent_deduction_both_succeed(engine, structure):
    """Balance 100, two threads each -40: both succeed, final 20."""
    lid, pid = structure.location.id, structure.product.id
    session = Session(engine)
    post(session, [receipt(lid, pid, "100")])
    session.commit()
    session.close()

    def worker(idx, results):
        session = Session(engine)
        try:
            post(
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
        except Exception as exc:  # pragma: no cover - should not happen
            session.rollback()
            results[idx] = f"{type(exc).__name__}: {exc}"
        finally:
            session.close()

    results = _run_in_threads(worker, 2)
    assert results == ["ok", "ok"]

    session = Session(engine)
    on_hand = session.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.location_id == lid, StockBalance.product_id == pid
        )
    ).scalar()
    session.close()
    assert on_hand == Decimal("20")


def test_duplicate_external_ref_is_rejected(db, structure):
    """Idempotency: the same external reference may only post once."""
    lid, pid = structure.location.id, structure.product.id
    post(db, [receipt(lid, pid, "10", external_ref="ext-1")])
    db.commit()
    with pytest.raises(Exception):
        post(db, [receipt(lid, pid, "10", external_ref="ext-1")])
        db.commit()
