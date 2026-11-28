"""The unified stock posting service — the only writer of the ledger.

Design is derived from Q7 Simple WMS (MIT, commit d0b1cbe) with the
first-balance-creation race fixed (see docs/architecture/reliability-backlog.md,
RB-001): the balance row is ensured via INSERT ... ON CONFLICT DO NOTHING and
then locked with SELECT ... FOR UPDATE before the quantity is applied.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from factoryflow.domain.errors import InsufficientStock
from factoryflow.domain.models import Location, StockBalance, StockLedger


@dataclass(slots=True)
class PostingLine:
    location_id: int
    product_id: int
    qty_change: Decimal
    uom: str
    movement_type: str
    actor: str = "system"
    batch: str | None = None
    task_ref: str | None = None
    external_ref: str | None = None
    note: str | None = None
    at: datetime | None = None


def _get_or_create_balance(
    session: Session,
    *,
    warehouse_id: int,
    location_id: int,
    product_id: int,
    batch: str | None,
    uom: str,
) -> StockBalance:
    """Ensure a balance row exists, then lock it for update.

    Handles the concurrent first-creation race: the INSERT is idempotent via
    ON CONFLICT DO NOTHING, and the subsequent SELECT ... FOR UPDATE serialises
    the quantity application across transactions.
    """
    session.execute(
        pg_insert(StockBalance)
        .values(
            warehouse_id=warehouse_id,
            location_id=location_id,
            product_id=product_id,
            batch=batch,
            on_hand=Decimal(0),
            reserved=Decimal(0),
            uom=uom,
        )
        .on_conflict_do_nothing(
            index_elements=["location_id", "product_id", "batch"]
        )
    )
    return session.execute(
        select(StockBalance)
        .where(
            StockBalance.location_id == location_id,
            StockBalance.product_id == product_id,
            StockBalance.batch.is_not_distinct_from(batch),
        )
        .with_for_update()
    ).scalar_one()


def post(session: Session, lines: list[PostingLine]) -> list[StockLedger]:
    """Append ledger rows and update balances in the same transaction.

    Raises InsufficientStock (after rollback) if any line would take a balance
    below zero; nothing is written in that case.
    """
    rows: list[StockLedger] = []
    for line in lines:
        if line.qty_change == 0:
            raise ValueError("a posting line must change the quantity")

        location = session.get(Location, line.location_id)
        if location is None:
            raise ValueError(f"unknown location {line.location_id}")

        balance = _get_or_create_balance(
            session,
            warehouse_id=location.warehouse_id,
            location_id=line.location_id,
            product_id=line.product_id,
            batch=line.batch,
            uom=line.uom,
        )

        on_hand = balance.on_hand
        new_on_hand = on_hand + line.qty_change
        if new_on_hand < 0:
            session.rollback()
            raise InsufficientStock(
                line.location_id,
                line.product_id,
                line.batch,
                on_hand,
                -line.qty_change,
            )

        row = StockLedger(
            warehouse_id=location.warehouse_id,
            location_id=line.location_id,
            product_id=line.product_id,
            batch=line.batch,
            qty_change=line.qty_change,
            uom=line.uom,
            movement_type=line.movement_type,
            task_ref=line.task_ref,
            external_ref=line.external_ref,
            actor=line.actor,
            note=line.note,
        )
        if line.at is not None:
            row.at = line.at
        session.add(row)
        rows.append(row)
        balance.on_hand = new_on_hand
    session.flush()
    return rows


def rebuild_balances(session: Session) -> int:
    """Recompute every stock_balance row from the ledger alone.

    Returns the number of balance rows written. reserved is not derived here
    (it comes from open work, which is out of scope for the baseline).
    """
    session.execute(delete(StockBalance))
    key = (
        StockLedger.warehouse_id,
        StockLedger.location_id,
        StockLedger.product_id,
        StockLedger.batch,
        StockLedger.uom,
    )
    sums = session.execute(
        select(
            *key,
            func.sum(StockLedger.qty_change).label("on_hand"),
        ).group_by(*key)
    ).all()

    count = 0
    for warehouse_id, location_id, product_id, batch, uom, on_hand in sums:
        if on_hand == 0:
            continue
        session.add(
            StockBalance(
                warehouse_id=warehouse_id,
                location_id=location_id,
                product_id=product_id,
                batch=batch,
                on_hand=on_hand,
                reserved=Decimal(0),
                uom=uom,
            )
        )
        count += 1
    session.flush()
    return count
