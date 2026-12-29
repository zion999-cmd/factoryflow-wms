"""Inventory queries: available quantities, invariants and reconciliation.

Reference: Q7 `api/wms/services/stock.py` + `reservations.py:allocate()`
(MIT, commit d0b1cbe) for the ordering (FEFO → FIFO → pick_sequence) and the
`on_hand > reserved` candidate filter; InvenTree `StockItem.unallocated_quantity`
for computing availability instead of storing it.

F08 rule (no clamping):
    allocatable(location, identity):
        quality_status != AVAILABLE        -> 0   (quality gate)
        zone not promisable                -> 0   (zone gate)
        blocked or expired lot             -> 0   (batch gate)
        raw = on_hand - reserved - held - protected_free
        raw < 0                            -> DataIntegrityError
        else raw
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, exists, func, select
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
from factoryflow.services import masterdata_service, shelf_life


@dataclass(slots=True)
class ScopeGate:
    """Whether an open *range* hold covers this balance row.

    R01.2 decision: a range hold (``scope`` in location/hu/batch) is a **gate**,
    not a per-row quantity. Its quantity lives in ``stock_hold_allocation`` and is
    already reflected in ``stock_balance.held``; re-adding ``hold.qty`` per row is
    exactly the double counting R01.2 §2 forbids.

    The gate exists so that *new* stock arriving inside a frozen scope cannot
    bypass the freeze (R01.2 §2, last paragraph).
    """

    blocked: bool = False
    holds: tuple[int, ...] = ()
    reason: str | None = None


def scope_gate(session: Session, *, location_id: int, identity_id: int) -> ScopeGate:
    """Does any open range-scoped hold cover this balance row?"""
    from factoryflow.domain.masterdata import Lot

    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        return ScopeGate()

    lot_code = None
    if identity.lot_id is not None:
        lot = session.get(Lot, identity.lot_id)
        lot_code = lot.code if lot is not None else None

    holds = session.execute(
        select(StockHold).where(StockHold.state == "open", StockHold.identity_id.is_(None))
    ).scalars()

    matched: list[int] = []
    for hold in holds:
        refs = {
            part.strip() for part in str(hold.scope_ref or "").split(",") if part.strip()
        }
        if hold.scope == "location":
            if str(location_id) in refs or (
                hold.location_id is not None and hold.location_id == location_id
            ):
                matched.append(hold.id)
        elif hold.scope == "hu":
            if identity.hu_id is not None and str(identity.hu_id) in refs:
                matched.append(hold.id)
        elif hold.scope == "batch":
            if identity.lot_id is None:
                continue
            if str(identity.lot_id) in refs or (lot_code and lot_code in refs):
                matched.append(hold.id)

    if matched:
        return ScopeGate(blocked=True, holds=tuple(matched), reason="scope_hold")
    return ScopeGate()


def allocated_held(session: Session, *, location_id: int, identity_id: int) -> Decimal:
    """Σ hold allocations pinned to this balance key (the materialised freeze)."""
    from factoryflow.domain.reservation import StockHoldAllocation

    return _as_decimal(
        session.execute(
            select(func.coalesce(func.sum(StockHoldAllocation.qty), 0)).where(
                StockHoldAllocation.location_id == location_id,
                StockHoldAllocation.identity_id == identity_id,
            )
        ).scalar()
    )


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
    #: Σ hold allocations on this key (must equal `held`; diagnostics only).
    allocated_held: Decimal = Decimal(0)
    #: True when an open range hold covers this row (blocks new allocation).
    scope_blocked: bool = False
    scope_hold_ids: tuple[int, ...] = ()


def _as_decimal(value) -> Decimal:
    return Decimal(0) if value is None else Decimal(value)


def protected_free_of(
    session: Session, *, location_id: int, identity_id: int
) -> Decimal:
    """Derived in-transit protection for one balance key (CAP-TASK-006).

    Only ``quantity_source = FREE`` movements protect free stock: reserved stock
    is already deducted through `reserved`, and cross-warehouse stock has left
    the source balance entirely. Adding either would deduct the same units twice
    (ADJ-4), which is why the source is part of the query and not an option.
    """
    from factoryflow.domain.transfer import TaskTransit

    total = session.scalar(
        select(func.coalesce(func.sum(TaskTransit.qty), 0)).where(
            TaskTransit.from_location_id == location_id,
            TaskTransit.identity_id == identity_id,
            TaskTransit.state == "PENDING",
            TaskTransit.quantity_source == "FREE",
        )
    )
    return _as_decimal(total)


def _can_promise(session: Session, location: Location) -> bool:
    # 实物已离仓。即使存量库位有覆盖值或可分配的库位类型，也不能再次承诺在途量。
    from factoryflow.domain.masterdata import Zone
    if location.kind == "in_transit":
        return False
    if location.zone_id is not None:
        zone = session.get(Zone, location.zone_id)
        if zone is None or zone.kind == "in_transit" or zone.warehouse_id != location.warehouse_id:
            return False
    return masterdata_service.location_is_allocatable(session, location)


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
    protected = (
        protected_free_of(session, location_id=location_id, identity_id=identity_id)
        if protected_free is None
        else _as_decimal(protected_free)
    )

    # Gate 1: quality status (does not participate in the subtraction).
    if identity is not None and identity.quality_status != "AVAILABLE":
        return Available(location_id, identity_id, on_hand, reserved, held, protected,
                         Decimal(0), reason="quality_gate")

    # Gate 2: zone / location allocatability.
    if location is not None and not _can_promise(session, location):
        return Available(location_id, identity_id, on_hand, reserved, held, protected,
                         Decimal(0), reason="zone_gate")

    gate = scope_gate(session, location_id=location_id, identity_id=identity_id)
    if gate.blocked:
        # A frozen scope blocks new allocation outright; the quantity side is
        # already in `held`, so nothing is added to the subtraction (§2/§5).
        return Available(
            location_id, identity_id, on_hand, reserved, held, protected, Decimal(0),
            reason=gate.reason, allocated_held=allocated_held(
                session, location_id=location_id, identity_id=identity_id
            ),
            scope_blocked=True, scope_hold_ids=gate.holds,
        )

    raw = on_hand - reserved - held - protected
    if raw < 0:
        raise DataIntegrityError(
            "available quantity is negative",
            details={
                "location_id": location_id,
                "identity_id": identity_id,
                "on_hand": str(on_hand),
                "reserved": str(reserved),
                "held": str(held),
                "protected_free": str(protected),
                "raw_available": str(raw),
            },
        )
    if identity is not None and identity.lot_id is not None:
        problem = shelf_life.for_identity(session, identity, balance.warehouse_id)
        if problem:
            return Available(location_id, identity_id, on_hand, reserved, held, protected,
                             Decimal(0), reason=problem)

    return Available(
        location_id, identity_id, on_hand, reserved, held, protected, raw,
        allocated_held=allocated_held(
            session, location_id=location_id, identity_id=identity_id
        ),
    )


def continuous_entry(keys):
    """由已限域余额键取本次连续占位首笔。缺失或不守恒的历史不猜日期。"""
    k = keys.subquery()
    ledger = StockLedger
    running = (select(k.c.id.label("key"), k.c.on_hand, ledger.id.label("posting"),
                      func.sum(ledger.qty_change).over(
                          partition_by=k.c.id, order_by=ledger.id, rows=(None, 0)).label("running"))
               .select_from(k).join(ledger, and_(
                   ledger.warehouse_id == k.c.warehouse_id, ledger.location_id == k.c.location_id,
                   ledger.identity_id == k.c.identity_id, ledger.product_id == k.c.product_id,
                   ledger.uom == k.c.uom))
               .where(k.c.on_hand > 0).subquery())
    phase = (select(running,
                    func.max(running.c.posting).filter(running.c.running == 0).over(
                        partition_by=running.c.key).label("last_zero"),
                    func.min(running.c.running).over(partition_by=running.c.key).label("lowest"),
                    func.first_value(running.c.running).over(
                        partition_by=running.c.key, order_by=running.c.posting.desc()).label("actual"))
             .subquery())
    entries = (select(phase.c.key, func.min(phase.c.posting).label("first_id"))
               .where(phase.c.posting > func.coalesce(phase.c.last_zero, 0),
                      phase.c.lowest >= 0, phase.c.actual == phase.c.on_hand)
               .group_by(phase.c.key).subquery())
    return (select(entries.c.key, ledger.at.label("entered_at"), entries.c.first_id)
            .join(ledger, ledger.id == entries.c.first_id).subquery())


def candidates(
    session: Session,
    *,
    warehouse_id: int,
    product_id: int,
    qty: Decimal,
    owner_id: int | None = None,
    lot_code: str | None = None,
    demand=None,
    wave_zones=(),
    route_basis=None,
) -> list[Available]:
    """Allocatable candidates ordered FEFO → FIFO → pick_sequence → code.

    Mirrors Q7 `reservations.allocate()`: only `on_hand > reserved`, only
    allocatable locations, blocked/expired lots skipped.
    """
    keys = select(StockBalance).where(StockBalance.warehouse_id == warehouse_id,
                                      StockBalance.product_id == product_id)
    if owner_id is not None:
        keys = keys.where(StockBalance.identity_id.in_(select(InventoryIdentity.id).where(
            InventoryIdentity.owner_id == owner_id)))
    age = continuous_entry(keys)
    from factoryflow.services import warehouse_route
    preferred = warehouse_route.preference(
        session, warehouse_id, owner_id, product_id, "pick_zone", evidence=route_basis) if demand is not None else None
    wave_order = []
    if wave_zones or preferred:
        from factoryflow.domain.masterdata import Site
        from factoryflow.domain.models import Warehouse
        zone = session.scalar(select(Site.timezone).join(Warehouse, Warehouse.site_id == Site.id)
                              .where(Warehouse.id == warehouse_id)) or "Asia/Shanghai"
        wave_order = [func.date(func.timezone(zone, age.c.entered_at)).asc().nulls_last()]
        if wave_zones:
            wave_order.append(Location.zone_id.in_(wave_zones).asc().nulls_last())
        if preferred:
            # Preserve the FIFO order among all non-matches, including unzoned locations.
            wave_order.append(func.coalesce(Location.zone_id == preferred.id, False).desc())
    stmt = (
        select(StockBalance, Location)
        .outerjoin(age, age.c.key == StockBalance.id)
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
            Lot.expiry_date.asc().nulls_last(), *wave_order,
            age.c.entered_at.asc().nulls_last(), age.c.first_id.asc().nulls_last(),
            Location.pick_sequence,
            Location.code, StockBalance.identity_id,
        )
    )
    if owner_id is not None:
        stmt = stmt.where(InventoryIdentity.owner_id == owner_id)
    if lot_code is not None:
        stmt = stmt.where(Lot.code == lot_code)

    out: list[Available] = []
    for balance, location in session.execute(stmt).all():
        if not _can_promise(session, location):
            continue
        item = available(
            session, location_id=balance.location_id, identity_id=balance.identity_id
        )
        if item.allocatable > 0:
            if demand and shelf_life.for_identity(
                    session, session.get(InventoryIdentity, balance.identity_id), warehouse_id, lock=True,
                    minimum=demand.min_remaining_days, promised_at=demand.order.promised_at):
                continue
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

    # I2: held must equal the materialised hold allocations.
    from factoryflow.domain.reservation import StockHoldAllocation

    alloc_stmt = (
        select(
            StockHoldAllocation.location_id,
            StockHoldAllocation.identity_id,
            func.sum(StockHoldAllocation.qty),
        )
        .join(Location, Location.id == StockHoldAllocation.location_id)
        .group_by(StockHoldAllocation.location_id, StockHoldAllocation.identity_id)
    )
    if warehouse_id is not None:
        alloc_stmt = alloc_stmt.where(Location.warehouse_id == warehouse_id)
    alloc_held: dict[tuple[int, int], Decimal] = {}
    for loc_id, id_id, qty in session.execute(alloc_stmt).all():
        alloc_held[(loc_id, id_id)] = _as_decimal(qty)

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

    # The authoritative freeze quantity is the allocation table (R01.2 §1):
    # `stock_balance.held` is a cache of Σ allocations, and every allocation must
    # point at a live balance row.
    live_keys = {
        (b.location_id, b.identity_id)
        for b in _balances()
        if b.identity_id is not None
    }
    for (loc_id, id_id), qty in alloc_held.items():
        if (loc_id, id_id) not in live_keys:
            problems.append(
                {
                    "invariant": "I2-orphan-allocation",
                    "location_id": loc_id,
                    "identity_id": id_id,
                    "allocations": str(qty),
                }
            )

    # I1: Σ allocations must equal the hold's own allocated_qty.
    from factoryflow.domain.reservation import StockHold as _Hold

    hold_stmt = select(_Hold)
    if warehouse_id is not None:
        hold_stmt = hold_stmt.join(
            StockHoldAllocation, StockHoldAllocation.hold_id == _Hold.id
        ).join(Location, Location.id == StockHoldAllocation.location_id).where(
            Location.warehouse_id == warehouse_id
        ).distinct()
    for hold in session.execute(hold_stmt).scalars():
        alloc_sum = _as_decimal(
            session.execute(
                select(func.coalesce(func.sum(StockHoldAllocation.qty), 0)).where(
                    StockHoldAllocation.hold_id == hold.id
                )
            ).scalar()
        )
        if alloc_sum != _as_decimal(hold.allocated_qty):
            problems.append(
                {
                    "invariant": "I1-hold-vs-allocations",
                    "hold_id": hold.id,
                    "allocated_qty": str(hold.allocated_qty),
                    "allocations": str(alloc_sum),
                }
            )
        if hold.state == "open" and alloc_sum > _as_decimal(hold.qty):
            problems.append(
                {
                    "invariant": "I1-hold-over-allocated",
                    "hold_id": hold.id,
                    "qty": str(hold.qty),
                    "allocations": str(alloc_sum),
                }
            )

    # I4: an allocation's uom must agree with its hold and its identity.
    i4_stmt = (
        select(
            StockHoldAllocation,
            _Hold.uom,
            InventoryIdentity.uom,
        )
        .join(_Hold, _Hold.id == StockHoldAllocation.hold_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockHoldAllocation.identity_id)
        .join(Location, Location.id == StockHoldAllocation.location_id)
    )
    if warehouse_id is not None:
        i4_stmt = i4_stmt.where(Location.warehouse_id == warehouse_id)
    for alloc, hold_uom, identity_uom in session.execute(i4_stmt).all():
        if not (alloc.uom == hold_uom == identity_uom):
            problems.append(
                {
                    "invariant": "I4-uom-mismatch",
                    "allocation_id": alloc.id,
                    "allocation_uom": alloc.uom,
                    "hold_uom": hold_uom,
                    "identity_uom": identity_uom,
                }
            )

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
        if _as_decimal(balance.held) != alloc_held.get(key, Decimal(0)):
            problems.append(
                {
                    "invariant": "I2-held-vs-allocations",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "held": str(balance.held),
                    "allocations": str(alloc_held.get(key, Decimal(0))),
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


def check_frozen_balance_reverse(
    session: Session, *, warehouse_id: int | None = None
) -> dict:
    """Reverse reconciliation of the held cache, starting from `stock_balance`.

    P0004.2-A intake D-4 asks for an operator-facing entry point: the forward
    view (hold → allocations → balance) is already enforced by I1/I2, but a
    production migration must also be able to ask *the other question* — "does
    every balance row that claims frozen quantity actually have allocations
    behind it?" — and get a machine-checkable answer plus an exit code.

    Returns a report with one row per balance key; ``ok`` is True only when every
    row agrees exactly. Rows are never adjusted here: this is a read-only gate.
    """
    from factoryflow.domain.reservation import StockHoldAllocation

    stmt = (
        select(StockBalance)
        .join(Location, StockBalance.location_id == Location.id)
        .order_by(StockBalance.location_id, StockBalance.identity_id)
    )
    if warehouse_id is not None:
        stmt = stmt.where(Location.warehouse_id == warehouse_id)

    rows: list[dict] = []
    mismatches = 0
    for balance in session.scalars(stmt).all():
        allocated = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(StockHoldAllocation.qty), 0)).where(
                    StockHoldAllocation.location_id == balance.location_id,
                    StockHoldAllocation.identity_id == balance.identity_id,
                )
            )
            or 0
        )
        held = Decimal(balance.held or 0)
        agrees = held == allocated
        if not agrees:
            mismatches += 1
        rows.append(
            {
                "location_id": balance.location_id,
                "identity_id": balance.identity_id,
                "balance_held": str(held),
                "allocated_total": str(allocated),
                "agrees": agrees,
            }
        )

    orphans = session.execute(
        select(
            StockHoldAllocation.location_id,
            StockHoldAllocation.identity_id,
            StockHoldAllocation.qty,
        ).where(
            ~exists().where(
                and_(
                    StockBalance.location_id == StockHoldAllocation.location_id,
                    StockBalance.identity_id == StockHoldAllocation.identity_id,
                )
            )
        )
    ).all()

    return {
        "check": "frozen-reverse",
        "warehouse_id": warehouse_id,
        "balances": len(rows),
        "mismatches": mismatches,
        "orphan_allocations": [
            {
                "location_id": loc,
                "identity_id": ident,
                "qty": str(qty),
            }
            for loc, ident, qty in orphans
        ],
        "ok": mismatches == 0 and not orphans,
        "rows": rows,
    }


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


def stock_by_product(session: Session, *, product_id: int, scope=None, owner_id: int | None = None) -> list[dict]:
    """Balances for a product.

    `scope` (a :class:`factoryflow.security.authorization.DataScope`) is applied as
    SQL predicates, so another owner's or warehouse's rows never leave the
    database. Without a scope the call is refused: absence of authority is not
    "unrestricted" (RP-01 W3).
    """
    query = (
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.product_id == product_id)
    )
    if scope is None:
        from factoryflow.security import PermissionDenied

        raise PermissionDenied("stock queries require a verified data scope")
    query = query.where(*scope.predicates(StockBalance))
    if owner_id is not None:
        scope.assert_owner(owner_id)
        query = query.where(InventoryIdentity.owner_id == owner_id)
    rows = session.execute(query.order_by(StockBalance.location_id)).all()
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


#: Public alias — the derived in-transit protection of one balance key.
protected_free = protected_free_of


def identity_labels(session, identity):
    """按已授权的库存身份解析批次、序列及容器。"""
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.masterdata import Lot, Serial
    from factoryflow.security import ScopeViolation

    lot = session.get(Lot, identity.lot_id) if identity.lot_id else None
    serial = session.get(Serial, identity.serial_id) if identity.serial_id else None
    hu = session.get(HandlingUnit, identity.hu_id) if identity.hu_id else None
    if (lot and lot.product_id != identity.product_id) or (serial and serial.product_id != identity.product_id):
        raise ScopeViolation("请核对库存物料的批次和序列。")
    return {"lot": lot.code if lot else None, "serial": serial.serial_no if serial else None,
            "hu": hu.code if hu else None}
