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
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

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
from factoryflow.domain.task import (
    TASK_CANCELLABLE,
    TaskEvidence,
    TaskExecution,
    TaskLine,
    WarehouseTask,
)
from factoryflow.services import hu_service, masterdata_service
from factoryflow.services.locks import acquire_write_lock

#: Location kinds that can receive putaway stock. Docks/staging are sources, not
#: destinations, and `in_transit` is a logical bucket, never a physical slot.
STORAGE_KINDS = ("bulk", "shelf", "pickface")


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
    if target not in _TRANSITIONS.get(task.state, ()):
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
    session: Session, *, location: Location, identity: InventoryIdentity, hu_id: int | None
) -> bool:
    """Does this location's mixing policy allow the arriving identity?"""
    policy = (location.mixing or "mixed").lower()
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
    existing = [(balance, ident) for balance, ident in rows]
    # Stock of the same identity is never a mixing violation, and re-stacking the
    # same HU is not "another pallet".
    if all(ident.id == identity.id for _, ident in existing):
        return True
    for _balance, ident in existing:
        if policy == "single_sku" and ident.product_id != identity.product_id:
            return False
        if policy == "single_batch" and ident.lot_id != identity.lot_id:
            return False
        if policy == "single_sku" and ident.product_id == identity.product_id:
            # same SKU but a different identity (lot/quality/owner/HU): allowed
            # for single_sku, refused for single_batch above.
            continue
    if policy == "single_batch":
        return all(ident.lot_id == identity.lot_id for _, ident in existing)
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
    excluded = set(exclude_location_ids)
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
        if location.id in excluded:
            continue
        if not masterdata_service.location_is_allocatable(session, location):
            continue
        if not _mixing_allows(session, location=location, identity=identity, hu_id=None):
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


def create_putaway_tasks(
    session: Session,
    *,
    warehouse_id: int,
    demand_ids: Iterable[int] | None = None,
    actor: str = "system",
    task_no_prefix: str = "PUT",
) -> list[WarehouseTask]:
    """Turn pending receiving demand into putaway work.

    One task per receipt, one line per demand piece. Nothing is claimed twice:
    the demand row is moved to `claimed` in the same transaction.
    """
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")

    stmt = select(PutawayDemand).where(
        PutawayDemand.warehouse_id == warehouse_id,
        PutawayDemand.state == "pending",
    )
    if demand_ids is not None:
        stmt = stmt.where(PutawayDemand.id.in_(list(demand_ids)))
    demands = session.scalars(stmt.order_by(PutawayDemand.id)).all()
    if not demands:
        return []

    by_receipt: dict[int, list[PutawayDemand]] = {}
    for demand in demands:
        by_receipt.setdefault(demand.receipt_id, []).append(demand)

    created: list[WarehouseTask] = []
    for receipt_id, pieces in by_receipt.items():
        receipt = session.get(Receipt, receipt_id)
        if receipt is None:  # pragma: no cover - FK guarantees it
            continue
        task = WarehouseTask(
            task_no=f"{task_no_prefix}-{receipt.receipt_no}-{len(created) + 1}",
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


def assign_task(
    session: Session, task_id: int, *, assignee: str, device: str | None = None,
    actor: str = "system",
) -> WarehouseTask:
    """Hand the work to an executor. Deliberately blind to what the executor is."""
    task = _task(session, task_id)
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
) -> dict[str, Any]:
    """Record what the operator did — **without touching stock**.

    Every placement rule that protects the stock is checked here as well as at
    posting: capacity, mixing, and identity consistency. If the operator picked a
    location the system would have refused, this is where it is refused.
    """
    task = _task(session, task_id)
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


def _validate_placement(
    session: Session,
    *,
    line: TaskLine,
    identity: InventoryIdentity,
    target: Location,
    qty: Decimal,
) -> None:
    """Pure placement rules, evaluated before any stock moves."""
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
    if kind not in STORAGE_KINDS:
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
    if not _mixing_allows(
        session, location=target, identity=identity, hu_id=line.hu_id
    ):
        raise PlacementError(
            f"location {target.code} is {target.mixing}; "
            f"identity {identity.id} (product {identity.product_id}, lot {identity.lot_id}, "
            f"quality {identity.quality_status}) may not be mixed there"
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
    # The stock must actually be where the task says it is.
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
        if hu.warehouse_id != target.warehouse_id:
            raise PlacementError("HU and destination are in different warehouses")


def _warehouse_of_location(session: Session, location_id: int) -> int | None:
    location = session.get(Location, location_id)
    return location.warehouse_id if location else None


# ---------------------------------------------------------------------------
# posting
# ---------------------------------------------------------------------------


def post_task(
    session: Session, task_id: int, *, actor: str = "system", command_ref: str | None = None
) -> dict[str, Any]:
    """Move the stock for every confirmed line of this task.

    Confirmed and posted are separate: this is the only step that writes stock,
    and it refuses to run on an unconfirmed line. Posting is idempotent per line
    through the posting command, so a retry after a crash cannot double-move.
    """
    task = _task(session, task_id)
    if task.state not in ("confirmed", "in_progress", "created", "assigned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; nothing to post")
    actionable = [ln for ln in task.lines if ln.state == "confirmed"]
    if not actionable:
        raise TaskStateError(
            f"task {task.task_no} has no confirmed line; confirm before posting"
        )

    acquire_write_lock(session, task.warehouse_id)
    posted_lines: list[dict[str, Any]] = []
    for line in actionable:
        ref = command_ref or f"putaway:{task.task_no}:{line.line_no}"
        target_id = line.actual_to_location_id or line.suggested_location_id
        if target_id is None:  # pragma: no cover - confirm requires it
            raise PlacementError(f"line {line.line_no} has no destination")
        target = session.get(Location, target_id)
        identity = session.get(InventoryIdentity, line.identity_id)
        qty = _dec(line.confirmed_qty)

        # Re-validate under the lock: another task may have filled the location
        # between confirmation and posting.
        _validate_placement(
            session, line=line, identity=identity, target=target, qty=qty
        )

        hu = session.get(HandlingUnit, line.hu_id) if line.hu_id is not None else None
        whole_hu = (
            hu is not None
            and _dec(line.qty) == _dec(line.confirmed_qty)
            and _hu_content(session, hu.id, identity.id, line.from_location_id) == qty
        )
        if whole_hu:
            # Reuse the mature HU move: it posts conserving per identity, carries
            # reservations and frozen quantity along, and updates the HU position.
            hu_service.move(
                session,
                hu=hu,
                to_location_id=target.id,
                command_ref=ref,
                actor=actor,
                reason=f"putaway {task.task_no}",
                movement_type="putaway",
            )
        else:
            common = dict(
                product_id=identity.product_id,
                uom=line.uom,
                movement_type="putaway",
                actor=actor,
                identity_id=identity.id,
                note=f"putaway {task.task_no}",
            )
            lines = [
                PostingLine(location_id=line.from_location_id, qty_change=-qty, **common),
                PostingLine(location_id=target.id, qty_change=qty, **common),
            ]
            post(
                session,
                command_ref=ref,
                payload_hash=compute_payload_hash(lines),
                lines=lines,
                conserving=True,
            )
            if hu is not None:
                remaining = _hu_content(session, hu.id, identity.id, line.from_location_id)
                if remaining <= 0:
                    hu.location_id = target.id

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
                to_location_id=target.id,
            )
        )
        if line.putaway_demand_id is not None:
            demand = session.get(PutawayDemand, line.putaway_demand_id)
            if demand is not None:
                demand.state = "done"
        posted_lines.append(
            {
                "line_no": line.line_no,
                "qty": str(qty),
                "from_location_id": line.from_location_id,
                "to_location_id": target.id,
                "hu_id": line.hu_id,
                "whole_hu": whole_hu,
            }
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
            "state": task.state,
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "posted_lines": posted_lines,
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
) -> WarehouseTask:
    """Give up on the work — allowed right up to (but excluding) posting.

    Capturing the prior state matters: cancelling *after* confirmation means the
    operator's statement is void, which is why `cancelled_from_state` is stored
    and audited instead of being silently overwritten.
    """
    task = _task(session, task_id)
    if task.state == "cancelled":
        return task
    if task.state not in TASK_CANCELLABLE:
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; only {TASK_CANCELLABLE} can be cancelled"
        )
    if not reason:
        raise ValidationError("a cancellation reason is required")
    previous = task.state
    task.cancelled_from_state = previous
    task.cancel_reason = reason
    task.cancelled_at = _now()
    _transition(task, "cancelled")
    for line in task.lines:
        if line.state == "posted":
            raise TaskStateError(
                f"line {line.line_no} is posted; reverse the movement instead of cancelling"
            )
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


def open_tasks(session: Session, *, warehouse_id: int) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(WarehouseTask)
        .where(
            WarehouseTask.warehouse_id == warehouse_id,
            WarehouseTask.state.in_(("created", "assigned", "in_progress", "confirmed")),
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
        # I-B5: posted lines must have a ledger trail at the destination.
        if line.state == "posted":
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
