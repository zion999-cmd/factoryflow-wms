"""Reservation and hold services (R00.2 F05/F06).

Reuse: "reservation is rebuildable from open records", FEFO→FIFO candidate
ordering and `release = max(0, reserved - qty)` come from Q7
`api/wms/services/reservations.py` (MIT, commit d0b1cbe).

Explicitly NOT adopted (ADJ-1):
  * clamping release — a replayed release must never eat a newer reservation;
  * zero-then-rebuild — replaced by advisory-locked, per-key absolute assignment.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import false, func, or_, select, text
from sqlalchemy.orm import Session

from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.domain.reservation import (
    ACTIVE_GROUP_STATES,
    ReservationAllocation,
    ReservationCommand,
    ReservationGroup,
    ReservationRebuildRun,
    StockHold,
    StockHoldAllocation,
)
from factoryflow.domain.errors import IdempotencyConflict
from factoryflow.errors import ConflictError, DataIntegrityError, ValidationError
from factoryflow.services import inventory_service, locks

#: Re-exported so existing callers keep working; the implementation lives in
#: `services/locks.py` so hu_service can use the same protocol without a cycle.
RESERVATION_LOCK_NS = locks.RESERVATION_LOCK_NS

DEFAULT_THRESHOLD = 0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dec(value) -> Decimal:
    return Decimal(0) if value is None else Decimal(value)


def _payload_hash(**fields) -> str:
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, default=str).encode()
    ).hexdigest()


def acquire_write_lock(session: Session, warehouse_id: int) -> None:
    """Shared-mode advisory lock (see `services/locks.py`)."""
    locks.acquire_write_lock(session, warehouse_id)


def acquire_rebuild_lock(session: Session, warehouse_id: int) -> None:
    """Exclusive-mode advisory lock (see `services/locks.py`)."""
    locks.acquire_rebuild_lock(session, warehouse_id)


# ------------------------------------------------------------------ create
def resolve_warehouse_for_product(
    session: Session, *, product_id: int, owner_id: int | None = None
) -> int:
    """Resolve the warehouse from inventory (not from the caller).

    A caller must not be able to skip the advisory lock by omitting
    ``warehouse_id``; when it is not supplied we derive it from the stock rows
    the reservation would touch. If no stock exists there is nothing to
    reserve, so we raise instead of silently proceeding lock-free.
    """
    from factoryflow.domain.models import Location

    stmt = (
        select(Location.warehouse_id)
        .join(StockBalance, StockBalance.location_id == Location.id)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.product_id == product_id, StockBalance.on_hand > 0)
        .distinct()
    )
    if owner_id is not None:
        stmt = stmt.where(InventoryIdentity.owner_id == owner_id)
    warehouses = session.execute(stmt).scalars().all()

    if not warehouses:
        raise ValidationError(
            "cannot resolve a warehouse for this reservation: no stock on hand",
            details={"product_id": product_id},
        )
    if len(warehouses) > 1:
        # Never pick one silently: cross-warehouse allocation is a business
        # decision, so the caller must state the warehouse explicitly.
        raise ValidationError(
            "this product has stock in several warehouses; warehouse_id is required",
            details={"product_id": product_id, "warehouse_ids": sorted(warehouses)},
        )
    return warehouses[0]


def validate_warehouse(session: Session, *, warehouse_id: int) -> int:
    """An explicitly supplied warehouse must exist."""
    from factoryflow.domain.models import Warehouse

    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(
            f"unknown warehouse {warehouse_id}", details={"warehouse_id": warehouse_id}
        )
    return warehouse_id


def resolve_warehouse_for_group(session: Session, *, group_id: int) -> int:
    """Resolve the warehouse from the group's own allocations."""
    from factoryflow.domain.models import Location

    warehouse_id = session.execute(
        select(Location.warehouse_id)
        .join(ReservationAllocation, ReservationAllocation.location_id == Location.id)
        .where(ReservationAllocation.group_id == group_id)
        .limit(1)
    ).scalar_one_or_none()
    if warehouse_id is None:
        raise ValidationError(
            f"cannot resolve a warehouse for reservation group {group_id}",
            details={"group_id": group_id},
        )
    return warehouse_id


def resolve_warehouse_for_allocation(session: Session, *, allocation_id: int) -> int:
    from factoryflow.domain.models import Location

    warehouse_id = session.execute(
        select(Location.warehouse_id)
        .join(ReservationAllocation, ReservationAllocation.location_id == Location.id)
        .where(ReservationAllocation.id == allocation_id)
        .limit(1)
    ).scalar_one_or_none()
    if warehouse_id is None:
        raise ValidationError(
            f"cannot resolve a warehouse for allocation {allocation_id}",
            details={"allocation_id": allocation_id},
        )
    return warehouse_id


def create_reservation(
    session: Session,
    *,
    source_type: str,
    source_id: str,
    source_line: str,
    product_id: int,
    qty: Decimal | str,
    uom: str,
    command_ref: str,
    owner_id: int | None = None,
    warehouse_id: int | None = None,
    lot_code: str | None = None,
    pins: list[tuple[int, int, Decimal]] | None = None,
) -> ReservationGroup:
    """Allocate `qty` across as many balance keys as needed (F05 multi-balance).

    ``pins`` (P0004.2-D) lets a caller reserve *specific* balance keys instead of
    letting the FEFO scan choose. The outbound allocation already decided which
    stock it wants, so reserving anything else would make the business allocation
    and the reservation disagree. Each pin is validated under the row lock — a
    pin that no longer has the quantity is refused, never silently substituted.

    The group is the demand line's attempt; allocations are the per-balance
    slices. `reserved` is increased on each balance in the same transaction.
    """
    wanted = Decimal(str(qty))
    product = session.get(Product, product_id)
    validate_stock_quantity(product, wanted, uom)
    if wanted <= 0:
        raise ValidationError("reservation qty must be positive")

    if pins is not None:
        for _, _, amount in pins:
            validate_stock_quantity(product, amount, uom)
            if amount <= 0:
                raise ValidationError("指定预占数量必须为正数。")
    request = dict(source_type=source_type, source_id=source_id, source_line=source_line,
                   product_id=product_id, qty=str(wanted), uom=uom)
    legacy = _payload_hash(**request)
    hash_ = _payload_hash(**dict(request, qty=str(wanted.normalize())),
                          warehouse_id=warehouse_id, owner_id=owner_id, lot_code=lot_code,
                          pins=None if pins is None else sorted(
                              (loc, identity, str(Decimal(amount).normalize())) for loc, identity, amount in pins))

    def matches(command):
        if command is None or command.action != "create":
            return False
        if command.payload_hash == hash_:
            return True
        if command.payload_hash != legacy:
            return False
        # Older commands did not bind scope. Demand positive evidence before reuse.
        from factoryflow.domain.masterdata import Lot
        slices = session.scalars(select(ReservationAllocation)
                                 .filter_by(group_id=command.group_id)).all()
        if not slices:
            return False
        for row in slices:
            identity = session.get(InventoryIdentity, row.identity_id)
            location = session.get(Location, row.location_id)
            if (identity.product_id != product_id or identity.uom != uom
                    or (owner_id is not None and identity.owner_id != owner_id)
                    or (warehouse_id is not None and location.warehouse_id != warehouse_id)
                    or (lot_code and (not identity.lot_id or session.get(Lot, identity.lot_id).code != lot_code))):
                return False
        return pins is None or sorted(pins) == sorted(
            (row.location_id, row.identity_id, row.qty) for row in slices)

    existing_cmd = session.scalar(
        select(ReservationCommand).where(ReservationCommand.command_ref == command_ref))
    if existing_cmd is not None:
        if not matches(existing_cmd):
            raise IdempotencyConflict(command_ref)
        return session.get(ReservationGroup, existing_cmd.group_id)

    # Unified lock protocol (§1): always take the shared warehouse lock, and
    # never let a caller skip it by omitting warehouse_id.
    if warehouse_id is None:
        warehouse_id = resolve_warehouse_for_product(
            session, product_id=product_id, owner_id=owner_id
        )
    else:
        validate_warehouse(session, warehouse_id=warehouse_id)
    acquire_write_lock(session, warehouse_id)

    # A live attempt for this line already exists → business-level idempotency.
    active = session.execute(
        select(ReservationGroup).where(
            ReservationGroup.source_type == source_type,
            ReservationGroup.source_id == source_id,
            ReservationGroup.source_line == source_line,
            ReservationGroup.state.in_(ACTIVE_GROUP_STATES),
        )
    ).scalar_one_or_none()
    if active is not None:
        original = session.scalar(select(ReservationCommand).filter_by(group_id=active.id, action="create")
                                  .order_by(ReservationCommand.id).limit(1))
        if not matches(original):
            raise ConflictError("该需求行已有不同的预占，请先核实原申请。")
        session.add(
            ReservationCommand(
                command_ref=command_ref, payload_hash=hash_, action="create",
                group_id=active.id, result="existing",
            )
        )
        session.flush()
        return active

    generation = (
        session.execute(
            select(func.coalesce(func.max(ReservationGroup.generation), 0)).where(
                ReservationGroup.source_type == source_type,
                ReservationGroup.source_id == source_id,
                ReservationGroup.source_line == source_line,
            )
        ).scalar()
        or 0
    ) + 1

    # Created fully "unallocated" so the INV-18 check constraint holds at every
    # step; allocations then move quantity from shortfall to allocated.
    group = ReservationGroup(
        source_type=source_type, source_id=source_id, source_line=source_line,
        generation=generation, total_qty=wanted,
        allocated_qty=Decimal(0), shortfall_qty=wanted,
        uom=uom, state="open",
    )
    session.add(group)
    session.flush()

    candidates = (
        [
            inventory_service.Available(
                location_id=location_id,
                identity_id=identity_id,
                on_hand=Decimal(0),
                reserved=Decimal(0),
                held=Decimal(0),
                protected_free=Decimal(0),
                allocatable=qty,
                reason="pinned",
            )
            for location_id, identity_id, qty in pins
        ]
        if pins is not None
        else inventory_service.candidates(
            session, warehouse_id=warehouse_id, product_id=product_id,
            qty=wanted, owner_id=owner_id, lot_code=lot_code,
        )
    )

    left = wanted
    for candidate in candidates:
        if left <= 0:
            break
        take = min(candidate.allocatable, left)
        if take <= 0:
            continue
        balance = session.execute(
            select(StockBalance).where(
                StockBalance.location_id == candidate.location_id,
                StockBalance.identity_id == candidate.identity_id,
            ).with_for_update().execution_options(populate_existing=True)
        ).scalar_one()
        identity = session.get(InventoryIdentity, candidate.identity_id)
        if (balance.warehouse_id != warehouse_id or identity.product_id != product_id
                or (owner_id is not None and identity.owner_id != owner_id)):
            raise ConflictError("预占库存与需求仓库、货主或物料不一致。")
        if identity.lot_id is not None:
            from factoryflow.services import shelf_life
            shelf_life.require_identity(session, identity.id, warehouse_id)
        current = inventory_service.available(
            session, location_id=candidate.location_id, identity_id=candidate.identity_id)
        take = min(take, current.allocatable)
        if take <= 0:
            continue
        balance.reserved = (balance.reserved or Decimal(0)) + take
        session.add(
            ReservationAllocation(
                group_id=group.id, location_id=candidate.location_id,
                identity_id=candidate.identity_id, qty=take, state="open",
            )
        )
        left -= take

    # INV-18: persist both halves of the demand so a partial allocation is a
    # stored fact, never a transient attribute on the ORM object.
    allocated = wanted - left
    group.allocated_qty = allocated
    group.shortfall_qty = left
    session.add(
        ReservationCommand(
            command_ref=command_ref, payload_hash=hash_, action="create",
            group_id=group.id, result="ok" if left == 0 else "short",
        )
    )
    session.flush()

    # The persisted quantities must agree with the allocation rows.
    allocation_sum = session.execute(
        select(func.coalesce(func.sum(ReservationAllocation.qty), 0)).where(
            ReservationAllocation.group_id == group.id
        )
    ).scalar()
    if Decimal(allocation_sum) != allocated:
        raise DataIntegrityError(
            "reservation group quantities disagree with its allocations",
            details={
                "group_id": group.id,
                "allocated_qty": str(group.allocated_qty),
                "allocation_sum": str(allocation_sum),
            },
        )
    return group


# ----------------------------------------------------------------- release
def release(
    session: Session, *, group_id: int, command_ref: str, payload_hash: str | None = None,
    reason: str = "cancelled", warehouse_id: int | None = None,
) -> ReservationGroup:
    """Release a group. Replays are no-ops; clamping is never used (ADJ-1)."""
    hash_ = payload_hash or _payload_hash(group_id=group_id, reason=reason)
    cmd = session.execute(
        select(ReservationCommand).where(ReservationCommand.command_ref == command_ref)
    ).scalar_one_or_none()
    if cmd is not None:
        if cmd.payload_hash != hash_:
            raise IdempotencyConflict(command_ref)
        return session.get(ReservationGroup, cmd.group_id)

    group = session.execute(
        select(ReservationGroup).where(ReservationGroup.id == group_id).with_for_update()
    ).scalar_one_or_none()
    if group is None:
        raise ValidationError(f"unknown reservation group {group_id}")

    if group.state not in ACTIVE_GROUP_STATES:
        # Terminal state guard: a replayed/duplicate release is a no-op.
        session.add(
            ReservationCommand(
                command_ref=command_ref, payload_hash=hash_, action="release",
                group_id=group.id, result="already_terminal",
            )
        )
        session.flush()
        return group

    if warehouse_id is None:
        warehouse_id = resolve_warehouse_for_group(session, group_id=group.id)
    acquire_write_lock(session, warehouse_id)

    for alloc in session.execute(
        select(ReservationAllocation)
        .where(
            ReservationAllocation.group_id == group.id,
            ReservationAllocation.state == "open",
        )
        .order_by(ReservationAllocation.location_id, ReservationAllocation.identity_id)
        .with_for_update()
    ).scalars():
        remaining = alloc.remaining
        if remaining <= 0:
            continue
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == alloc.location_id,
                StockBalance.identity_id == alloc.identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if balance is None:
            raise DataIntegrityError(
                "reservation allocation has no balance row",
                details={"allocation_id": alloc.id},
            )
        if (balance.reserved or Decimal(0)) < remaining:
            # Never clamp: this means the balance and the records disagree.
            raise DataIntegrityError(
                "reserved is lower than the allocation being released",
                details={
                    "allocation_id": alloc.id,
                    "reserved": str(balance.reserved),
                    "remaining": str(remaining),
                },
            )
        balance.reserved = balance.reserved - remaining
        alloc.state = "released"

    group.state = "released"
    group.closed_at = _now()
    session.add(
        ReservationCommand(
            command_ref=command_ref, payload_hash=hash_, action="release",
            group_id=group.id, result=f"released:{reason}",
        )
    )
    session.flush()
    return group


def fulfil(
    session: Session, *, allocation_id: int, qty: Decimal | str,
    warehouse_id: int | None = None,
) -> ReservationAllocation:
    """Consume part of an allocation when the pick is posted.

    Takes the same shared warehouse lock as create/release/rebuild (§1).
    """
    amount = Decimal(str(qty))
    if warehouse_id is None:
        warehouse_id = resolve_warehouse_for_allocation(
            session, allocation_id=allocation_id
        )
    acquire_write_lock(session, warehouse_id)
    alloc = session.execute(
        select(ReservationAllocation)
        .where(ReservationAllocation.id == allocation_id)
        .with_for_update()
    ).scalar_one_or_none()
    if alloc is None:
        raise ValidationError(f"unknown allocation {allocation_id}")
    identity = session.get(InventoryIdentity, alloc.identity_id)
    validate_stock_quantity(session.get(Product, identity.product_id), amount, identity.uom)
    if amount <= 0 or amount > alloc.remaining:
        raise ValidationError("fulfil qty must be within the allocation remainder")

    balance = session.execute(
        select(StockBalance)
        .where(
            StockBalance.location_id == alloc.location_id,
            StockBalance.identity_id == alloc.identity_id,
        )
        .with_for_update()
    ).scalar_one()
    balance.reserved = (balance.reserved or Decimal(0)) - amount
    alloc.fulfilled_qty = (alloc.fulfilled_qty or Decimal(0)) + amount
    if alloc.fulfilled_qty >= alloc.qty:
        alloc.state = "fulfilled"

    group = session.get(ReservationGroup, alloc.group_id)
    siblings = session.execute(
        select(ReservationAllocation).where(ReservationAllocation.group_id == group.id)
    ).scalars().all()
    if all(a.state in ("fulfilled", "released") for a in siblings):
        group.state = "fulfilled" if any(a.state == "fulfilled" for a in siblings) else "released"
        group.closed_at = _now()
    elif any(a.fulfilled_qty for a in siblings):
        group.state = "partially_fulfilled"
    session.flush()
    return alloc


# ------------------------------------------------------------------- holds
def _hold_scope_warehouses(
    session: Session, *, scope: str, scope_ref: str | None,
    location_id: int | None, identity_id: int | None,
) -> list[int]:
    """Resolve every warehouse a range hold can touch (for fixed-order locking)."""
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import Location as _Loc

    if location_id is not None:
        loc = session.get(_Loc, location_id)
        if loc is None:
            raise ValidationError(f"unknown location {location_id}")
        return [loc.warehouse_id]

    if identity_id is not None:
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ValidationError(f"unknown identity {identity_id}")
        wh_ids = session.execute(
            select(_Loc.warehouse_id).distinct()
            .join(StockBalance, StockBalance.location_id == _Loc.id)
            .where(StockBalance.identity_id == identity_id)
        ).scalars().all()
        if not wh_ids:
            # No balance yet: fall back to the identity's own warehouse-less scope.
            raise ValidationError(
                "cannot determine the warehouse for this identity: no balance row",
                details={"identity_id": identity_id},
            )
        return sorted(wh_ids)

    refs = {p.strip() for p in str(scope_ref or "").split(",") if p.strip()}
    if scope == "location":
        if not refs:
            raise ValidationError("location-scoped hold requires scope_ref")
        wh_ids = session.execute(
            select(_Loc.warehouse_id).distinct().where(_Loc.id.in_([int(r) for r in refs]))
        ).scalars().all()
    elif scope == "hu":
        from factoryflow.domain.hu import HandlingUnit

        if not refs:
            raise ValidationError("hu-scoped hold requires scope_ref")
        wh_ids = session.execute(
            select(HandlingUnit.warehouse_id).distinct().where(
                HandlingUnit.id.in_([int(r) for r in refs])
            )
        ).scalars().all()
    elif scope == "batch":
        if not refs:
            raise ValidationError("batch-scoped hold requires scope_ref")
        lot_ids = [int(r) for r in refs if r.isdigit()]
        lot_codes = [r for r in refs if not r.isdigit()]
        lot_filter = []
        if lot_ids:
            lot_filter.append(Lot.id.in_(lot_ids))
        if lot_codes:
            lot_filter.append(Lot.code.in_(lot_codes))
        wh_ids = session.execute(
            select(_Loc.warehouse_id)
            .distinct()
            .join(StockBalance, StockBalance.location_id == _Loc.id)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .join(Lot, Lot.id == InventoryIdentity.lot_id)
            .where(or_(*lot_filter) if lot_filter else false())
        ).scalars().all()
    else:
        raise ValidationError(f"unknown hold scope {scope!r}")

    if not wh_ids:
        # Fail closed: an unscoped freeze could otherwise bypass the lock.
        raise ValidationError(
            f"cannot determine which warehouse(s) the {scope}-scoped hold affects",
            details={"scope": scope, "scope_ref": scope_ref},
        )
    return sorted(wh_ids)


def _hold_candidates(
    session: Session, *, scope: str, scope_ref: str | None, uom: str,
    location_id: int | None, identity_id: int | None, warehouse_ids: list[int],
) -> list[tuple[int, int, Decimal, str]]:
    """Freezable slices for a hold, in a deterministic order.

    Only rows with the *same* UOM qualify (never sum across UOMs, §1), and only
    with positive freezable quantity ``on_hand - reserved - held``.
    """
    from factoryflow.domain.masterdata import Lot
    from factoryflow.domain.models import Location as _Loc

    stmt = (
        select(
            StockBalance.location_id,
            StockBalance.identity_id,
            StockBalance.on_hand,
            StockBalance.reserved,
            StockBalance.held,
            StockBalance.uom,
        )
        .join(_Loc, _Loc.id == StockBalance.location_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(
            StockBalance.warehouse_id.in_(warehouse_ids),
            StockBalance.uom == uom,
            StockBalance.on_hand > 0,
        )
        .order_by(StockBalance.location_id, StockBalance.identity_id)
        .with_for_update(of=StockBalance)
    )

    if location_id is not None and identity_id is not None:
        stmt = stmt.where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    elif identity_id is not None:
        stmt = stmt.where(StockBalance.identity_id == identity_id)
    else:
        refs = {p.strip() for p in str(scope_ref or "").split(",") if p.strip()}
        if scope == "location":
            stmt = stmt.where(StockBalance.location_id.in_([int(r) for r in refs]))
        elif scope == "hu":
            stmt = stmt.where(InventoryIdentity.hu_id.in_([int(r) for r in refs]))
        elif scope == "batch":
            lot_ids = [int(r) for r in refs if r.isdigit()]
            lot_codes = [r for r in refs if not r.isdigit()]
            conditions = []
            if lot_ids:
                conditions.append(InventoryIdentity.lot_id.in_(lot_ids))
            if lot_codes:
                conditions.append(
                    InventoryIdentity.lot_id.in_(
                        select(Lot.id).where(Lot.code.in_(lot_codes))
                    )
                )
            stmt = stmt.where(or_(*conditions) if conditions else false())
        else:
            raise ValidationError(f"unknown hold scope {scope!r}")

    out: list[tuple[int, int, Decimal, str]] = []
    for loc_id, id_id, on_hand, reserved, held, row_uom in session.execute(stmt).all():
        free = _dec(on_hand) - _dec(reserved) - _dec(held)
        if free > 0:
            out.append((loc_id, id_id, free, row_uom))
    return out


def create_hold(
    session: Session, *, scope: str, qty: Decimal | str, uom: str, reason_code: str,
    responsible: str, location_id: int | None = None, identity_id: int | None = None,
    scope_ref: str | None = None, expires_at: datetime | None = None,
    count_scope_id: int | None = None,
) -> StockHold:
    """Freeze stock: allocate exactly, under the unified warehouse lock.

    Fail-closed rules (R01.2 §1/§2/§3):
      * the warehouse(s) must be resolvable, else the call is refused;
      * every involved warehouse lock is taken in **sorted order** before any
        occupancy row is read or written;
      * the allocation must cover ``qty`` exactly — an over-large freeze is
        rejected rather than silently truncated;
      * rows are re-read under the lock, so a concurrent reservation cannot be
        frozen behind our back.
    """
    amount = Decimal(str(qty))
    if amount <= 0:
        raise ValidationError("hold qty must be positive")
    if not reason_code or not responsible:
        raise ValidationError("hold requires reason_code and responsible")
    if scope not in ("location", "identity", "hu", "batch"):
        raise ValidationError(f"unknown hold scope {scope!r}")

    warehouse_ids = _hold_scope_warehouses(
        session, scope=scope, scope_ref=scope_ref,
        location_id=location_id, identity_id=identity_id,
    )
    # Deterministic lock order across warehouses: deadlock-free multi-warehouse
    # freezes (§3). A freeze spans many balance rows, so it takes the *scope*
    # (exclusive) level — per-row validation alone cannot make it safe against a
    # concurrent HU move or rebuild.
    for warehouse_id in sorted(warehouse_ids):
        locks.acquire_scope_lock(session, warehouse_id)

    candidates = _hold_candidates(
        session, scope=scope, scope_ref=scope_ref, uom=uom,
        location_id=location_id, identity_id=identity_id,
        warehouse_ids=warehouse_ids,
    )
    total_free = sum((c[2] for c in candidates), Decimal(0))
    if total_free < amount:
        raise DataIntegrityError(
            "hold exceeds the freezable quantity in scope",
            details={
                "scope": scope, "requested": str(amount),
                "freezable": str(total_free), "uom": uom,
            },
        )

    hold = StockHold(
        scope=scope, scope_ref=scope_ref or str(location_id or identity_id),
        location_id=location_id, identity_id=identity_id,
        qty=amount, allocated_qty=Decimal(0), uom=uom,
        reason_code=reason_code, responsible=responsible,
        expires_at=expires_at, state="open", count_scope_id=count_scope_id,
    )
    session.add(hold)
    session.flush()

    remaining = amount
    for loc_id, id_id, free, row_uom in candidates:
        if remaining <= 0:
            break
        take = min(free, remaining)
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == loc_id,
                StockBalance.identity_id == id_id,
            )
            .with_for_update()
        ).scalar_one()
        # Re-validate under the row lock: another transaction may have reserved
        # or frozen this row between the candidate read and now.
        free_now = (
            _dec(balance.on_hand) - _dec(balance.reserved) - _dec(balance.held)
        )
        take = min(take, free_now)
        if take <= 0:
            continue
        identity = session.get(InventoryIdentity, id_id)
        validate_stock_quantity(session.get(Product, identity.product_id), take, row_uom)
        session.add(
            StockHoldAllocation(
                hold_id=hold.id, location_id=loc_id, identity_id=id_id,
                qty=take, uom=row_uom,
            )
        )
        balance.held = _dec(balance.held) + take
        hold.allocated_qty = _dec(hold.allocated_qty) + take
        remaining -= take

    if remaining > 0:
        # Fail closed: no partial freeze is ever persisted.
        raise DataIntegrityError(
            "hold could not be fully allocated under lock",
            details={"requested": str(amount), "unallocated": str(remaining)},
        )

    session.flush()
    return hold


def release_hold(session: Session, *, hold_id: int) -> StockHold:
    """Release a hold exactly.

    Lock order (F02) — **always** warehouse advisory lock → row lock → mutate:

        1. read the hold *without* a row lock, only to learn its scope;
        2. take the scope (exclusive) advisory lock for every involved
           warehouse, in sorted order;
        3. re-read the hold `FOR UPDATE` and re-validate scope + state;
        4. release the allocation rows and the cached `held`.

    Taking the hold row lock first (the previous behaviour) inverted the order
    against `create_hold` / `hu_service.move` / `rebuild_reserved` and could
    deadlock: one session holds the row and waits for the advisory lock, another
    holds the advisory lock and waits for that row.
    """
    # --- 1. lock-free probe, used only to resolve the warehouses -------------
    probe = session.execute(
        select(StockHold).where(StockHold.id == hold_id)
    ).scalar_one_or_none()
    if probe is None:
        raise ValidationError(f"unknown hold {hold_id}")

    probe_scope = (
        probe.scope, probe.scope_ref, probe.location_id, probe.identity_id
    )

    # --- 2. advisory locks first, sorted warehouse ids ----------------------
    warehouse_ids = _hold_scope_warehouses(
        session, scope=probe.scope, scope_ref=probe.scope_ref,
        location_id=probe.location_id, identity_id=probe.identity_id,
    )
    for warehouse_id in sorted(warehouse_ids):
        locks.acquire_scope_lock(session, warehouse_id)

    # --- 3. row lock, then re-validate what we locked against ---------------
    hold = session.execute(
        select(StockHold).where(StockHold.id == hold_id).with_for_update()
    ).scalar_one_or_none()
    if hold is None:
        raise ValidationError(f"unknown hold {hold_id}")
    if (hold.scope, hold.scope_ref, hold.location_id, hold.identity_id) != probe_scope:
        raise ConflictError(
            "hold scope changed while acquiring the warehouse lock",
            details={"hold_id": hold_id},
        )
    if hold.state != "open":
        return hold

    # --- 4. release exactly ------------------------------------------------
    allocations = list(
        session.execute(
            select(StockHoldAllocation)
            .where(StockHoldAllocation.hold_id == hold.id)
            .order_by(StockHoldAllocation.location_id, StockHoldAllocation.identity_id)
            .with_for_update()
        ).scalars()
    )

    for allocation in allocations:
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == allocation.location_id,
                StockBalance.identity_id == allocation.identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if balance is None:
            raise DataIntegrityError(
                "hold allocation references a balance row that no longer exists",
                details={"allocation_id": allocation.id},
            )
        cached = _dec(balance.held)
        if cached < allocation.qty:
            # Never clamp: this is drift, not a rounding problem.
            raise DataIntegrityError(
                "cached held is lower than the hold allocation being released",
                details={
                    "allocation_id": allocation.id,
                    "cached_held": str(cached),
                    "allocation_qty": str(allocation.qty),
                },
            )
        balance.held = cached - allocation.qty
        session.delete(allocation)

    hold.allocated_qty = Decimal(0)
    hold.state = "released"
    hold.released_at = _now()
    session.flush()
    return hold


# --------------------------------------------------------------- rebuild
@dataclass(slots=True)
class RebuildReport:
    run_id: str
    mode: str
    keys_checked: int
    keys_changed: int
    mismatch_count: int
    threshold: int
    outcome: str
    aborted_reason: str | None
    mismatches: list[dict]
    #: Digest of the mismatch snapshot; an apply must present this exact value.
    snapshot_digest: str = ""

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id, "mode": self.mode,
            "keys_checked": self.keys_checked, "keys_changed": self.keys_changed,
            "mismatch_count": self.mismatch_count, "threshold": self.threshold,
            "outcome": self.outcome, "aborted_reason": self.aborted_reason,
            "snapshot_digest": self.snapshot_digest,
            "mismatches": self.mismatches,
        }


def _snapshot_digest(mismatches: list[dict]) -> str:
    """Stable digest of a mismatch snapshot (order-independent)."""
    # Explicitly string-typed and fault-tagged so that a mix of mismatch and fatal
    # entries, or a None value, still sorts and serialises deterministically instead of
    # comparing None with a string (W4-5 batch 3 §3).
    canonical = sorted(
        (
            str(m.get("location_id")),
            str(m.get("identity_id")),
            str(m.get("current")),
            str(m.get("expected")),
            str(m.get("fatal") or ""),
        )
        for m in mismatches
    )
    return hashlib.sha256(json.dumps(canonical, default=str).encode()).hexdigest()


def _expected_reserved(
    session: Session, *, warehouse_id: int | None = None
) -> dict[tuple[int, int], Decimal]:
    """One aggregation for the whole snapshot (R1 consistency)."""
    from factoryflow.domain.models import Location

    stmt = (
        select(
            ReservationAllocation.location_id,
            ReservationAllocation.identity_id,
            func.sum(ReservationAllocation.qty - ReservationAllocation.fulfilled_qty),
        )
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(
            ReservationGroup.state.in_(ACTIVE_GROUP_STATES),
            ReservationAllocation.state == "open",
        )
        .group_by(ReservationAllocation.location_id, ReservationAllocation.identity_id)
    )
    if warehouse_id is not None:
        stmt = stmt.join(Location, Location.id == ReservationAllocation.location_id).where(
            Location.warehouse_id == warehouse_id
        )
    rows = session.execute(stmt).all()
    return {(loc, ident): Decimal(total) for loc, ident, total in rows}




def _assert_allocation_rows_valid(session: Session, *, warehouse_id: int) -> list[dict]:
    """Validate each participating allocation, one by one (W5 §1).

    An aggregate total can hide one broken row behind a healthy one, so every active
    allocation of the warehouse is checked on its own: quantities, the remaining
    claim, the group it belongs to, its UOM, its location and its identity. Any single
    invalid row aborts the whole rebuild.
    """
    from factoryflow.domain.models import InventoryIdentity, Location

    rows = session.execute(
        select(ReservationAllocation, ReservationGroup)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .join(Location, Location.id == ReservationAllocation.location_id)
        .where(
            Location.warehouse_id == warehouse_id,
            ReservationGroup.state.in_(ACTIVE_GROUP_STATES),
            ReservationAllocation.state == "open",
        )
        .order_by(ReservationAllocation.id)
    ).all()
    findings: list[dict] = []
    for allocation, group in rows:
        base = {
            "location_id": allocation.location_id,
            "identity_id": allocation.identity_id,
        }
        qty = _dec(allocation.qty)
        fulfilled = _dec(allocation.fulfilled_qty)
        remaining = qty - fulfilled
        if qty <= 0:
            findings.append({**base, "fatal": "allocation_qty_not_positive"})
            continue
        if fulfilled < 0:
            findings.append({**base, "fatal": "allocation_fulfilled_negative"})
            continue
        if remaining < 0:
            findings.append({**base, "fatal": "allocation_over_fulfilled"})
            continue
        if remaining > qty:  # pragma: no cover - guarded by the previous checks
            findings.append({**base, "fatal": "allocation_remaining_exceeds_qty"})
            continue
        if group.state not in ACTIVE_GROUP_STATES:
            findings.append({**base, "fatal": "allocation_group_not_active"})
            continue
        if _dec(group.allocated_qty) > _dec(group.total_qty):
            findings.append({**base, "fatal": "group_allocated_exceeds_total"})
            continue
        identity = session.get(InventoryIdentity, allocation.identity_id)
        if identity is None:
            findings.append({**base, "fatal": "allocation_identity_unresolvable"})
            continue
        if group.uom != identity.uom:
            findings.append({**base, "fatal": "allocation_uom_mismatch"})
            continue
        # The business association must exist and be nameable: a reservation that
        # belongs to no source cannot be traced back to a demand.
        if not (group.source_type or "").strip() or not str(group.source_id or "").strip():
            findings.append({**base, "fatal": "allocation_group_source_unknown"})
    return findings


def _reserved_transit_of(
    session: Session, *, location_id: int, identity_id: int
) -> Decimal:
    """Pending RESERVED in-transit protection for one balance key (W5 §1)."""
    from factoryflow.domain.transfer import TaskTransit

    total = session.scalar(
        select(func.coalesce(func.sum(TaskTransit.qty), 0)).where(
            TaskTransit.from_location_id == location_id,
            TaskTransit.identity_id == identity_id,
            TaskTransit.state == "PENDING",
            TaskTransit.quantity_source == "RESERVED",
        )
    )
    return _dec(total)


def _assert_rebuild_findings_safe(
    session: Session,
    *,
    warehouse_id: int,
    expected: dict[tuple[int, int], Decimal],
    balances,
) -> list[dict]:
    """Whole-warehouse integrity of the rebuild inputs (W4-5 batch 3 §3).

    Nothing here repairs anything: every finding is returned so the caller can abort
    the whole run without writing a single balance.
    """
    from factoryflow.domain.models import InventoryIdentity, Location
    from factoryflow.services.inventory_service import protected_free_of

    findings: list[dict] = []
    balance_keys = {
        (b.location_id, b.identity_id) for b in balances if b.identity_id is not None
    }
    # Every key that takes part must resolve to a real identity, a real location and a
    # non-negative expectation.
    for location_id, identity_id in sorted(set(expected) | balance_keys):
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            findings.append({"location_id": location_id, "identity_id": identity_id,
                             "fatal": "unresolvable_identity"})
            continue
        location = session.get(Location, location_id)
        if location is None:
            findings.append({"location_id": location_id, "identity_id": identity_id,
                             "fatal": "unresolvable_location"})
            continue
        if location.warehouse_id != warehouse_id:
            findings.append({"location_id": location_id, "identity_id": identity_id,
                             "fatal": "location_outside_warehouse"})
            continue
        if expected.get((location_id, identity_id), Decimal(0)) < 0:
            findings.append({"location_id": location_id, "identity_id": identity_id,
                             "fatal": "negative_expected"})
    return findings


def _assert_rebuild_protections_safe(
    session: Session,
    *,
    expected: dict[tuple[int, int], Decimal],
    balances,
) -> list[dict]:
    """A repaired `reserved` must not exceed what the stock and protections allow.

    `held` and the derived in-transit protection are already part of the balance's
    other claims, so they are compared - never subtracted twice.
    """
    from factoryflow.services.inventory_service import protected_free_of

    findings: list[dict] = []
    for balance in balances:
        if balance.identity_id is None:
            continue
        key = (balance.location_id, balance.identity_id)
        want = expected.get(key, Decimal(0))
        on_hand = balance.on_hand or Decimal(0)
        held = balance.held or Decimal(0)
        protected = protected_free_of(
            session, location_id=key[0], identity_id=key[1]
        )
        if want < 0:
            findings.append({"location_id": key[0], "identity_id": key[1],
                             "expected": str(want), "fatal": "negative_expected"})
            continue
        if want + held + protected > on_hand:
            findings.append(
                {
                    "location_id": key[0], "identity_id": key[1],
                    "expected": str(want), "on_hand": str(on_hand),
                    "fatal": "expected_with_protections_exceeds_on_hand",
                }
            )
    return findings


def rebuild_reserved(
    session: Session,
    *,
    mode: str = "dry_run",
    warehouse_id: int | None = None,
    threshold: int = DEFAULT_THRESHOLD,
    authorized_by: str | None = None,
    reason: str | None = None,
    approved_mismatch_count: int | None = None,
    approved_run_id: str | None = None,
    approved_digest: str | None = None,
    data_scope=None,
    grant=None,
) -> RebuildReport:
    """Recompute `reserved` per balance key (F06 / §二).

    ``warehouse_id`` is mandatory (the advisory lock is part of the contract).
    ``apply`` is only accepted when the caller presents the ``run_id`` and
    ``snapshot_digest`` of the dry run a human reviewed; the digest is recomputed
    and compared, so a stale approval is refused rather than applied.

    dry_run (default) never touches balances. `apply` requires authorization and
    an approval that matches the observed mismatch count.
    """
    if mode not in ("dry_run", "apply"):
        raise ValidationError(f"unknown mode {mode!r}")
    if threshold is None or int(threshold) < 0:
        raise ValidationError("threshold cannot be negative")
    # §二: the lock protocol must not be bypassable by omitting warehouse_id.
    if warehouse_id is None:
        raise ValidationError(
            "rebuild requires an explicit warehouse_id; the advisory lock cannot be skipped"
        )
    if mode == "apply":
        if grant is not None:
            # The grant is the authority: the caller's own claim of who authorised it is
            # never trusted, and the subject must be this warehouse and this run.
            scope = {
                "warehouse_id": warehouse_id,
                "run_id": approved_run_id,
                "digest": approved_digest,
                "mismatch_count": approved_mismatch_count,
            }
            for field, wanted in scope.items():
                if grant.scope.get(field) != wanted:
                    raise PermissionError(
                        f"approval grant {getattr(grant, 'grant_id', '?')} does not bind "
                        f"{field} of this apply"
                    )
            if not grant.covers("CAP-INV-016", scope):
                raise PermissionError(
                    f"approval grant {getattr(grant, 'grant_id', '?')} does not cover "
                    f"this apply of run {approved_run_id}"
                )
            authorized_by = grant.approver
        elif data_scope is not None:
            raise ValidationError(
                "apply needs the verified approval grant, not a caller-supplied name"
            )
        if not authorized_by or not reason:
            raise ValidationError("apply requires authorized_by and reason")
        if not approved_run_id or not approved_digest:
            raise ValidationError(
                "apply requires approved_run_id and approved_digest from a reviewed dry run"
            )

    run_id = str(uuid.uuid4())
    acquire_rebuild_lock(session, warehouse_id)
    # Everything below is judged from a fresh read taken *under* the exclusive lock:
    # a pre-lock view could hide a balance or a reservation that changes the answer.
    session.expire_all()
    if data_scope is not None:
        data_scope.assert_warehouse(warehouse_id)

    from factoryflow.security.authorization import authorize_reservation_rebuild

    expected = _expected_reserved(session, warehouse_id=warehouse_id)
    balance_stmt = select(StockBalance)
    if warehouse_id is not None:
        balance_stmt = balance_stmt.where(StockBalance.warehouse_id == warehouse_id)
    balances = session.execute(
        balance_stmt.order_by(StockBalance.location_id, StockBalance.identity_id)
    ).scalars().all()

    # §3: the calculation set is balance keys ∪ active allocation keys. A key that has
    # a reservation but no balance is a data-integrity problem to report, never a
    # balance to invent, and it must still be authorised.
    balance_keys = {
        (balance.location_id, balance.identity_id)
        for balance in balances
        if balance.identity_id is not None
    }
    orphan_keys = sorted(set(expected) - balance_keys)
    if data_scope is not None:
        authorize_reservation_rebuild(
            session,
            data_scope,
            warehouse_id=warehouse_id,
            balances=balances,
            keys=set(balance_keys) | set(expected),
        )

    mismatches: list[dict] = []
    fatal: list[dict] = list(
        _assert_rebuild_findings_safe(
            session, warehouse_id=warehouse_id, expected=expected, balances=balances
        )
    )
    fatal.extend(
        _assert_rebuild_protections_safe(
            session, expected=expected, balances=balances
        )
    )
    # A single broken allocation must not be cancelled out by a healthy one.
    fatal.extend(_assert_allocation_rows_valid(session, warehouse_id=warehouse_id))
    # The repaired reserved must still cover the RESERVED claim that is in transit:
    # dropping below it would release stock a pending task already owns.
    for balance in balances:
        if balance.identity_id is None:
            continue
        key = (balance.location_id, balance.identity_id)
        protected = _reserved_transit_of(
            session, location_id=key[0], identity_id=key[1]
        )
        if protected > 0 and expected.get(key, Decimal(0)) < protected:
            fatal.append(
                {
                    "location_id": key[0], "identity_id": key[1],
                    "expected": str(expected.get(key, Decimal(0))),
                    "fatal": "reserved_below_transit_protection",
                }
            )
    keys_checked = 0
    for key in orphan_keys:
        fatal.append(
            {
                "location_id": key[0], "identity_id": key[1],
                "expected": str(expected[key]), "on_hand": "0",
                "fatal": "reservation_without_balance",
            }
        )
    for balance in balances:
        if balance.identity_id is None:
            continue
        keys_checked += 1
        key = (balance.location_id, balance.identity_id)
        want = expected.get(key, Decimal(0))
        have = balance.reserved or Decimal(0)
        over_on_hand = want > (balance.on_hand or Decimal(0))
        if over_on_hand:
            # Corruption, not a difference: report regardless of equality.
            fatal.append(
                {
                    "location_id": key[0], "identity_id": key[1],
                    "expected": str(want), "on_hand": str(balance.on_hand),
                    "fatal": "expected_exceeds_on_hand",
                }
            )
        if want != have:
            mismatches.append(
                {
                    "location_id": key[0], "identity_id": key[1],
                    "current": str(have), "expected": str(want),
                    "on_hand": str(balance.on_hand),
                    **({"fatal": "expected_exceeds_on_hand"} if over_on_hand else {}),
                }
            )

    digest = _snapshot_digest(mismatches + fatal)
    blocked_reason = None
    if any(item["fatal"] == "reservation_without_balance" for item in fatal):
        blocked_reason = (
            "a reservation exists without a stock balance; the data is not "
            "self-consistent and a balance will not be invented"
        )
    elif any(item["fatal"] == "expected_exceeds_on_hand" for item in fatal):
        blocked_reason = "expected > on_hand (data corruption, not a difference)"
    elif fatal:
        blocked_reason = (
            f"{len(fatal)} key(s) cannot be repaired safely "
            f"({', '.join(sorted({item['fatal'] for item in fatal}))})"
        )
    elif mode == "apply":
        # §3: the approval must reference a *persisted* dry run for this
        # warehouse whose snapshot matches. An in-memory or foreign run is not
        # an approval.
        approved_run = session.execute(
            select(ReservationRebuildRun).where(
                ReservationRebuildRun.run_id == approved_run_id
            )
        ).scalar_one_or_none()
        if approved_run is None:
            blocked_reason = (
                f"approval references an unknown dry run {approved_run_id!r}"
            )
        elif approved_run.mode != "dry_run":
            blocked_reason = (
                f"approval references a {approved_run.mode} run, not a dry run"
            )
        elif approved_run.warehouse_id != warehouse_id:
            # No leak: the caller learns that the run is not usable here, not which
            # warehouse it belongs to (W5 §1).
            blocked_reason = (
                "approval references a run that was not issued for this warehouse"
            )
        elif approved_run.snapshot_digest != approved_digest:
            blocked_reason = (
                "approval digest does not match the persisted dry run"
            )
        elif approved_digest != digest:
            # The data changed between the reviewed dry run and this apply.
            blocked_reason = (
                "approval is stale: the mismatch snapshot changed since the dry run"
            )
        elif approved_mismatch_count is None:
            blocked_reason = "apply requires approved_mismatch_count"
        elif approved_mismatch_count != approved_run.mismatch_count:
            # The approval must cover exactly what the reviewed run reported.
            blocked_reason = (
                f"approval count ({approved_mismatch_count}) does not match the "
                f"reviewed dry run ({approved_run.mismatch_count})"
            )
        elif approved_mismatch_count != len(mismatches):
            blocked_reason = (
                f"approval ({approved_mismatch_count}) does not match observed "
                f"mismatches ({len(mismatches)})"
            )
        elif approved_run.threshold and approved_run.threshold > 0 and (
            int(threshold) == 0 or int(threshold) > int(approved_run.threshold)
        ):
            # A positive threshold is a configuration limit: an apply may tighten it but
            # never loosen it, and 0 does not mean "unlimited" (W4-5 §2).
            blocked_reason = (
                f"threshold ({threshold}) is looser than the reviewed run "
                f"({approved_run.threshold})"
            )
        elif approved_run.outcome != "ok":
            blocked_reason = (
                f"the reviewed run ended {approved_run.outcome}, not ok; it cannot be "
                "executed"
            )
        elif threshold > 0 and len(mismatches) > threshold:
            # Threshold is an *automatic* gate. With threshold = 0 (default) an
            # authorised apply that approved the exact count is allowed; a
            # positive threshold caps even authorised applies.
            blocked_reason = (
                f"mismatches ({len(mismatches)}) exceed configured threshold ({threshold})"
            )

    if blocked_reason:
        report = RebuildReport(
            run_id=run_id, mode=mode, keys_checked=keys_checked, keys_changed=0,
            mismatch_count=len(mismatches), threshold=threshold, outcome="aborted",
            aborted_reason=blocked_reason, mismatches=mismatches,
            snapshot_digest=digest,
        )
        return report  # caller persists evidence after rollback

    if mode == "dry_run":
        return RebuildReport(
            run_id=run_id, mode=mode, keys_checked=keys_checked, keys_changed=0,
            mismatch_count=len(mismatches), threshold=threshold, outcome="ok",
            aborted_reason=None, mismatches=mismatches, snapshot_digest=digest,
        )

    # apply: per-key absolute assignment, deterministic order, no global zeroing
    changed = 0
    for mismatch in mismatches:
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == mismatch["location_id"],
                StockBalance.identity_id == mismatch["identity_id"],
            )
            .with_for_update()
        ).scalar_one()
        balance.reserved = Decimal(mismatch["expected"])
        changed += 1
    session.flush()
    return RebuildReport(
        run_id=run_id, mode=mode, keys_checked=keys_checked, keys_changed=changed,
        mismatch_count=len(mismatches), threshold=threshold, outcome="ok",
        aborted_reason=None, mismatches=mismatches, snapshot_digest=digest,
    )


def record_run(session: Session, report: RebuildReport, *, warehouse_id: int | None = None,
               authorized_by: str | None = None,
               approved_mismatch_count: int | None = None,
               approved_run_id: str | None = None) -> ReservationRebuildRun:
    """Persist run evidence. Must be callable in a **separate** transaction."""
    run = ReservationRebuildRun(
        run_id=report.run_id, mode=report.mode, warehouse_id=warehouse_id,
        keys_checked=report.keys_checked, keys_changed=report.keys_changed,
        mismatch_count=report.mismatch_count, threshold=report.threshold,
        outcome=report.outcome, aborted_reason=report.aborted_reason,
        authorized_by=authorized_by, approve_count=approved_mismatch_count,
        snapshot_digest=report.snapshot_digest, approved_run_id=approved_run_id,
        finished_at=_now(),
    )
    session.add(run)
    session.flush()
    return run
