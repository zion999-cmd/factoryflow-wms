"""The unified stock posting service — the only writer of the ledger.

Design is derived from Q7 Simple WMS (MIT, commit d0b1cbe) with two fixes:
  * RB-001 first-balance-creation race is fixed via INSERT .. ON CONFLICT DO
    NOTHING + SELECT .. FOR UPDATE.
  * Idempotency is modelled as an explicit PostingCommand (command_ref +
    payload_hash) so one business operation can post many ledger rows and be
    safely replayed without double-posting.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from factoryflow.domain.errors import (
    IdempotencyConflict,
    InsufficientStock,
    PostingConflict,
    UomMismatch,
)
from factoryflow.domain.models import (
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
)

_MAX_SCALE = 4  # Numeric(20, 4)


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
    note: str | None = None
    at: datetime | None = None


@dataclass(slots=True)
class PostingResult:
    command_id: int
    ledger_rows: list[StockLedger]
    replayed: bool


def compute_payload_hash(lines: list[PostingLine]) -> str:
    """Canonical hash of a posting's request content (order-independent)."""
    canonical = sorted(
        [
            [
                line.location_id,
                line.product_id,
                line.batch,
                str(line.qty_change),
                line.uom,
                line.movement_type,
            ]
            for line in lines
        ]
    )
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _validate_quantity(qty: Decimal) -> None:
    value = Decimal(str(qty))
    if not value.is_finite() or value == 0:
        raise ValueError(f"invalid quantity {qty!r}")
    if value.as_tuple().exponent < -_MAX_SCALE:
        raise ValueError(f"quantity {qty} exceeds supported scale {_MAX_SCALE}")


def _prepare_lines(
    session: Session, lines: list[PostingLine], conserving: bool
) -> list[PostingLine]:
    """Validate UOM/quantity/batch and order lines deterministically for locking."""
    if not lines:
        raise ValueError("no posting lines")

    total = Decimal(0)
    prepared: list[PostingLine] = []
    for line in lines:
        _validate_quantity(line.qty_change)
        if line.batch is not None and len(line.batch) > 64:
            raise ValueError("batch exceeds 64 characters")

        product = session.get(Product, line.product_id)
        if product is None:
            raise ValueError(f"unknown product {line.product_id}")
        if line.uom != product.uom:
            raise UomMismatch(line.product_id, product.uom, line.uom)

        total += line.qty_change
        prepared.append(line)

    if conserving and total != 0:
        raise ValueError(f"conserving posting must net to zero, got {total}")

    # Deterministic lock order to avoid deadlocks between opposing moves.
    return sorted(
        prepared, key=lambda ln: (ln.location_id, ln.product_id, ln.batch or "")
    )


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
    ON CONFLICT DO NOTHING, and the subsequent SELECT .. FOR UPDATE serialises
    the quantity application.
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
        .on_conflict_do_nothing(index_elements=["location_id", "product_id", "batch"])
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


def _apply_lines(
    session: Session, command: PostingCommand, lines: list[PostingLine]
) -> list[StockLedger]:
    rows: list[StockLedger] = []
    for line in lines:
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
            raise InsufficientStock(
                line.location_id,
                line.product_id,
                line.batch,
                on_hand,
                -line.qty_change,
            )

        row = StockLedger(
            command_id=command.id,
            warehouse_id=location.warehouse_id,
            location_id=line.location_id,
            product_id=line.product_id,
            batch=line.batch,
            qty_change=line.qty_change,
            uom=line.uom,
            movement_type=line.movement_type,
            task_ref=line.task_ref,
            actor=line.actor,
            note=line.note,
        )
        if line.at is not None:
            row.at = line.at
        session.add(row)
        rows.append(row)
        balance.on_hand = new_on_hand
    return rows


def _is_retryable(exc: OperationalError) -> bool:
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    return sqlstate in ("40001", "40P01")  # serialization_failure, deadlock_detected


def post(
    session: Session,
    *,
    command_ref: str,
    payload_hash: str,
    lines: list[PostingLine],
    conserving: bool = False,
) -> PostingResult:
    """Apply a business posting idempotently.

    - Same (command_ref, payload_hash) replays without re-posting.
    - Same command_ref with different payload_hash raises IdempotencyConflict.
    - Command record, ledger rows and balance updates share one transaction.
    """
    if not command_ref or not payload_hash:
        raise ValueError("command_ref and payload_hash are required")

    ordered = _prepare_lines(session, lines, conserving)

    insert_result = session.execute(
        pg_insert(PostingCommand)
        .values(command_ref=command_ref, payload_hash=payload_hash)
        .on_conflict_do_nothing(index_elements=["command_ref"])
        .returning(PostingCommand.id)
    )
    command_id = insert_result.scalar()

    if command_id is None:
        # A concurrent or prior command owns this reference.
        command = session.execute(
            select(PostingCommand)
            .where(PostingCommand.command_ref == command_ref)
            .with_for_update()
        ).scalar_one()
        if command.payload_hash != payload_hash:
            session.rollback()
            raise IdempotencyConflict(command_ref)
        rows = session.execute(
            select(StockLedger)
            .where(StockLedger.command_id == command.id)
            .order_by(StockLedger.id)
        ).scalars().all()
        return PostingResult(command_id=command.id, ledger_rows=rows, replayed=True)

    command = session.get(PostingCommand, command_id)
    try:
        rows = _apply_lines(session, command, ordered)
        session.flush()
    except OperationalError as exc:
        session.rollback()
        if _is_retryable(exc):
            raise PostingConflict(
                "deadlock or serialization failure; retry with the same command_ref"
            ) from exc
        raise
    except Exception:
        session.rollback()
        raise

    return PostingResult(command_id=command.id, ledger_rows=rows, replayed=False)


def move(
    session: Session,
    *,
    command_ref: str,
    from_location_id: int,
    to_location_id: int,
    product_id: int,
    qty: Decimal | str,
    uom: str,
    batch: str | None = None,
    actor: str = "system",
    note: str | None = None,
    payload_hash: str | None = None,
) -> PostingResult:
    """Quantity-conserving move from one location to another.

    Two ledger rows (negative at source, positive at destination) are applied
    atomically with a deterministic lock order.
    """
    quantity = Decimal(str(qty))
    lines = [
        PostingLine(
            location_id=from_location_id,
            product_id=product_id,
            qty_change=-quantity,
            uom=uom,
            movement_type="move",
            batch=batch,
            actor=actor,
            note=note,
        ),
        PostingLine(
            location_id=to_location_id,
            product_id=product_id,
            qty_change=quantity,
            uom=uom,
            movement_type="move",
            batch=batch,
            actor=actor,
            note=note,
        ),
    ]
    return post(
        session,
        command_ref=command_ref,
        payload_hash=payload_hash or compute_payload_hash(lines),
        lines=lines,
        conserving=True,
    )


def rebuild_balances(session: Session) -> int:
    """Rebuild on_hand per key from the ledger alone.

    ``reserved`` is NOT derived from the ledger and is preserved for existing
    rows (see ``rebuild_reserved``); it is never silently zeroed.
    """
    sums: dict[tuple[int, int, str | None], tuple[int, str, Decimal]] = {}
    for warehouse_id, location_id, product_id, batch, uom, on_hand in session.execute(
        select(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.product_id,
            StockLedger.batch,
            func.max(StockLedger.uom).label("uom"),
            func.sum(StockLedger.qty_change).label("on_hand"),
        ).group_by(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.product_id,
            StockLedger.batch,
        )
    ).all():
        sums[(location_id, product_id, batch)] = (warehouse_id, uom, on_hand)

    count = 0
    existing = {
        (b.location_id, b.product_id, b.batch): b
        for b in session.execute(select(StockBalance)).scalars().all()
    }
    for key, balance in existing.items():
        if key in sums:
            warehouse_id, uom, on_hand = sums.pop(key)
            balance.warehouse_id = warehouse_id
            balance.uom = uom
            balance.on_hand = on_hand
        else:
            balance.on_hand = Decimal(0)
        count += 1

    for (location_id, product_id, batch), (warehouse_id, uom, on_hand) in sums.items():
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


def rebuild_reserved(session: Session) -> int:
    """Rebuild reserved from open work. Not implemented until the reservation
    source exists — must not silently zero reserved."""
    raise NotImplementedError(
        "reserved is derived from open work, which is not yet implemented"
    )
