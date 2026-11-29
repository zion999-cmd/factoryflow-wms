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

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from factoryflow.domain.models import InventoryIdentity, StockBalance
from factoryflow.domain.reservation import (
    ACTIVE_GROUP_STATES,
    ReservationAllocation,
    ReservationCommand,
    ReservationGroup,
    ReservationRebuildRun,
    StockHold,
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
) -> ReservationGroup:
    """Allocate `qty` across as many balance keys as needed (F05 multi-balance).

    The group is the demand line's attempt; allocations are the per-balance
    slices. `reserved` is increased on each balance in the same transaction.
    """
    wanted = Decimal(str(qty))
    if wanted <= 0:
        raise ValidationError("reservation qty must be positive")

    hash_ = _payload_hash(
        source_type=source_type, source_id=source_id, source_line=source_line,
        product_id=product_id, qty=str(wanted), uom=uom,
    )
    existing_cmd = session.execute(
        select(ReservationCommand).where(ReservationCommand.command_ref == command_ref)
    ).scalar_one_or_none()
    if existing_cmd is not None:
        if existing_cmd.payload_hash != hash_:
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

    candidates = inventory_service.candidates(
        session, warehouse_id=warehouse_id, product_id=product_id,
        qty=wanted, owner_id=owner_id, lot_code=lot_code,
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
            ).with_for_update()
        ).scalar_one()
        # Re-check under the lock: the candidate list was read before other
        # transactions committed, so the true allocatable may be smaller now.
        available_now = (
            (balance.on_hand or Decimal(0))
            - (balance.reserved or Decimal(0))
            - (balance.held or Decimal(0))
        )
        take = min(take, available_now)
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
def create_hold(
    session: Session, *, scope: str, qty: Decimal | str, uom: str, reason_code: str,
    responsible: str, location_id: int | None = None, identity_id: int | None = None,
    scope_ref: str | None = None, expires_at: datetime | None = None,
) -> StockHold:
    amount = Decimal(str(qty))
    if amount <= 0:
        raise ValidationError("hold qty must be positive")
    if not reason_code or not responsible:
        raise ValidationError("hold requires reason_code and responsible")
    ref = scope_ref or str(location_id or identity_id)

    # Validate BEFORE inserting: a rejected hold must not leave a row behind,
    # even if the caller forgets to roll back.
    balance = None
    if location_id is not None and identity_id is not None:
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if balance is None:
            raise DataIntegrityError("hold target has no balance row")
        on_hand = balance.on_hand or Decimal(0)
        reserved = balance.reserved or Decimal(0)
        new_held = (balance.held or Decimal(0)) + amount
        # §2: the claim is reserved + held, not held alone. Freezing stock that
        # is already promised to an order would double-book it.
        if reserved + new_held > on_hand:
            raise DataIntegrityError(
                "hold would exceed on-hand once reserved stock is counted",
                details={
                    "on_hand": str(on_hand),
                    "reserved": str(reserved),
                    "held": str(balance.held or Decimal(0)),
                    "requested": str(amount),
                    "required": str(reserved + new_held),
                },
            )

    hold = StockHold(
        scope=scope, scope_ref=ref, location_id=location_id, identity_id=identity_id,
        qty=amount, uom=uom, reason_code=reason_code, responsible=responsible,
        expires_at=expires_at, state="open",
    )
    session.add(hold)
    if balance is not None:
        balance.held = (balance.held or Decimal(0)) + amount
    session.flush()
    return hold


def release_hold(session: Session, *, hold_id: int) -> StockHold:
    hold = session.execute(
        select(StockHold).where(StockHold.id == hold_id).with_for_update()
    ).scalar_one_or_none()
    if hold is None:
        raise ValidationError(f"unknown hold {hold_id}")
    if hold.state != "open":
        return hold
    if hold.location_id is not None and hold.identity_id is not None:
        balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == hold.location_id,
                StockBalance.identity_id == hold.identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if balance is None:
            raise DataIntegrityError(
                "hold references a balance row that no longer exists",
                details={"hold_id": hold.id, "location_id": hold.location_id,
                         "identity_id": hold.identity_id},
            )
        # Never clamp: a hold larger than the cached `held` is a data defect.
        cached = balance.held or Decimal(0)
        if cached < hold.qty:
            raise DataIntegrityError(
                "cached held is lower than the hold being released",
                details={"hold_id": hold.id, "cached_held": str(cached),
                         "hold_qty": str(hold.qty)},
            )
        balance.held = cached - hold.qty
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
    canonical = sorted(
        (
            m.get("location_id"),
            m.get("identity_id"),
            m.get("current"),
            m.get("expected"),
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
    # §二: the lock protocol must not be bypassable by omitting warehouse_id.
    if warehouse_id is None:
        raise ValidationError(
            "rebuild requires an explicit warehouse_id; the advisory lock cannot be skipped"
        )
    if mode == "apply":
        if not authorized_by or not reason:
            raise ValidationError("apply requires authorized_by and reason")
        if not approved_run_id or not approved_digest:
            raise ValidationError(
                "apply requires approved_run_id and approved_digest from a reviewed dry run"
            )

    run_id = str(uuid.uuid4())
    acquire_rebuild_lock(session, warehouse_id)

    expected = _expected_reserved(session, warehouse_id=warehouse_id)
    balance_stmt = select(StockBalance)
    if warehouse_id is not None:
        balance_stmt = balance_stmt.where(StockBalance.warehouse_id == warehouse_id)
    balances = session.execute(
        balance_stmt.order_by(StockBalance.location_id, StockBalance.identity_id)
    ).scalars().all()

    mismatches: list[dict] = []
    fatal: list[dict] = []
    keys_checked = 0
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

    digest = _snapshot_digest(mismatches)
    blocked_reason = None
    if fatal:
        blocked_reason = "expected > on_hand (data corruption, not a difference)"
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
            blocked_reason = (
                "approval was issued for a different warehouse "
                f"({approved_run.warehouse_id} != {warehouse_id})"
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
