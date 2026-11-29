"""Inventory queries: available quantities, invariants and reconciliation.

Reference: Q7 `api/wms/services/stock.py` + `reservations.py:allocate()`
(MIT, commit d0b1cbe) for the ordering (FEFO → FIFO → pick_sequence) and the
`on_hand > reserved` candidate filter; InvenTree `StockItem.unallocated_quantity`
for computing availability instead of storing it.

F08 rule (no clamping):
    allocatable(location, identity):
        quality_status != AVAILABLE        -> 0   (quality gate)
        zone not promisable                -> 0   (zone gate)
        raw = on_hand - reserved - held - protected_free
        raw < 0                            -> DataIntegrityError
        else raw
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import Lot
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger
from factoryflow.domain.reservation import (
    ACTIVE_GROUP_STATES,
    ReservationAllocation,
    ReservationGroup,
    StockHold,
)
from factoryflow.errors import DataIntegrityError
from factoryflow.services import masterdata_service


def scope_held(
    session: Session, *, location_id: int, identity_id: int
) -> Decimal:
    """Quantity blocked by *range-scoped* holds (location / hu / batch).

    Division of labour with the cached column (§3, no double counting):

      * holds with ``identity_id`` set are **pinned** → counted once in
        ``stock_balance.held``;
      * holds **without** ``identity_id`` are range-scoped (whole location, whole
        HU, whole lot) → they cannot be stored per balance row, so they are
        resolved here on every read.

    A range hold only blocks the stock it actually covers; it never mutates
    ``stock_balance.held``.
    """
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import StockBalance as _Balance

    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        return Decimal(0)

    location = session.get(Location, location_id)
    warehouse_id = location.warehouse_id if location else None
    hu_id = identity.hu_id
    lot_id = identity.lot_id
    lot_code = session.get(Lot, lot_id).code if lot_id is not None else None

    open_holds = session.execute(
        select(StockHold).where(
            StockHold.state == "open",
            StockHold.identity_id.is_(None),  # range-scoped only
        )
    ).scalars()

    blocked = Decimal(0)
    for hold in open_holds:
        refs = {part.strip() for part in str(hold.scope_ref or "").split(",") if part.strip()}
        if hold.scope == "location":
            if str(location_id) in refs or (
                hold.location_id is not None and hold.location_id == location_id
            ):
                blocked += _as_decimal(hold.qty)
        elif hold.scope == "hu":
            if hu_id is not None and str(hu_id) in refs:
                blocked += _as_decimal(hold.qty)
        elif hold.scope == "batch":
            if lot_id is None:
                continue
            if str(lot_id) in refs or (lot_code is not None and lot_code in refs):
                blocked += _as_decimal(hold.qty)

    if blocked > 0:
        # Never exceed what actually sits here (a range hold may span several
        # balance rows of the same lot; each row is blocked by at most its qty).
        here = session.execute(
            select(StockBalance.on_hand).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity_id,
            )
        ).scalar_one_or_none()
        blocked = min(blocked, _as_decimal(here))
    return blocked


@dataclass(slots=True)
class Available:
    location_id: int
    identity_id: int
    on_hand: Decimal
    reserved: Decimal
    held: Decimal
    protected_free: Decimal
    allocatable: Decimal
    reason: str | None = None


def _as_decimal(value) -> Decimal:
    return Decimal(0) if value is None else Decimal(value)


def available(
    session: Session,
    *,
    location_id: int,
    identity_id: int,
    protected_free: Decimal | None = None,
) -> Available:
    """Compute availability without clamping; a negative raw value is a defect."""
    balance = session.execute(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    ).scalar_one_or_none()
    if balance is None:
        return Available(
            location_id, identity_id, Decimal(0), Decimal(0), Decimal(0), Decimal(0),
            Decimal(0), reason="no_balance",
        )

    identity = session.get(InventoryIdentity, identity_id)
    location = session.get(Location, location_id)
    on_hand = _as_decimal(balance.on_hand)
    reserved = _as_decimal(balance.reserved)
    held = _as_decimal(balance.held)
    protected = _as_decimal(protected_free)

    # Gate 1: quality status (does not participate in the subtraction).
    if identity is not None and identity.quality_status != "AVAILABLE":
        return Available(location_id, identity_id, on_hand, reserved, held, protected,
                         Decimal(0), reason="quality_gate")

    # Gate 2: zone / location allocatability.
    if location is not None and not masterdata_service.location_is_allocatable(session, location):
        return Available(location_id, identity_id, on_hand, reserved, held, protected,
                         Decimal(0), reason="zone_gate")

    range_held = scope_held(session, location_id=location_id, identity_id=identity_id)
    raw = on_hand - reserved - held - protected - range_held
    if raw < 0:
        raise DataIntegrityError(
            "available quantity is negative",
            details={
                "location_id": location_id,
                "identity_id": identity_id,
                "on_hand": str(on_hand),
                "reserved": str(reserved),
                "held": str(held),
                "range_held": str(range_held),
                "protected_free": str(protected),
                "raw_available": str(raw),
            },
        )
    # `held` reported to callers includes range holds so the reason is visible.
    return Available(
        location_id, identity_id, on_hand, reserved, held, protected, raw
    )


def candidates(
    session: Session,
    *,
    warehouse_id: int,
    product_id: int,
    qty: Decimal,
    owner_id: int | None = None,
    lot_code: str | None = None,
) -> list[Available]:
    """Allocatable candidates ordered FEFO → FIFO → pick_sequence → code.

    Mirrors Q7 `reservations.allocate()`: only `on_hand > reserved`, only
    allocatable locations, blocked/expired lots skipped.
    """
    stmt = (
        select(StockBalance, Location)
        .join(Location, Location.id == StockBalance.location_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .outerjoin(Lot, Lot.id == InventoryIdentity.lot_id)
        .where(
            StockBalance.warehouse_id == warehouse_id,
            StockBalance.product_id == product_id,
            StockBalance.on_hand > 0,
            InventoryIdentity.quality_status == "AVAILABLE",
            Location.active.is_(True),
        )
        .order_by(
            Lot.expiry_date.asc().nulls_last(),
            StockBalance.updated_at.asc(),
            Location.pick_sequence,
            Location.code,
        )
    )
    if owner_id is not None:
        stmt = stmt.where(InventoryIdentity.owner_id == owner_id)
    if lot_code is not None:
        stmt = stmt.where(Lot.code == lot_code)

    out: list[Available] = []
    for balance, location in session.execute(stmt).all():
        if not masterdata_service.location_is_allocatable(session, location):
            continue
        item = available(
            session, location_id=balance.location_id, identity_id=balance.identity_id
        )
        if item.allocatable > 0:
            out.append(item)
        if sum((c.allocatable for c in out), Decimal(0)) >= qty:
            break
    return out


# --------------------------------------------------------------- invariants
def invariant_violations(
    session: Session, *, warehouse_id: int | None = None
) -> list[dict]:
    """Return every INV-A / INV-R violation found. Empty list = healthy."""
    problems: list[dict] = []

    def _balances():
        stmt = select(StockBalance)
        if warehouse_id is not None:
            stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
        return session.execute(stmt).scalars()

    # Ledger sum per (location, identity) must equal the balance on_hand.
    ledger = dict(
        ((row[0], row[1]), row[2])
        for row in session.execute(
            select(
                StockLedger.location_id,
                StockLedger.identity_id,
                func.sum(StockLedger.qty_change),
            )
            .where(StockLedger.identity_id.is_not(None))
            .group_by(StockLedger.location_id, StockLedger.identity_id)
        ).all()
    )
    for balance in _balances():
        key = (balance.location_id, balance.identity_id)
        expected = _as_decimal(ledger.get(key, Decimal(0)))
        if _as_decimal(balance.on_hand) != expected:
            problems.append(
                {
                    "invariant": "INV-A3",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "on_hand": str(balance.on_hand),
                    "ledger_sum": str(expected),
                }
            )

    # reserved / held must match their open records.
    reserved_actual: dict[tuple[int, int], Decimal] = {}
    for alloc, group in session.execute(
        select(ReservationAllocation, ReservationGroup).join(
            ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id
        ).where(
            ReservationGroup.state.in_(ACTIVE_GROUP_STATES),
            ReservationAllocation.state == "open",
        )
    ).all():
        key = (alloc.location_id, alloc.identity_id)
        reserved_actual[key] = reserved_actual.get(key, Decimal(0)) + alloc.remaining

    held_actual: dict[tuple[int, int], Decimal] = {}
    for hold in session.execute(
        select(StockHold).where(StockHold.state == "open")
    ).scalars():
        if hold.location_id is None or hold.identity_id is None:
            continue
        key = (hold.location_id, hold.identity_id)
        held_actual[key] = held_actual.get(key, Decimal(0)) + _as_decimal(hold.qty)

    for balance in _balances():
        key = (balance.location_id, balance.identity_id)
        if _as_decimal(balance.reserved) != reserved_actual.get(key, Decimal(0)):
            problems.append(
                {
                    "invariant": "INV-A4-reserved",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "reserved": str(balance.reserved),
                    "expected": str(reserved_actual.get(key, Decimal(0))),
                }
            )
        if _as_decimal(balance.held) != held_actual.get(key, Decimal(0)):
            problems.append(
                {
                    "invariant": "INV-A4-held",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "held": str(balance.held),
                    "expected": str(held_actual.get(key, Decimal(0))),
                }
            )
        if _as_decimal(balance.on_hand) < 0:
            problems.append(
                {"invariant": "INV-A1", "location_id": balance.location_id,
                 "identity_id": balance.identity_id, "on_hand": str(balance.on_hand)}
            )
        total_claim = (
            _as_decimal(balance.reserved) + _as_decimal(balance.held)
        )
        if total_claim > _as_decimal(balance.on_hand):
            problems.append(
                {
                    "invariant": "INV-A2",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "reserved_plus_held": str(total_claim),
                    "on_hand": str(balance.on_hand),
                }
            )
    return problems


def reconcile(session: Session, *, warehouse_id: int | None = None) -> dict:
    """Three-way reconciliation: ledger↔balance, reservation↔balance, HU↔content."""
    from factoryflow.services import hu_service

    violations = invariant_violations(session, warehouse_id=warehouse_id)
    hu_problems = hu_service.reconcile_hus(session, warehouse_id=warehouse_id)
    return {
        "invariant_violations": violations,
        "hu_problems": hu_problems,
        "ok": not violations and not hu_problems,
    }


def stock_by_product(session: Session, *, product_id: int) -> list[dict]:
    rows = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.product_id == product_id)
        .order_by(StockBalance.location_id)
    ).all()
    return [
        {
            "location_id": b.location_id,
            "identity_id": b.identity_id,
            "owner_id": i.owner_id,
            "lot_id": i.lot_id,
            "quality_status": i.quality_status,
            "hu_id": i.hu_id,
            "on_hand": str(b.on_hand),
            "reserved": str(b.reserved),
            "held": str(b.held),
            "uom": b.uom,
        }
        for b, i in rows
    ]


def total_on_hand(session: Session, *, product_id: int) -> Decimal:
    return _as_decimal(
        session.execute(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.product_id == product_id
            )
        ).scalar()
    )
