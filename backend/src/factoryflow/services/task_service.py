"""Warehouse tasks and the putaway loop (P0004.2-B §2).

The business shape this file is written against:

  * **Receiving puts stock on the dock; putaway is what moves it to storage.**
    A receipt produces `putaway_demand` rows; a task is created from them; the
    task moves the stock and closes the demand. Nothing skips the task.
  * **Suggested ≠ actual** (CAP-PA-002). The system recommends a location at
    creation; the operator may choose another one when confirming. Both are
    kept, so the recommendation can be judged afterwards.
  * **Confirmed ≠ posted** (CAP-TASK-003). Confirming records "the pallet is on
    the rack"; posting records "the ledger moved". Between the two the task can
    still be cancelled, and nothing in the stock has changed yet.
  * **Executor-neutral** (D0004). The task says what to move; it never says
    whether a person, a forklift or an AGV did it. Assignment is free text and
    the Core does not branch on it.
  * **One stock engine.** Posting goes through `post()`; a whole-HU move goes
    through `hu_service.move()` (which itself posts, relocates reservations and
    frozen quantity, and updates the HU position). This module never writes
    `stock_ledger` or `stock_balance` directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.audit.service import record_audit
from factoryflow.domain.errors import ConflictError, DomainError, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import PutawayDemand, Receipt, ReceiptLine
from factoryflow.domain.masterdata import Lot, StorageStack
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.errors import EquipmentError
from factoryflow.domain.task import (
    TASK_CANCELLABLE,
    TASK_OPEN,
    TaskEvidence,
    TaskExecution,
    TaskLine,
    WarehouseTask,
)
from factoryflow.services import hu_service, masterdata_service
from factoryflow.services.locks import acquire_scope_lock, acquire_write_lock

#: Location kinds that can receive putaway stock. Docks/staging are sources, not
#: destinations, and `in_transit` is a logical bucket, never a physical slot.
STORAGE_KINDS = ("bulk", "shelf", "pickface")
#: A pick task's destination is a staging position, not a storage slot: that is what the outbound
#: service validated when it created the task (`_assert_staging_location`). Applying the putaway
#: rule to it refused every legitimate pick confirmation.
PICK_DESTINATION_KINDS = ("staging", "dock")


class TaskStateError(ConflictError):
    """An illegal task transition was requested."""

    code = "TASK_STATE_INVALID"


class PlacementError(DomainError):
    """The destination cannot hold this stock (capacity, mixing, reachability)."""

    code = "PLACEMENT_VIOLATION"


@dataclass(frozen=True, slots=True)
class SuggestedPlacement:
    location_id: int
    code: str
    reason: str
    basis: dict | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "created": ("assigned", "in_progress", "cancelled"),
    "assigned": ("in_progress", "cancelled"),
    "in_progress": ("confirmed", "cancelled"),
    "confirmed": ("posted", "in_progress", "cancelled"),
    "posted": ("closed",),
    "closed": (),
    "cancelled": (),
}


def _transition(task: WarehouseTask, target: str) -> None:
    if target == task.state:
        return
    # Only VAS can be cancelled here after a floor exception without transit recovery.
    cancel_vas = task.kind == "vas" and task.state == "exception" and target == "cancelled"
    if not cancel_vas and target not in _TRANSITIONS.get(task.state, ()):
        raise TaskStateError(
            f"task {task.task_no} cannot move {task.state!r} → {target!r}"
        )
    task.state = target


# ---------------------------------------------------------------------------
# placement policy
# ---------------------------------------------------------------------------


def _location_occupancy(session: Session, location_id: int) -> Decimal:
    return _dec(
        session.scalar(
            select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
                StockBalance.location_id == location_id
            )
        )
        or 0
    )


def _mixing_allows(
    session: Session,
    *,
    location: Location,
    identities: InventoryIdentity | Iterable[InventoryIdentity],
    hu_id: int | None = None,
) -> bool:
    """Does this location's mixing policy allow the arriving stock?

    `identities` is the **whole set** that arrives together. A pallet carrying
    LOT-A and LOT-B is two identities, so it must satisfy `single_batch` on its
    own — otherwise a two-lot pallet would be accepted into a single-lot bin just
    because the line being validated happened to be one lot (P0004.2-C §0).
    """
    incoming = [identities] if isinstance(identities, InventoryIdentity) else list(identities)
    if not incoming:
        return True
    policy = (location.mixing or "mixed").lower()

    # The arriving set is internally consistent only if the policy tolerates it.
    if policy == "single_sku" and len({i.product_id for i in incoming}) > 1:
        return False
    if policy == "single_batch" and len({i.lot_id for i in incoming}) > 1:
        return False
    if policy == "mixed":
        return True

    rows = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(
            StockBalance.location_id == location.id,
            StockBalance.on_hand > 0,
        )
    ).all()
    if not rows:
        return True
    existing = [ident for _balance, ident in rows]

    if policy == "single_sku":
        products = {i.product_id for i in existing} | {i.product_id for i in incoming}
        return len(products) <= 1
    if policy == "single_batch":
        lots = {i.lot_id for i in existing} | {i.lot_id for i in incoming}
        return len(lots) <= 1
    return True


def _capacity_allows(
    session: Session, *, location: Location, qty: Decimal
) -> tuple[bool, str]:
    if location.capacity is None:
        return True, ""
    occupied = _location_occupancy(session, location.id)
    capacity = _dec(location.capacity)
    if occupied + qty > capacity:
        return False, (
            f"location {location.code} holds {occupied} of {capacity} "
            f"{location.capacity_uom or ''}; {qty} more does not fit"
        ).strip()
    return True, ""


def suggest_placement(
    session: Session,
    *,
    warehouse_id: int,
    identity: InventoryIdentity,
    qty: Decimal,
    exclude_location_ids: Iterable[int] = (),
) -> SuggestedPlacement | None:
    """Best storage location for this identity, or None when nothing fits.

    Ordered by: empty locations first, then pick_sequence, then code — the same
    "put it away where picking will find it" instinct Q7 uses, minus its
    site-specific rules.
    """
    from factoryflow.services import resource_service, slotting_service

    hu = session.get(HandlingUnit, identity.hu_id) if identity.hu_id is not None else None
    contents = [identity]
    if hu is not None:
        load = session.execute(select(InventoryIdentity, StockBalance.on_hand)
                               .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
                               .where(InventoryIdentity.hu_id == hu.id, StockBalance.on_hand > 0)).all()
        if not load or any(item.owner_id != identity.owner_id for item, _ in load):
            return None
        contents = [item for item, _ in load]
        qty = sum(amount for _, amount in load)

    # The recommendation the business actually sees is the scored one: legality first,
    # then the configured strategy. If the strategy layer is unavailable for any reason,
    # the plain deterministic ordering below still applies.
    try:
        scored = slotting_service.recommend(
            session, warehouse_id=warehouse_id, product_id=identity.product_id,
            owner_id=identity.owner_id, qty=qty, uom=identity.uom, lot_id=identity.lot_id,
            limit=1, hu=hu, exclude_location_ids=exclude_location_ids,
        )
    except Exception:  # noqa: BLE001 - a broken strategy must not block putaway
        import os
        if os.environ.get("FFWMS_DEBUG_STRATEGY"):
            raise
        scored = {"recommended": None}
    recommended = scored.get("recommended")
    if recommended is not None and recommended["location_id"] not in set(exclude_location_ids):
        location = session.get(Location, recommended["location_id"])
        if (location is not None and location.kind in STORAGE_KINDS and
                _mixing_allows(session, location=location, identities=contents)):
            ok, _ = _capacity_allows(session, location=location, qty=qty)
            if ok and masterdata_service.location_is_allocatable(session, location):
                reason = "; ".join(recommended.get("explanation") or []) or "strategy score"
                return SuggestedPlacement(location_id=location.id, code=location.code,
                                          reason=f"strategy: {reason}", basis={
                                              "route": recommended.get("route"),
                                              "scoring": scored.get("strategy"),
                                          })

    excluded = set(exclude_location_ids)
    # The suggester knows the real load (quantity and unit), so the physical filter can
    # evaluate capacity instead of refusing every capacity-limited location as "unknown".
    physical_ok = {
        item["location_id"] for item in resource_service.legal_candidates(
            session, warehouse_id=warehouse_id,
            product_id=identity.product_id, owner_id=identity.owner_id,
            qty=qty, uom=identity.uom, hu=hu,
        )
    }
    stmt = (
        select(Location)
        .where(
            Location.warehouse_id == warehouse_id,
            Location.active.is_(True),
            Location.kind.in_(STORAGE_KINDS),
        )
        .order_by(Location.pick_sequence, Location.code)
    )
    best: SuggestedPlacement | None = None
    best_occupied: Decimal | None = None
    for location in session.scalars(stmt).all():
        if location.id in excluded or location.id not in physical_ok:
            continue
        if not masterdata_service.location_is_allocatable(session, location):
            continue
        if not _mixing_allows(session, location=location, identities=contents):
            continue
        ok, _ = _capacity_allows(session, location=location, qty=qty)
        if not ok:
            continue
        occupied = _location_occupancy(session, location.id)
        if best_occupied is None or occupied < best_occupied:
            best = SuggestedPlacement(
                location_id=location.id,
                code=location.code,
                reason="empty locations first, then pick_sequence" if occupied == 0
                else "consolidate with existing stock",
            )
            best_occupied = occupied
            if occupied == 0:
                break
    return best


# ---------------------------------------------------------------------------
# task creation from putaway demand
# ---------------------------------------------------------------------------


#: Task states in which a task still legitimately holds its demand claim.
#: Reuses the domain state definition (`TASK_OPEN`) instead of a drifting copy, so
#: paused, exception and partially_posted keep their claims implicitly.
LIVE_TASK_STATES = TASK_OPEN


def demand_claiming_tasks(session: Session, demand_id: int) -> list[int]:
    """Task ids that currently claim this putaway demand.

    The demand table has no claimant column (D-7: the claim is expressed by
    `TaskLine.putaway_demand_id`), so the *current* claimant is derived from the
    live task lines that reference it. A stale reference left on a cancelled or
    closed task is therefore not mistaken for a live claim (RP-01 W4-2B.1).
    """
    from factoryflow.domain.task import TaskLine, WarehouseTask

    return sorted(
        {
            row
            for row in session.execute(
                select(WarehouseTask.id)
                .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
                .where(
                    TaskLine.putaway_demand_id == demand_id,
                    WarehouseTask.state.in_(LIVE_TASK_STATES),
                )
            ).scalars()
        }
    )


def _next_task_no(session: Session, prefix: str, receipt_no: str) -> str:
    """A unique, readable task number that keeps the receipt traceable (F-02).

    The historical form `<prefix>-<receipt_no>-<n>` is kept; when that number is
    already taken (e.g. the previous task for this receipt was cancelled and the
    demand is being claimed again) `n` advances instead of colliding, so history is
    never deleted and the unique constraint is never touched. Callers hold the
    warehouse write lock for the surrounding transaction, so two concurrent
    generations cannot pick the same `n` for the same receipt.
    """
    base = f"{prefix}-{receipt_no}"
    if len(base) > 52:
        base = base[:35] + "-" + sha256(base.encode()).hexdigest()[:16]
    taken = set(
        session.scalars(
            select(WarehouseTask.task_no).where(
                WarehouseTask.task_no.like(f"{base}-%")
            )
        ).all()
    )
    counter = 1
    while f"{base}-{counter}" in taken:
        counter += 1
    return f"{base}-{counter}"


def _assert_own_demand_claims(session: Session, task: WarehouseTask) -> None:
    """Refuse if any demand this task would release is claimed by another live task.

    Judged on the *current* claimant set, so paused / exception / partially_posted
    claimants keep their demand (F01.1) and cancelled history does not block a
    legitimate re-claim. Raises before any cancellation side effect (F01.2).
    """
    for line in task.lines:
        if line.putaway_demand_id is None:
            continue
        claimants = [
            task_id
            for task_id in demand_claiming_tasks(session, line.putaway_demand_id)
            if task_id != task.id
        ]
        if claimants:
            raise TaskStateError(
                f"demand {line.putaway_demand_id} is currently claimed by task "
                f"{claimants[0]}; cancelling this task must not release it"
            )


def create_putaway_tasks(
    session: Session,
    *,
    warehouse_id: int,
    demand_ids: Iterable[int] | None = None,
    actor: str = "system",
    task_no_prefix: str = "PUT",
    scope=None,
) -> list[WarehouseTask]:
    """Turn pending receiving demand into putaway work.

    One task per receipt, one line per demand piece. Nothing is claimed twice:
    the demand row is moved to `claimed` in the same transaction.
    """
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")

    # W4-2B.3 F02: serialise the whole claim transaction for this warehouse.
    #
    # `acquire_write_lock` is SHARED (many writers may proceed), so it cannot stop
    # two generators from reading the same pending demand or from picking the same
    # task number. The EXCLUSIVE scope lock is the existing mechanism for
    # "an effect spanning many rows cannot be protected row by row", and it is taken
    # *before* the candidate query, so it covers: reading the pending demands,
    # claiming them, and allocating the task numbers. Lock order is a single
    # advisory key per warehouse - the same one every other occupancy path uses -
    # so there is no second lock to acquire in the opposite order (no deadlock).
    acquire_scope_lock(session, warehouse_id)

    session.flush()
    session.expire_all()
    requested = list(demand_ids) if demand_ids is not None else None
    stmt = select(PutawayDemand).where(
        PutawayDemand.warehouse_id == warehouse_id,
        PutawayDemand.state == "pending",
    )
    if requested is not None:
        stmt = stmt.where(PutawayDemand.id.in_(requested))
    # Row locks on the demands themselves: belt-and-braces under the advisory lock,
    # and it also documents the row set the claim is about to mutate.
    demands = session.scalars(
        stmt.order_by(PutawayDemand.id).with_for_update().execution_options(populate_existing=True)
    ).all()
    if not demands:
        return []

    if scope is not None:
        # W4-2B.4: authorise the *actual* candidate set under the lock. The caller's
        # earlier check may have seen fewer demands (another transaction can return a
        # claim to pending while this one waits), so the set is re-authorised here,
        # immediately before any mutation. Fail-closed: any unauthorised row refuses
        # the whole batch.
        from factoryflow.security.authorization import authorize_putaway_demand_rows

        authorize_putaway_demand_rows(session, scope, demands)

    if requested is not None and len(requested) != len(demands):
        raise ConflictError("部分需求重复或已不在当前待上架队列，请刷新后重新选择。")

    from factoryflow.services.flow_receipts import check_work
    check_work(session, demands)
    by_receipt: dict[int, list[PutawayDemand]] = {}
    for demand in demands:
        by_receipt.setdefault(demand.receipt_id, []).append(demand)

    created: list[WarehouseTask] = []
    for receipt_id, pieces in by_receipt.items():
        receipt = session.get(Receipt, receipt_id)
        if receipt is None:  # pragma: no cover - FK guarantees it
            continue
        task = WarehouseTask(
            task_no=_next_task_no(session, task_no_prefix, receipt.receipt_no),
            kind="putaway",
            warehouse_id=warehouse_id,
            state="created",
            source_type="receipt",
            source_id=str(receipt_id),
            note=f"putaway for receipt {receipt.receipt_no}",
        )
        session.add(task)
        session.flush()

        line_no = 0
        for demand in pieces:
            identity = session.get(InventoryIdentity, demand.identity_id)
            if identity is None:  # pragma: no cover - FK guarantees it
                continue
            line_no += 1
            suggestion = suggest_placement(
                session,
                warehouse_id=warehouse_id,
                identity=identity,
                qty=demand.qty,
                exclude_location_ids={demand.location_id},
            )
            session.add(
                TaskLine(
                    task_id=task.id,
                    line_no=line_no,
                    product_id=identity.product_id,
                    identity_id=identity.id,
                    hu_id=demand.hu_id,
                    qty=demand.qty,
                    uom=demand.uom,
                    from_location_id=demand.location_id,
                    suggested_location_id=suggestion.location_id if suggestion else None,
                    state="pending",
                    confirmed_qty=Decimal(0),
                    posted_qty=Decimal(0),
                    putaway_demand_id=demand.id,
                )
            )
            if suggestion and suggestion.basis:
                basis = suggestion.basis
                if basis["route"] or (basis["scoring"] or {}).get("enabled"):
                    from factoryflow.services import strategy_evidence
                    strategy_evidence.record(
                        session, "putaway_references", dict(warehouse_id=warehouse_id,
                        owner_id=identity.owner_id), actor, basis,
                        dict(task=task.id, number=task.task_no, line=line_no, location=suggestion.code),
                        product_id=identity.product_id)
            demand.state = "claimed"
        session.flush()
        record_audit(
            session,
            action="task.created",
            entity_type="warehouse_task",
            entity_id=task.id,
            actor_id=actor,
            metadata={
                "task_no": task.task_no,
                "kind": "putaway",
                "lines": line_no,
                "receipt_no": receipt.receipt_no,
            },
        )
        created.append(task)
    return created


# ---------------------------------------------------------------------------
# assignment / start / confirm
# ---------------------------------------------------------------------------


def _task(session: Session, task_id: int) -> WarehouseTask:
    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown warehouse task {task_id}")
    return task


def _line(session: Session, task_id: int, line_no: int) -> TaskLine:
    line = session.scalar(
        select(TaskLine).where(TaskLine.task_id == task_id, TaskLine.line_no == line_no)
    )
    if line is None:
        raise ValidationError(f"task {task_id} has no line {line_no}")
    return line


def lock_putaway_task(session: Session, task_id: int, scope) -> WarehouseTask:
    task = _task(session, task_id)
    if task.kind != "putaway":
        return task
    warehouse_id = task.warehouse_id
    acquire_scope_lock(session, warehouse_id)
    session.flush()
    session.expire_all()
    task = _task(session, task_id)
    if task.kind != "putaway" or task.warehouse_id != warehouse_id:
        raise TaskStateError("任务归属已变化，请重新查询。")
    if scope is not None:
        from factoryflow.security.authorization import authorize_task
        authorize_task(session, scope, task)
    return task


def _check_claim(session: Session, task: WarehouseTask, line: TaskLine) -> None:
    if line.putaway_demand_id is None:
        return
    demand = session.get(PutawayDemand, line.putaway_demand_id)
    if (demand is None or demand.state != "claimed"
            or demand.warehouse_id != task.warehouse_id
            or demand.identity_id != line.identity_id or demand.hu_id != line.hu_id
            or demand.location_id != line.from_location_id
            or demand.qty != line.qty or demand.uom != line.uom
            or str(demand.receipt_id) != task.source_id):
        raise TaskStateError("上架任务与当前认领实物不一致，请核对收货单及任务。")


def assign_task(
    session: Session, task_id: int, *, assignee: str, device: str | None = None,
    actor: str = "system",
    scope=None,
) -> WarehouseTask:
    """Hand the work to an executor. Deliberately blind to what the executor is."""
    task = lock_putaway_task(session, task_id, scope)
    if task.state == "created":
        _transition(task, "assigned")
    elif task.state not in ("assigned", "in_progress"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot reassign")
    if not assignee:
        raise ValidationError("assignee is required")
    task.assigned_to = assignee
    task.device = device or task.device
    task.assigned_at = task.assigned_at or _now()
    for line in task.lines:
        session.add(
            TaskExecution(
                task_line_id=line.id,
                kind="assign",
                actor=actor,
                device=device,
                note=f"assigned to {assignee}",
            )
        )
    session.flush()
    record_audit(
        session,
        action="task.assigned",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "assignee": assignee, "device": device},
    )
    return task


def start_task(
    session: Session, task_id: int, *, actor: str = "system", device: str | None = None
) -> WarehouseTask:
    task = _task(session, task_id)
    _transition(task, "in_progress")
    task.started_at = task.started_at or _now()
    for line in task.lines:
        if line.state == "pending":
            line.state = "in_progress"
        session.add(
            TaskExecution(task_line_id=line.id, kind="start", actor=actor, device=device)
        )
    session.flush()
    record_audit(
        session,
        action="task.started",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no},
    )
    return task


def confirm_task_line(
    session: Session,
    *,
    task_id: int,
    line_no: int,
    to_location_id: int | None = None,
    qty: Decimal | str | None = None,
    actor: str = "system",
    device: str | None = None,
    evidence: Iterable[tuple[str, str]] = (),
    note: str | None = None,
    scope=None,
) -> dict[str, Any]:
    """Record what the operator did — **without touching stock**.

    Every placement rule that protects the stock is checked here as well as at
    posting: capacity, mixing, and identity consistency. If the operator picked a
    location the system would have refused, this is where it is refused.
    """
    task = lock_putaway_task(session, task_id, scope)
    if task.kind == "pick" and any(line.outbound_allocation_id is not None for line in task.lines):
        raise TaskStateError("出库拣货须使用拣货确认和拣货过账，不能通过通用上架入口执行。")
    if task.state not in ("created", "assigned", "in_progress"):
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; a confirmation needs one of "
            "created/assigned/in_progress"
        )
    line = _line(session, task_id, line_no)
    if line.state in ("confirmed", "posted", "cancelled"):
        raise TaskStateError(f"line {line_no} is already {line.state}")

    target_id = to_location_id or line.suggested_location_id
    if target_id is None:
        raise PlacementError(
            f"line {line_no} has no suggested location; say where the goods go"
        )
    confirmed = _dec(qty) if qty is not None else _dec(line.qty)
    validate_stock_quantity(session.get(Product, line.product_id), confirmed, line.uom)
    if confirmed <= 0 or confirmed > _dec(line.qty):
        raise ValidationError(
            f"confirmed quantity {confirmed} must be within (0, {line.qty}]"
        )

    identity = session.get(InventoryIdentity, line.identity_id)
    target = session.get(Location, target_id)
    if target is None:
        raise ValidationError(f"unknown location {target_id}")

    _validate_placement(
        session,
        line=line,
        identity=identity,
        target=target,
        qty=confirmed,
    )

    # Snapshot the source before the operator's claim changes anything.
    if line.hu_id is not None:
        hu = session.get(HandlingUnit, line.hu_id)
        if hu is None:
            raise ValidationError(f"unknown handling unit {line.hu_id}")
        if hu.location_id != line.from_location_id:
            raise PlacementError(
                f"HU {hu.code} is at location {hu.location_id}, "
                f"but the task says it is at {line.from_location_id}"
            )
        if identity.hu_id != hu.id:
            raise PlacementError(
                f"identity {identity.id} is not owned by HU {hu.code}"
            )

    _check_claim(session, task, line)
    line.actual_to_location_id = target.id
    line.confirmed_qty = confirmed
    line.confirmed_at = _now()
    line.state = "confirmed"
    if task.state in ("created", "assigned"):
        _transition(task, "in_progress")
    task.confirmed_at = task.confirmed_at or _now()

    execution = TaskExecution(
        task_line_id=line.id,
        kind="confirm",
        actor=actor,
        device=device,
        qty=confirmed,
        from_location_id=line.from_location_id,
        to_location_id=target.id,
        note=note,
    )
    session.add(execution)
    session.flush()
    for kind, value in evidence:
        session.add(
            TaskEvidence(
                execution_id=execution.id, kind=kind, value=value, actor=actor
            )
        )

    all_confirmed = all(
        ln.state in ("confirmed", "posted") for ln in task.lines
    )
    if all_confirmed:
        _transition(task, "confirmed")
    session.flush()
    record_audit(
        session,
        action="task.line_confirmed",
        entity_type="task_line",
        entity_id=line.id,
        actor_id=actor,
        metadata={
            "task_no": task.task_no,
            "line_no": line_no,
            "qty": str(confirmed),
            "suggested": line.suggested_location_id,
            "actual": target.id,
            "matched_suggestion": line.suggested_location_id == target.id,
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "line_no": line_no,
        "line_state": line.state,
        "confirmed_qty": str(confirmed),
        "to_location_id": target.id,
        "suggested_location_id": line.suggested_location_id,
        "matched_suggestion": line.suggested_location_id == target.id,
        "posted": False,
    }


def _validate_physical(session: Session, *, location, hu_id, identity, qty, uom) -> None:
    """Physical limits are enforced where the work is confirmed, not only in the suggester."""
    from factoryflow.services import resource_service, stack_service

    hu = session.get(HandlingUnit, hu_id) if hu_id is not None else None
    resource_service.assert_location_accepts(
        session, location=location, hu=hu,
        product_id=identity.product_id if identity is not None else None,
        qty=qty, uom=uom,
        owner_id=identity.owner_id if identity is not None else None,
    )
    stack = resource_service.stack_of(session, location_id=location.id)
    if stack is not None:
        if hu_id is not None and session.scalar(select(StackPosition).where(
                StackPosition.stack_id == stack.id,
                StackPosition.occupied_by_hu_id == hu_id)) is not None:
            return
        if not stack_service._has_free_position(session, stack):
            raise EquipmentError(
                f"stack {stack.code} at {location.code} has no free position"
            )


def _validate_placement(
    session: Session,
    *,
    line: TaskLine,
    identity: InventoryIdentity,
    target: Location,
    qty: Decimal,
) -> None:
    """All placement rules for one line, evaluated before any stock moves."""
    _validate_location_rules(
        session, line=line, identity=identity, target=target, qty=qty
    )
    _validate_identity_rules(session, line=line, identity=identity, qty=qty)
    _validate_physical(session, location=target, hu_id=line.hu_id,
                       identity=identity, qty=qty, uom=line.uom)


def _task_kind_of_line(session: Session, line: TaskLine) -> str | None:
    """The kind of the task this line belongs to, or None when it cannot be resolved."""
    task = session.get(WarehouseTask, line.task_id) if line.task_id is not None else None
    return None if task is None else task.kind


def _validate_location_rules(
    session: Session,
    *,
    line: TaskLine,
    identity: InventoryIdentity,
    target: Location,
    qty: Decimal,
    identities: Iterable[InventoryIdentity] | None = None,
) -> None:
    """Rules about the destination itself — independent of which identity arrives.

    `qty` is the **total** that will land there and `identities` the **whole set**
    arriving together. Posting a pallet with two lots must check both capacity and
    mixing against the pallet, not line by line: two lots that each fit do not
    imply the pallet fits, and a two-lot pallet never fits a single-batch bin.
    """
    source_warehouse = (
        session.get(HandlingUnit, line.hu_id).warehouse_id
        if line.hu_id is not None
        else _warehouse_of_location(session, line.from_location_id)
    )
    if target.warehouse_id != source_warehouse:
        raise PlacementError(
            f"location {target.code} is not in the same warehouse as the task"
        )
    if target.id == line.from_location_id:
        raise PlacementError(
            f"location {target.code} is already the source; putaway must move stock"
        )
    if not target.active:
        raise PlacementError(f"location {target.code} is inactive")
    kind = (target.kind or "").lower()
    task_kind = _task_kind_of_line(session, line)
    if task_kind == "pick":
        # Staging is where a pick goes; it is deliberately not allocatable.
        if kind not in PICK_DESTINATION_KINDS:
            raise PlacementError(
                f"location {target.code} is a {kind!r} location; a pick goes to "
                f"{PICK_DESTINATION_KINDS}"
            )
    else:
        if kind == "dock" and line.task_id is None and line.outbound_allocation_id:
            # Only the original reverse move, never a putaway to an arbitrary dock.
            from factoryflow.domain.outbound import OutboundAllocation
            from factoryflow.services.crossdock import require_origin
            require_origin(session, session.get(OutboundAllocation, line.outbound_allocation_id), target)
        elif kind not in STORAGE_KINDS:
            raise PlacementError(
                f"location {target.code} is a {kind!r} location; putaway goes to "
                f"{STORAGE_KINDS}"
            )
        if not masterdata_service.location_is_allocatable(session, target):
            raise PlacementError(
                f"location {target.code} is not allocatable; stock placed there could "
                "never be picked"
            )

    ok, reason = _capacity_allows(session, location=target, qty=qty)
    if not ok:
        raise PlacementError(reason)
    arriving = list(identities) if identities else [identity]
    if not _mixing_allows(session, location=target, identities=arriving):
        lots = sorted({str(i.lot_id) for i in arriving})
        products = sorted({i.product_id for i in arriving})
        raise PlacementError(
            f"location {target.code} is {target.mixing}; the arriving stock "
            f"(products {products}, lots {lots}) may not be mixed there"
        )
    # Stack reachability: an inactive stack is frozen — nothing may be added to
    # it, because the top layer cannot be reached without dismantling the stack
    # (R05: stacking is a physical model, not HU nesting).
    stack = session.scalar(
        select(StorageStack).where(StorageStack.location_id == target.id)
    )
    if stack is not None and not stack.active:
        raise PlacementError(
            f"location {target.code} belongs to an inactive stack; it is not reachable"
        )


def _validate_identity_rules(
    session: Session,
    *,
    line: TaskLine,
    identity: InventoryIdentity,
    qty: Decimal,
) -> None:
    """Rules about the stock itself: it exists, and it is where we think it is."""
    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == line.from_location_id,
            StockBalance.identity_id == identity.id,
        )
    )
    if balance is None or _dec(balance.on_hand) < qty:
        raise PlacementError(
            f"identity {identity.id} holds "
            f"{_dec(balance.on_hand) if balance else 0} at the source, not {qty}"
        )
    if line.hu_id is not None:
        hu = session.get(HandlingUnit, line.hu_id)
        if hu is None:
            raise ValidationError(f"unknown handling unit {line.hu_id}")
        if identity.hu_id != hu.id:
            raise PlacementError(
                f"identity {identity.id} is not owned by HU {hu.code}"
            )
        if hu.location_id is not None and hu.location_id != line.from_location_id:
            raise PlacementError(
                f"HU {hu.code} is at location {hu.location_id}, "
                f"but the task says it is at {line.from_location_id}"
            )


def _warehouse_of_location(session: Session, location_id: int) -> int | None:
    location = session.get(Location, location_id)
    return location.warehouse_id if location else None


# ---------------------------------------------------------------------------
# posting
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _HuGroup:
    """All confirmed task lines that move one handling unit (F01)."""

    hu: HandlingUnit
    lines: list[TaskLine]
    from_location_id: int
    to_location_id: int
    total_qty: Decimal


def _hu_balances(session: Session, hu_id: int) -> list[tuple[StockBalance, InventoryIdentity]]:
    """Every non-zero balance of every identity belonging to this HU."""
    rows = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.hu_id == hu_id, StockBalance.on_hand > 0)
        .order_by(StockBalance.location_id, StockBalance.identity_id)
    ).all()
    return [(balance, identity) for balance, identity in rows]


def _plan_hu_moves(
    session: Session, actionable: list[TaskLine], *, task_no: str
) -> dict[int, _HuGroup]:
    """Decide which HUs move as a whole, and refuse half-moves (F01).

    The unit of a whole-HU move is the HU's **complete content**, not one
    identity's balance. If the task lines of an HU do not cover everything the
    pallet holds, or disagree about where it goes, the correct answer is "split
    or repack first" — never a partial move that strands the rest.
    """
    buckets: dict[int, list[TaskLine]] = {}
    for line in actionable:
        if line.hu_id is None:
            continue
        buckets.setdefault(line.hu_id, []).append(line)

    groups: dict[int, _HuGroup] = {}
    for hu_id, lines in buckets.items():
        hu = session.get(HandlingUnit, hu_id)
        if hu is None:  # pragma: no cover - FK guarantees it
            raise ValidationError(f"unknown handling unit {hu_id}")
        balances = _hu_balances(session, hu_id)
        if not balances:
            raise PlacementError(
                f"HU {hu.code} has no stock to put away (task {task_no})"
            )
        locations = {balance.location_id for balance, _ in balances}
        if len(locations) > 1:
            raise PlacementError(
                f"HU {hu.code} holds stock in {len(locations)} locations "
                f"({sorted(locations)}); its content must be at one place before putaway"
            )
        source = locations.pop()

        destinations = {
            (line.actual_to_location_id or line.suggested_location_id) for line in lines
        }
        if None in destinations:  # pragma: no cover - confirm requires a target
            raise PlacementError(f"HU {hu.code} has a line without a destination")
        if len(destinations) > 1:
            raise PlacementError(
                f"HU {hu.code} is asked to go to {len(destinations)} different "
                f"locations {sorted(destinations)}; split or repack the pallet first — "
                "one pallet has exactly one position"
            )
        target = destinations.pop()

        partial_lines = [
            line for line in lines if _dec(line.confirmed_qty) != _dec(line.qty)
        ]
        if partial_lines:
            raise PlacementError(
                f"HU {hu.code} line {partial_lines[0].line_no} confirms only "
                f"{partial_lines[0].confirmed_qty} of {partial_lines[0].qty}; "
                "a pallet moves whole — split it first"
            )

        # Per-identity coverage, not just a matching total: 50 units of LOT-A
        # covering a pallet of LOT-A 30 + LOT-B 20 would have the right sum and
        # the wrong stock (P0004.2-C §0).
        by_identity: dict[int, Decimal] = {}
        for line in lines:
            by_identity[line.identity_id] = by_identity.get(line.identity_id, Decimal(0)) + _dec(
                line.confirmed_qty
            )
        content_by_identity = {
            identity.id: _dec(balance.on_hand) for balance, identity in balances
        }
        if set(by_identity) != set(content_by_identity):
            raise PlacementError(
                f"HU {hu.code} carries identities {sorted(content_by_identity)} but the "
                f"task lines name {sorted(by_identity)}; one pallet moves with all of "
                "its stock — split it first"
            )
        mismatched = {
            identity_id: (str(content_by_identity[identity_id]), str(covered))
            for identity_id, covered in by_identity.items()
            if covered != content_by_identity[identity_id]
        }
        if mismatched:
            raise PlacementError(
                f"HU {hu.code} task lines do not cover each identity exactly "
                f"(identity: (on pallet, covered)) {mismatched}; split it first"
            )
        groups[hu_id] = _HuGroup(
            hu=hu,
            lines=lines,
            from_location_id=source,
            to_location_id=target,
            total_qty=sum(content_by_identity.values(), Decimal(0)),
        )
    return groups


def _lock_target_locations(session: Session, location_ids: Iterable[int]) -> None:
    """Row-lock every destination in a stable order before re-checking rules (F02).

    Capacity and mixing are read-then-decide rules. Two sessions posting into the
    same empty bin would both read "0 used" and both pass. Holding the location
    row makes the second one wait, and it then sees the first one's stock and is
    refused. Ordered by id so two tasks touching the same pair of locations cannot
    deadlock against each other.
    """
    ordered = sorted({int(loc) for loc in location_ids})
    if not ordered:
        return
    session.execute(
        select(Location.id).where(Location.id.in_(ordered)).order_by(Location.id).with_for_update()
    )


def post_task(
    session: Session, task_id: int, *, actor: str = "system", command_ref: str | None = None,
    scope=None,
) -> dict[str, Any]:
    """Move the stock for every confirmed line of this task.

    Confirmed and posted are separate: this is the only step that writes stock,
    and it refuses to run on an unconfirmed line. Posting is idempotent per line
    through the posting command, so a retry after a crash cannot double-move.

    Two guards live here rather than in the confirmation:

    * **Whole-HU integrity (F01).** A pallet moves with everything on it, to one
      place. Task lines that cover only part of it, or that disagree about the
      destination, are refused with "split or repack first".
    * **Capacity under concurrency (F02).** The warehouse scope lock serialises
      posting, and each destination row is locked before the capacity/mixing
      rules are re-evaluated, so two tasks cannot both fit into one free slot.
    """
    task = lock_putaway_task(session, task_id, scope)
    if task.kind == "pick" and any(line.outbound_allocation_id is not None for line in task.lines):
        raise TaskStateError("出库拣货须使用拣货确认和拣货过账，不能通过通用上架入口执行。")
    if task.state not in ("confirmed", "in_progress", "created", "assigned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; nothing to post")
    actionable = [ln for ln in task.lines if ln.state == "confirmed"]
    if not actionable:
        raise TaskStateError(
            f"task {task.task_no} has no confirmed line; confirm before posting"
        )

    # The exclusive (scope) level is used *instead of* the shared writer lock.
    # Reason, measured rather than assumed: a whole-HU move delegates to
    # `hu_service.move`, which takes the same advisory key exclusively. Holding
    # it shared and then upgrading makes two posting sessions wait for each
    # other → `DeadlockDetected`. Taking the strong level once avoids the upgrade
    # entirely and also serialises the capacity decision per warehouse.
    if task.kind != "putaway":
        raise TaskStateError("只能通过上架入口处理上架任务。")
    _assert_own_demand_claims(session, task)

    destinations = [
        (line.actual_to_location_id or line.suggested_location_id) for line in actionable
    ]
    _lock_target_locations(session, destinations)

    hu_groups = _plan_hu_moves(session, actionable, task_no=task.task_no)
    for line in actionable:
        _check_claim(session, task, line)
    posted_lines: list[dict[str, Any]] = []
    handled: set[int] = set()

    for hu_id, group in hu_groups.items():
        target = session.get(Location, group.to_location_id)
        first = group.lines[0]
        first_identity = session.get(InventoryIdentity, first.identity_id)
        # Capacity and mixing are properties of the destination, so they are
        # checked once against the whole pallet — not once per line, which would
        # let a 2-lot pallet pass a bin that only fits one lot.
        pallet_identities = [
            session.get(InventoryIdentity, line.identity_id) for line in group.lines
        ]
        _validate_location_rules(
            session,
            line=first,
            identity=first_identity,
            target=target,
            qty=group.total_qty,
            identities=pallet_identities,
        )
        # Every identity the pallet carries must really be there.
        for line in group.lines:
            _validate_identity_rules(
                session,
                line=line,
                identity=session.get(InventoryIdentity, line.identity_id),
                qty=_dec(line.confirmed_qty),
            )
        hu_service.move(
            session,
            hu=group.hu,
            to_location_id=group.to_location_id,
            command_ref=f"putaway:{task.id}:hu:{hu_id}",
            actor=actor,
            reason=f"putaway {task.task_no}",
            movement_type="putaway",
        )
        for line in group.lines:
            posted_lines.append(
                _mark_line_posted(
                    session,
                    line,
                    qty=_dec(line.confirmed_qty),
                    to_location_id=group.to_location_id,
                    actor=actor,
                )
            )
        # Physical position follows the goods: a whole-HU putaway moves the container with
        # them, so HU state can never disagree with where its stock really is.
        hu = session.get(HandlingUnit, hu_id) if hu_id is not None else None
        if hu is not None:
            from factoryflow.services import hu_service as _hu_service

            _hu_service.sync_position(session, hu)
        handled.add(hu_id)

    for line in actionable:
        if line.hu_id is not None:
            assert line.hu_id in handled
            continue
        ref = f"putaway:{task.id}:line:{line.id}"
        target_id = line.actual_to_location_id or line.suggested_location_id
        target = session.get(Location, target_id)
        identity = session.get(InventoryIdentity, line.identity_id)
        qty = _dec(line.confirmed_qty)
        _validate_placement(
            session, line=line, identity=identity, target=target, qty=qty
        )
        common = dict(
            product_id=identity.product_id,
            uom=line.uom,
            movement_type="putaway",
            actor=actor,
            identity_id=identity.id,
            note=f"putaway {task.task_no}",
            # The ledger names the task that caused it, so the trace does not have to guess
            # a document from a command naming convention (P0005.5 B).
            task_ref=task.task_no,
        )
        lines = [
            PostingLine(location_id=line.from_location_id, qty_change=-qty, **common),
            PostingLine(location_id=target.id, qty_change=qty, **common),
        ]
        movement = post(
            session,
            command_ref=ref,
            payload_hash=compute_payload_hash(lines),
            lines=lines,
            conserving=True,
        )
        if movement.replayed:
            raise TaskStateError("该行已有库存移动，请核对历史流水。")
        posted_lines.append(
            _mark_line_posted(
                session,
                line,
                qty=qty,
                to_location_id=target.id,
                whole_hu=False,
                actor=actor,
            )
        )

    if all(ln.state == "posted" for ln in task.lines):
        _transition(task, "posted")
        task.posted_at = _now()
    session.flush()
    record_audit(
        session,
        action="task.posted",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={
            "task_no": task.task_no,
            "lines": len(posted_lines),
            "hu_moves": len(hu_groups),
            "request_ref": command_ref,
            "state": task.state,
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "posted_lines": posted_lines,
    }


def _mark_line_posted(
    session: Session,
    line: TaskLine,
    *,
    qty: Decimal,
    to_location_id: int,
    whole_hu: bool = True,
    actor: str = "system",
) -> dict[str, Any]:
    """Record the posting on the line and close its receiving demand."""
    line.posted_qty = qty
    line.posted_at = _now()
    line.state = "posted"
    session.add(
        TaskExecution(
            task_line_id=line.id,
            kind="post",
            actor=actor,
            qty=qty,
            from_location_id=line.from_location_id,
            to_location_id=to_location_id,
        )
    )
    if line.putaway_demand_id is not None:
        demand = session.get(PutawayDemand, line.putaway_demand_id)
        if demand is not None:
            if qty < demand.qty:
                from factoryflow.services.putaway_service import split_pending
                split_pending(session, demand, keep=qty, actor=actor)
            demand.state = "done"
            from factoryflow.services.flow_receipts import stored
            stored(session, demand, actor, line)
    return {
        "line_no": line.line_no,
        "qty": str(qty),
        "from_location_id": line.from_location_id,
        "to_location_id": to_location_id,
        "hu_id": line.hu_id,
        "whole_hu": whole_hu,
    }


def _hu_content(
    session: Session, hu_id: int, identity_id: int, location_id: int
) -> Decimal:
    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    if balance is None:
        return Decimal(0)
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None or identity.hu_id != hu_id:
        return Decimal(0)
    return _dec(balance.on_hand)


def close_task(session: Session, task_id: int, *, actor: str = "system") -> WarehouseTask:
    task = _task(session, task_id)
    _transition(task, "closed")
    task.closed_at = _now()
    session.flush()
    record_audit(
        session,
        action="task.closed",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no},
    )
    return task


def cancel_task(
    session: Session,
    task_id: int,
    *,
    reason: str,
    actor: str = "system",
    release_demand: bool = True,
    scope=None,
) -> WarehouseTask:
    """Give up on the work — allowed right up to (but excluding) posting.

    Capturing the prior state matters: cancelling *after* confirmation means the
    operator's statement is void, which is why `cancelled_from_state` is stored
    and audited instead of being silently overwritten.
    """
    task = lock_putaway_task(session, task_id, scope)
    if task.state == "cancelled":
        return task
    if task.state not in TASK_CANCELLABLE:
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; only {TASK_CANCELLABLE} can be cancelled"
        )
    if not reason:
        raise ValidationError("a cancellation reason is required")
    previous = task.state
    # F01.2: every claim must be validated *before* any state, line, execution or
    # demand change, so a refusal needs no caller rollback (W4-2B.2). Only claims
    # this call would actually release are checked - `release_demand=False` releases
    # nothing, so another task's claim must not block it (W4-2B.3).
    if release_demand:
        _assert_own_demand_claims(session, task)

    for line in task.lines:
        if line.state == "posted":
            raise TaskStateError("已有过账行，不能取消，请核对实物后处理剩余任务。")
        if release_demand:
            _check_claim(session, task, line)
    task.cancelled_from_state = previous
    task.cancel_reason = reason
    task.cancelled_at = _now()
    _transition(task, "cancelled")
    for line in task.lines:
        line.state = "cancelled"
        session.add(
            TaskExecution(
                task_line_id=line.id,
                kind="cancel",
                actor=actor,
                note=reason,
            )
        )
        if line.putaway_demand_id is not None and release_demand:
            demand = session.get(PutawayDemand, line.putaway_demand_id)
            if demand is not None and demand.state == "claimed":
                # Already validated up front; kept here as an inexpensive re-check.
                _assert_own_demand_claims(session, task)
                demand.state = "pending"
    session.flush()
    record_audit(
        session,
        action="task.cancelled",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        reason_code="task_cancelled",
        metadata={
            "task_no": task.task_no,
            "from_state": previous,
            "reason": reason,
            "demand_released": release_demand,
        },
    )
    return task


# ---------------------------------------------------------------------------
# read side
# ---------------------------------------------------------------------------


def task_view(session: Session, task_id: int) -> dict[str, Any]:
    task = _task(session, task_id)
    lines = []
    for line in task.lines:
        executions = session.scalars(
            select(TaskExecution)
            .where(TaskExecution.task_line_id == line.id)
            .order_by(TaskExecution.id)
        ).all()
        evidence = (
            session.scalars(
                select(TaskEvidence).where(
                    TaskEvidence.execution_id.in_([e.id for e in executions])
                )
            ).all()
            if executions
            else []
        )
        lines.append(
            {
                "line_no": line.line_no,
                "product_id": line.product_id,
                "identity_id": line.identity_id,
                "hu_id": line.hu_id,
                "qty": str(line.qty),
                "uom": line.uom,
                "from_location_id": line.from_location_id,
                "suggested_location_id": line.suggested_location_id,
                "actual_to_location_id": line.actual_to_location_id,
                "state": line.state,
                "confirmed_qty": str(line.confirmed_qty),
                "posted_qty": str(line.posted_qty),
                "executions": [
                    {
                        "id": e.id,
                        "kind": e.kind,
                        "actor": e.actor,
                        "device": e.device,
                        "qty": str(e.qty) if e.qty is not None else None,
                        "at": str(e.at),
                    }
                    for e in executions
                ],
                "evidence": [
                    {"id": e.id, "kind": e.kind, "value": e.value} for e in evidence
                ],
            }
        )
    return {
        "id": task.id,
        "task_no": task.task_no,
        "kind": task.kind,
        "state": task.state,
        "warehouse_id": task.warehouse_id,
        "assigned_to": task.assigned_to,
        "device": task.device,
        "created_at": str(task.created_at),
        "confirmed_at": str(task.confirmed_at) if task.confirmed_at else None,
        "posted_at": str(task.posted_at) if task.posted_at else None,
        "cancelled_from_state": task.cancelled_from_state,
        "cancel_reason": task.cancel_reason,
        "lines": lines,
    }


def open_tasks(session: Session, *, warehouse_id: int, scope=None) -> list[dict[str, Any]]:
    """Open tasks for a warehouse.

    `scope` is applied in SQL and additionally requires **every** task line's owner to
    be in scope, so a mixed-owner task is not listed for a partially authorised
    principal (RP-01 W4-1A). The capability handler always passes it.
    """
    predicates = list(scope.predicates(WarehouseTask)) if scope is not None else []
    rows = session.scalars(
        select(WarehouseTask)
        .where(
            WarehouseTask.warehouse_id == warehouse_id,
            WarehouseTask.state.in_(("created", "assigned", "in_progress", "confirmed")),
            *predicates,
        )
        .order_by(WarehouseTask.priority, WarehouseTask.id)
    ).all()
    return [
        {
            "id": t.id,
            "task_no": t.task_no,
            "kind": t.kind,
            "state": t.state,
            "assigned_to": t.assigned_to,
            "lines": len(t.lines),
        }
        for t in rows
    ]


def _task_kind(session: Session, line: TaskLine) -> str | None:
    task = session.get(WarehouseTask, line.task_id)
    return task.kind if task is not None else None


def task_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """Task-layer invariants (I-B1..I-B4), evaluated over the whole database."""
    problems: list[dict[str, Any]] = []

    for task in session.scalars(select(WarehouseTask)).all():
        # I-B1: `posted` implies a posting time, and `confirmed` must not be
        # invented by the posting step.
        if task.state in ("posted", "closed") and task.posted_at is None:
            problems.append(
                {"invariant": "I-B1-posted-without-timestamp", "task_id": task.id}
            )
        if task.state in ("confirmed", "posted", "closed") and task.confirmed_at is None:
            problems.append(
                {"invariant": "I-B1-confirmed-without-timestamp", "task_id": task.id}
            )
        # I-B2: a cancelled task never moved stock.
        if task.state == "cancelled" and task.posted_at is not None:
            problems.append(
                {"invariant": "I-B2-cancelled-after-posting", "task_id": task.id}
            )

    for line in session.scalars(select(TaskLine)).all():
        # I-B3: posted quantity equals what the confirmed claim said.
        if line.state == "posted" and line.posted_qty != line.confirmed_qty:
            problems.append(
                {
                    "invariant": "I-B3-posted-ne-confirmed",
                    "task_line_id": line.id,
                    "posted": str(line.posted_qty),
                    "confirmed": str(line.confirmed_qty),
                }
            )
        # I-B4: a posted line's demand is closed out.
        if line.state == "posted" and line.putaway_demand_id is not None:
            demand = session.get(PutawayDemand, line.putaway_demand_id)
            if demand is not None and demand.state != "done":
                problems.append(
                    {
                        "invariant": "I-B4-demand-not-done",
                        "task_line_id": line.id,
                        "demand_id": demand.id,
                        "demand_state": demand.state,
                    }
                )
        # I-B5: a *putaway* line must have a putaway ledger trail. Transfer and
        # pick tasks write their own movement types, so the check is scoped to the
        # kind it describes rather than to every posted line.
        if line.state == "posted" and _task_kind(session, line) == "putaway":
            posted_rows = session.scalar(
                select(func.count())
                .select_from(StockLedger)
                .where(
                    StockLedger.identity_id == line.identity_id,
                    StockLedger.movement_type == "putaway",
                    StockLedger.qty_change > 0,
                )
            )
            if not posted_rows:
                problems.append(
                    {
                        "invariant": "I-B5-posted-without-ledger",
                        "task_line_id": line.id,
                    }
                )

    # I-B7: no location exceeds its declared capacity. This is the invariant the
    # concurrency guard protects; reporting it here means an over-placement from
    # *any* code path is visible, not just a failed test assertion.
    for location in session.scalars(
        select(Location).where(Location.capacity.is_not(None))
    ).all():
        occupied = _location_occupancy(session, location.id)
        if occupied > _dec(location.capacity):
            problems.append(
                {
                    "invariant": "I-B7-capacity-exceeded",
                    "location_id": location.id,
                    "occupied": str(occupied),
                    "capacity": str(location.capacity),
                }
            )

    # I-B6: HU position agrees with its content's balance location.
    for hu in session.scalars(
        select(HandlingUnit).where(HandlingUnit.location_id.is_not(None))
    ).all():
        stray = session.execute(
            select(StockBalance.identity_id, StockBalance.on_hand)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                InventoryIdentity.hu_id == hu.id,
                StockBalance.on_hand > 0,
                StockBalance.location_id != hu.location_id,
            )
        ).all()
        for identity_id, on_hand in stray:
            problems.append(
                {
                    "invariant": "I-B6-hu-position-mismatch",
                    "hu_id": hu.id,
                    "identity_id": identity_id,
                    "hu_location_id": hu.location_id,
                    "balance_on_hand": str(on_hand),
                }
            )
    return problems
