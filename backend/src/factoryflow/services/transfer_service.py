"""Internal movement: transfer tasks, in-transit protection and recovery (C).

The five rules this module is written against (P0004.2-C, domain-model §6.4/§6.5):

1. **Stock movement is conserving.** Every posting is a `-q @src / +q @dst` pair
   with the same command reference; nothing here writes a one-sided row.
2. **Executing is not arriving.** Starting a movement creates a `TaskTransit`
   protection record; only an explicit confirmation/posting claims arrival.
3. **FREE protection never duplicates RESERVED.** `quantity_source` decides the
   arithmetic once, when the movement starts.
4. **A timeout proves nothing.** `diagnose_stalled()` reports what is unknown; it
   never concludes "arrived", "lost" or "completed". Loss needs a human decision
   plus a stock hold.
5. **Undoing a posted movement is a compensation, never an edit.** The original
   ledger rows stay; a reversing conserving movement is added and audited as
   `move.compensate`.

The four recovery verbs (`pause`, `resume`, `mark_exception`, `takeover`) exist
because a warehouse does not stop when a device does. None of them moves stock.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.audit.service import record_audit
from factoryflow.domain.errors import ConflictError, DomainError, UomMismatch, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import PutawayDemand  # noqa: F401  (symmetry with putaway)
from factoryflow.domain.masterdata import Owner, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.posting import (
    PostingCommand,
    PostingLine,
    compute_payload_hash,
    post,
)
from factoryflow.domain.reservation import (
    ReservationAllocation,
    ReservationGroup,
    StockHold,
)
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.domain.transfer import (
    TaskTransit,
    TransferLine,
    TransferOrder,
)
from factoryflow.services import hu_service, inventory_service, masterdata_service
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services.task_service import (
    PlacementError,
    STORAGE_KINDS,
    TaskStateError,
    _lock_target_locations,
    _now,
    _task,
    _validate_location_rules,
)

#: A movement older than this without arrival evidence is *suspicious*, not lost.
STALL_THRESHOLD = timedelta(minutes=30)


D0 = Decimal("0")


class TransitError(DomainError):
    """The in-transit bookkeeping refuses this operation."""

    code = "TRANSIT_RULE_VIOLATION"


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ---------------------------------------------------------------------------
# transfer documents
# ---------------------------------------------------------------------------


def create_transfer_order(
    session: Session,
    *,
    order_no: str,
    warehouse_id: int,
    lines: Iterable[dict[str, Any]],
    kind: str = "internal",
    to_warehouse_id: int | None = None,
    reason: str | None = None,
    note: str | None = None,
    actor: str = "system",
) -> TransferOrder:
    if not order_no or len(order_no) > 64:
        raise ValidationError("order_no is required and must be ≤ 64 characters")
    warehouse = session.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if kind == "cross_warehouse":
        if to_warehouse_id is None:
            raise ValidationError("a cross-warehouse transfer must name the destination warehouse")
        if session.get(Warehouse, to_warehouse_id) is None:
            raise ValidationError(f"unknown warehouse {to_warehouse_id}")
        if to_warehouse_id == warehouse_id:
            raise ValidationError("cross-warehouse transfer needs a different warehouse")
    elif to_warehouse_id is not None:
        raise ValidationError(
            "to_warehouse_id is only meaningful for kind='cross_warehouse'; "
            "an internal movement keeps custody"
        )
    if session.scalar(select(TransferOrder).where(TransferOrder.order_no == order_no)):
        raise ConflictError(f"transfer order {order_no!r} already exists")

    order = TransferOrder(
        order_no=order_no,
        warehouse_id=warehouse_id,
        to_warehouse_id=to_warehouse_id,
        kind=kind,
        state="open",
        reason=reason,
        note=note,
    )
    session.add(order)
    session.flush()

    seen: set[int] = set()
    seq = 0
    for item in lines:
        seq += 1
        line_no = item.get("line_no") or seq
        if line_no in seen:
            raise ValidationError(f"duplicate line_no {line_no}")
        seen.add(line_no)
        identity = session.get(InventoryIdentity, item["identity_id"])
        if identity is None:
            raise ValidationError(f"unknown inventory identity {item['identity_id']}")
        source = session.get(Location, item["from_location_id"])
        target = session.get(Location, item["to_location_id"])
        if source is None or target is None:
            raise ValidationError("unknown source or destination location")
        if source.warehouse_id != warehouse_id:
            raise ValidationError(
                f"source location {source.code} is not in warehouse {warehouse_id}"
            )
        if target.id == source.id:
            raise ValidationError("source and destination are the same location")
        qty = _dec(item["qty"])
        if qty <= 0:
            raise ValidationError(f"qty must be positive, got {qty}")
        product = session.get(Product, identity.product_id)
        if product is not None and product.uom != identity.uom:
            raise UomMismatch(identity.product_id, product.uom, identity.uom)
        validate_stock_quantity(product, qty, identity.uom)
        session.add(
            TransferLine(
                order_id=order.id,
                line_no=line_no,
                product_id=identity.product_id,
                identity_id=identity.id,
                hu_id=item.get("hu_id"),
                qty=qty,
                uom=identity.uom,
                from_location_id=source.id,
                to_location_id=target.id,
                state="open",
            )
        )
    _assert_whole_hu_coverage(
        session, movements=_movements_from_order(order.lines), context="transfer order"
    )
    session.flush()
    record_audit(
        session,
        action="transfer.created",
        entity_type="transfer_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order_no, "kind": kind, "lines": seq},
    )
    return order


def create_transfer_task(
    session: Session,
    *,
    order_id: int,
    task_no: str | None = None,
    actor: str = "system",
) -> WarehouseTask:
    """Turn transfer demand into a task (one line per transfer line)."""
    order = session.get(TransferOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown transfer order {order_id}")
    if order.state in ("completed", "cancelled"):
        raise TaskStateError(f"transfer order {order.order_no} is {order.state}")
    open_lines = [ln for ln in order.lines if ln.state == "open"]
    if not open_lines:
        raise TaskStateError(f"transfer order {order.order_no} has no open line")

    task = WarehouseTask(
        task_no=task_no or f"MV-{order.order_no}",
        kind="transfer",
        warehouse_id=order.warehouse_id,
        state="created",
        source_type="transfer_order",
        source_id=str(order.id),
        note=order.reason or f"transfer {order.order_no}",
    )
    session.add(task)
    session.flush()
    for line_no, line in enumerate(open_lines, start=1):
        identity = session.get(InventoryIdentity, line.identity_id)
        session.add(
            TaskLine(
                task_id=task.id,
                line_no=line_no,
                product_id=line.product_id,
                identity_id=line.identity_id,
                # The pallet that owns this identity travels with it, so the task
                # line names it even when the order did not: otherwise a whole-HU
                # move would post correctly while leaving the HU position behind
                # (I-B6). Partial moves are refused separately.
                hu_id=line.hu_id or (identity.hu_id if identity is not None else None),
                qty=line.qty,
                uom=line.uom,
                from_location_id=line.from_location_id,
                suggested_location_id=line.to_location_id,
                actual_to_location_id=line.to_location_id,
                state="pending",
                confirmed_qty=Decimal(0),
                posted_qty=Decimal(0),
                transfer_line_id=line.id,
            )
        )
        line.state = "in_progress"
    order.state = "in_progress"
    session.flush()
    _assert_whole_hu_coverage(
        session, movements=_movements_from_task(session, task.lines), context="transfer task"
    )
    record_audit(
        session,
        action="task.created",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "kind": "transfer", "lines": len(open_lines)},
    )
    return task


# ---------------------------------------------------------------------------
# starting: in-transit protection
# ---------------------------------------------------------------------------


def _reserved_at(
    session: Session, *, location_id: int, identity_id: int
) -> Decimal:
    """Unfulfilled reservation remainder on this balance key.

    The *remaining* quantity, not the original `qty`: a group that is already
    80% picked has only 20% left to protect, and using `qty` would claim stock
    that has physically left the bin (P0004.2-C F01).
    """
    allocations = session.scalars(
        select(ReservationAllocation)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(
            ReservationAllocation.location_id == location_id,
            ReservationAllocation.identity_id == identity_id,
            ReservationGroup.state.in_(("open", "partially_fulfilled")),
        )
    ).all()
    return sum((_dec(a.remaining) for a in allocations if _dec(a.remaining) > 0), Decimal(0))


def _protected_by_others(
    session: Session,
    *,
    location_id: int,
    identity_id: int,
    quantity_source: str = "FREE",
    exclude_line_id: int | None = None,
) -> Decimal:
    """Quantities already protected by *other* live movements.

    Applies to both kinds: free stock protected by another task is not available
    again, and neither is a reservation another movement already took into
    carriage (P0004.2-C F01).
    """
    stmt = select(func.coalesce(func.sum(TaskTransit.qty), 0)).where(
        TaskTransit.from_location_id == location_id,
        TaskTransit.identity_id == identity_id,
        TaskTransit.state == "PENDING",
        TaskTransit.quantity_source == quantity_source,
    )
    if exclude_line_id is not None:
        stmt = stmt.where(TaskTransit.task_line_id != exclude_line_id)
    return _dec(session.scalar(stmt) or 0)


def executable_quantity(
    session: Session,
    *,
    location_id: int,
    identity_id: int,
    exclude_line_id: int | None = None,
) -> dict[str, Decimal]:
    """How much of this balance key may still be *taken into carriage*.

    A balance key can only be promised once. Two separate budgets exist and each
    is consumed by the movements already under way:

      * **free units** — `on_hand − reserved − held − FREE already protected`
      * **reserved units** — the unfulfilled reservation remainder **minus the
        RESERVED quantity another task has already taken into carriage**

    The second subtraction is what stops two tasks from both claiming the same
    reservation: the reservation covers the stock once, so it may only be
    protected once (P0004.2-C F01).
    """
    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    on_hand = _dec(balance.on_hand) if balance else Decimal(0)
    reserved = _dec(balance.reserved) if balance else Decimal(0)
    held = _dec(balance.held) if balance else Decimal(0)
    protected_free = _protected_by_others(
        session,
        location_id=location_id,
        identity_id=identity_id,
        quantity_source="FREE",
        exclude_line_id=exclude_line_id,
    )
    protected_reserved = _protected_by_others(
        session,
        location_id=location_id,
        identity_id=identity_id,
        quantity_source="RESERVED",
        exclude_line_id=exclude_line_id,
    )
    reserved_remaining = _reserved_at(
        session, location_id=location_id, identity_id=identity_id
    )
    free_available = on_hand - reserved - held - protected_free
    if free_available < 0:
        free_available = Decimal(0)
    reserved_available = min(reserved_remaining, reserved) - protected_reserved
    if reserved_available < 0:
        reserved_available = Decimal(0)
    return {
        "on_hand": on_hand,
        "reserved": reserved,
        "held": held,
        "protected_by_others": protected_free,
        "protected_reserved_by_others": protected_reserved,
        "reserved_remaining": reserved_remaining,
        # What a new movement can actually take, per protection kind.
        "available_free": free_available,
        "available_reserved": reserved_available,
    }


def _transit_plan(
    session: Session, line: TaskLine, *, order: TransferOrder | None
) -> list[tuple[str, Decimal]]:
    """Split one line into the protection each part of its stock needs.

    Reserved stock is already deducted from availability, so moving it must not
    add protection; free stock must be protected or it could be promised twice
    while it is being carried (ADJ-4). A line that moves both gets two records —
    which is why `task_transit` is unique on (line, identity, source).

    The plan never exceeds what is really available: reservations count by their
    **unfulfilled remainder**, and free stock already protected by another live
    movement is not available a second time (F01).
    """
    qty = _dec(line.qty)
    if order is not None and order.kind == "cross_warehouse":
        # Custody changes: the stock is posted into a real bucket, so the source
        # balance is zero and nothing may be protected on top of it.
        return [("IN_TRANSIT", qty)]

    capacity = executable_quantity(
        session,
        location_id=line.from_location_id,
        identity_id=line.identity_id,
        exclude_line_id=line.id,
    )
    # `available_reserved` already excludes what another movement took into
    # carriage, so a second task cannot protect the same reservation.
    reserved_part = min(qty, capacity["available_reserved"])
    free_part = qty - reserved_part
    if free_part > capacity["available_free"]:
        raise TransitError(
            f"line {line.line_no} needs {free_part} free units at "
            f"({line.from_location_id}, identity {line.identity_id}) but only "
            f"{capacity['available_free']} are unprotected "
            f"(on_hand {capacity['on_hand']}, reserved {capacity['reserved']}, "
            f"held {capacity['held']}, free protected by other movements "
            f"{capacity['protected_by_others']})"
        )
    plan: list[tuple[str, Decimal]] = []
    if reserved_part > 0:
        plan.append(("RESERVED", reserved_part))
    if free_part > 0:
        plan.append(("FREE", free_part))
    if not plan:  # pragma: no cover - qty > 0 is enforced by the schema
        raise TransitError(f"line {line.line_no} has nothing to move")
    return plan


def _in_transit_location(session: Session, warehouse_id: int) -> Location:
    """The real bucket a cross-warehouse transfer posts into (§6.4)."""
    location = session.scalar(
        select(Location)
        .join(Zone, Zone.id == Location.zone_id)
        .where(
            Location.warehouse_id == warehouse_id,
            Zone.kind == "in_transit",
            Location.active.is_(True),
        )
        .order_by(Location.code)
    )
    if location is None:
        raise TransitError(
            f"warehouse {warehouse_id} has no active in_transit location; a "
            "cross-warehouse transfer must be able to show where the stock is, so "
            "configure an in_transit zone/location (and it must never be promisable)"
        )
    return location


def start_transfer_task(
    session: Session, task_id: int, *, actor: str = "system", device: str | None = None
) -> dict[str, Any]:
    """Begin the movement and create its protection records.

    Cross-warehouse movements post the stock **into the in_transit bucket** here,
    because custody has changed and the goods must be countable. Internal
    movements keep the stock where it is and protect it instead.
    """
    task = _task(session, task_id)
    if task.kind != "transfer":
        raise TaskStateError(f"task {task.task_no} is a {task.kind} task, not a transfer")
    if task.state not in ("created", "assigned", "in_progress"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot start")

    order = _order_for_task(session, task)
    acquire_scope_lock(session, task.warehouse_id)

    bucket = (
        _in_transit_location(session, task.warehouse_id)
        if order is not None and order.kind == "cross_warehouse"
        else None
    )
    if bucket is not None:
        _lock_target_locations(
            session,
            [bucket.id] + [ln.actual_to_location_id or ln.suggested_location_id for ln in task.lines],
        )

    # Checked before anything is written, including the cross-warehouse path that
    # posts into the in_transit bucket here (A-F5 §6): a wrong HU position must
    # never be produced, let alone be detected later by I-B6.
    _assert_whole_hu_coverage(
        session, movements=_movements_from_task(session, task.lines), context="movement start"
    )

    created: list[dict[str, Any]] = []
    for line in task.lines:
        if line.state != "pending":
            continue
        _assert_dispatchable(session, line=line)
        # 工单授权仅在本仓生效。通用移库会携带同键所有预占，不能把部分实物当成整键搬走。
        _guard_production(session, line.from_location_id, line.identity_id, line.qty, bucket is not None)
        plan = (
            [("IN_TRANSIT", _dec(line.qty))]
            if bucket
            else _transit_plan(session, line, order=order)
        )
        for source, portion in plan:
            session.add(
                TaskTransit(
                    task_line_id=line.id,
                    identity_id=line.identity_id,
                    qty=portion,
                    quantity_source=source,
                    # Always the business source. For IN_TRANSIT the stock has
                    # physically moved to the bucket, and that is exactly what
                    # I-C2 verifies: the source must be empty, never protected.
                    from_location_id=line.from_location_id,
                    to_location_id=line.actual_to_location_id or line.suggested_location_id,
                    from_hu_id=line.hu_id,
                    to_hu_id=line.hu_id,
                    state="PENDING",
                    evidence_ref=device,
                )
            )
        line.state = "in_progress"
        if bucket is not None:
            from factoryflow.services.transfer_remainder import bucket_claims
            pinned = bucket_claims(session, bucket, line, line.qty, starting=True)
            # Custody changes: the stock leaves the source and becomes visible in
            # the bucket. From here `reserved`/`protected` must not also apply.
            identity = session.get(InventoryIdentity, line.identity_id)
            common = dict(
                product_id=identity.product_id,
                uom=line.uom,
                movement_type="transfer_out",
                actor=actor,
                identity_id=identity.id,
                hu_id=line.hu_id,
                note=f"transfer {task.task_no} to warehouse {order.to_warehouse_id}",
            )
            posting = [
                PostingLine(location_id=line.from_location_id, qty_change=-_dec(line.qty), **common),
                PostingLine(location_id=bucket.id, qty_change=_dec(line.qty), **common),
            ]
            post(
                session,
                command_ref=f"transfer-out:{task.task_no}:{line.line_no}",
                payload_hash=compute_payload_hash(posting),
                lines=posting,
                conserving=True,
            )
            # A claim on the goods travels with them: leaving the reservation on the now
            # empty source would reserve nothing while the bucket showed free stock.
            if pinned:
                hu_service.relocate_reserved_with_stock(
                    session, allocations=list(pinned), to_location_id=bucket.id)
            if line.hu_id is not None:
                hu = session.get(HandlingUnit, line.hu_id)
                if hu is not None:
                    hu.location_id = bucket.id
        created.append(
            {
                "line_no": line.line_no,
                "quantity_sources": [source for source, _ in plan],
                "qty": str(line.qty),
                "from_location_id": line.from_location_id,
                "to_location_id": line.actual_to_location_id or line.suggested_location_id,
            }
        )

    task.state = "in_progress"
    task.started_at = task.started_at or _now()
    for line in task.lines:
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
        metadata={
            "task_no": task.task_no,
            "transits": len(created),
            "in_transit_bucket": bucket.id if bucket else None,
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "transits": created,
        "in_transit_location_id": bucket.id if bucket else None,
    }


def loss_scope(session: Session, task, *, include_pending=False) -> dict[str, Any]:
    """The exact loss facts an approval must bind.

    A digest over (transit record, identity, current location, quantity) means an approval
    issued before a second unit went missing cannot be replayed to write off the new one:
    the facts changed, so the subject changed.
    """
    import hashlib
    import json

    states = ("PENDING", "SHORT", "LOST") if include_pending else ("LOST", "SHORT")
    rows = session.execute(
        select(TaskTransit, TaskLine)
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .where(TaskLine.task_id == task.id,
               TaskTransit.state.in_(states))
        .order_by(TaskTransit.id)).all()
    facts = []
    identities: set[int] = set()
    for transit, line in rows:
        location_id = _posting_source(
            session, task, transit)
        facts.append({"transit_id": transit.id, "identity_id": transit.identity_id,
                      "location_id": location_id, "qty": str(_dec(transit.qty)),
                      "uom": line.uom})
        if include_pending:
            facts[-1]["state"] = transit.state
        identities.add(transit.identity_id)
    return {
        "task_id": task.id,
        "task_no": task.task_no,
        "action": "write_off_loss",
        "loss_digest": hashlib.sha256(
            json.dumps(facts, sort_keys=True).encode()).hexdigest(),
        "loss_facts": facts,
        "identity_ids": sorted(identities),
    }


def _guard_production(session, location, identity, qty, crossing):
    occupied = session.scalars(select(ReservationAllocation.group_id)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(ReservationAllocation.location_id == location, ReservationAllocation.identity_id == identity,
               ReservationAllocation.state == "open", ReservationAllocation.qty > ReservationAllocation.fulfilled_qty,
               ReservationGroup.state.in_(("open", "partially_fulfilled")),
               ReservationGroup.source_type == "production_line")).all()
    if not occupied:
        return
    from factoryflow.services.production_progress import in_use
    if in_use(session, occupied):
        raise ConflictError("物料已备料或送达，请从生产工单处理。")
    if crossing:
        raise ConflictError("存在本仓工单占用，不能跨仓调拨，请先核实工单。")
    if _dec(qty) < _reserved_at(session, location_id=location, identity_id=identity):
        raise ConflictError("本次搬运不足以携带同一实物上的全部占用，请核实工单备料。")


def _assert_dispatchable(session: Session, *, line) -> None:
    """Frozen stock does not leave the building.

    A `StockHold` belongs to a business protection (a freeze, a count block, a suspected
    loss). Dispatch moves the balance key, which would strand the hold on an empty source -
    so the protection has to be released first, explicitly, by whoever owns it.
    """
    balance = session.scalar(select(StockBalance).where(
        StockBalance.location_id == line.from_location_id,
        StockBalance.identity_id == line.identity_id))
    if balance is None:
        raise TransitError(
            f"line {line.line_no} has no stock at its source location any more")
    movable = _dec(balance.on_hand) - _dec(balance.held) - _dec(balance.reserved)
    if _dec(balance.held) > 0 and movable < _dec(line.qty) - _reserved_at(
            session, location_id=line.from_location_id, identity_id=line.identity_id):
        raise ConflictError(
            f"line {line.line_no} moves {line.qty} but only {movable} is free of holds; "
            "release the freeze before dispatching it")


def _order_for_task(session: Session, task: WarehouseTask) -> TransferOrder | None:
    if task.source_type != "transfer_order" or task.source_id is None:
        return None
    return session.get(TransferOrder, int(task.source_id))


# ---------------------------------------------------------------------------
# confirm / post
# ---------------------------------------------------------------------------


def _pending_quantity(session: Session, line) -> Decimal:
    total = session.scalar(
        select(func.coalesce(func.sum(TaskTransit.qty), 0)).where(
            TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"))
    return _dec(total)


def _consume_transits(session: Session, rows, *, arrived: Decimal) -> None:
    """Take `arrived` out of the protected quantity, oldest record first."""
    remaining = arrived
    for row in rows:
        if remaining <= 0:
            break
        qty = _dec(row.qty)
        if remaining >= qty:
            row.state = "CONFIRMED_ARRIVAL"
            row.confirmed_at = _now()
            remaining -= qty
        else:
            # A partial load: the record keeps protecting only what is still on the road.
            row.qty = qty - remaining
            remaining = Decimal(0)
    session.flush()


def _declare_short_arrival(session: Session, *, task, line, qty: Decimal,
                           reason: str, actor: str, note: str | None = None):
    """State that the rest is not coming, and record the difference as a fact.

    The units are *not* written off here and no balance is touched: the stock is still in
    the in-transit bucket, and what to do with it (find it, or approve a loss) is a separate
    business decision. What this does is stop pretending the line is still on schedule.
    """
    from factoryflow.domain.transfer import TransferVariance

    rows = session.scalars(select(TaskTransit).where(
        TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING")).all()
    transit = rows[0] if rows else None
    order = _order_for_task(session, task)
    if order is None:
        raise TransitError(f"task {task.task_no} has no transfer order")
    variance = TransferVariance(
        order_id=order.id,
        transfer_line_id=line.transfer_line_id or 0,
        task_id=task.id,
        task_line_id=line.id,
        identity_id=line.identity_id,
        location_id=(transit.to_location_id if transit is not None
                     else (line.actual_to_location_id or line.suggested_location_id)),
        kind="short_arrival",
        expected_qty=qty,
        arrived_qty=Decimal(0),
        short_qty=qty,
        uom=line.uom,
        state="open",
        reason=reason[:200],
        note=note,
    )
    session.add(variance)
    for row in rows:
        row.state = "SHORT"
        row.close_reason = reason[:200]
    session.flush()
    record_audit(
        session,
        action="transfer.short_arrival",
        entity_type="transfer_variance",
        entity_id=variance.id,
        actor_id=actor,
        reason_code="short_arrival",
        metadata={"task_no": task.task_no, "line_no": line.line_no,
                  "short_qty": str(qty), "reason": reason},
    )
    return variance


def record_short_arrival(
    session: Session, *, task_id: int, line_no: int, qty: Decimal | str | None = None,
    reason: str, actor: str = "system",
) -> dict[str, Any]:
    """Accept that part of a delivery will not arrive (without touching stock)."""
    task = _task(session, task_id)
    session.flush()
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    line = session.scalar(select(TaskLine).where(
        TaskLine.task_id == task_id, TaskLine.line_no == line_no))
    if line is None:
        raise ValidationError(f"task {task_id} has no line {line_no}")
    if line.state in ("posted", "cancelled"):
        raise TaskStateError(f"line {line_no} is {line.state}")
    pending = _pending_quantity(session, line)
    if pending <= 0:
        raise TransitError(f"line {line_no} has nothing on the road to declare short")
    amount = pending if qty is None else _dec(qty)
    if amount <= 0 or amount != pending:
        raise TransitError(
            f"line {line_no} protects {pending}; {amount} cannot be declared short")
    variance = _declare_short_arrival(
        session, task=task, line=line, qty=amount, reason=reason, actor=actor)
    session.flush()
    return {"task_id": task.id, "line_no": line_no, "variance_id": variance.id,
            "short_qty": str(amount), "state": variance.state}


def confirm_transfer_line(
    session: Session,
    *,
    task_id: int,
    line_no: int,
    qty: Decimal | str | None = None,
    evidence: Iterable[tuple[str, str]] = (),
    actor: str = "system",
    device: str | None = None,
    note: str | None = None,
    final: bool = False,
) -> dict[str, Any]:
    """Record that the goods are physically at the destination — still no stock.

    `qty` may be smaller than what is on the road: cross-warehouse deliveries arrive in
    parts. `final=True` states that the remainder will not come, which records the
    shortage instead of leaving the line open forever.
    """
    task = _task(session, task_id)
    session.flush()
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    if task.state not in ("in_progress", "paused", "exception", "partially_posted"):
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; confirm needs in_progress/paused/"
            "exception/partially_posted"
        )
    line = session.scalar(
        select(TaskLine).where(TaskLine.task_id == task_id, TaskLine.line_no == line_no)
    )
    if line is None:
        raise ValidationError(f"task {task_id} has no line {line_no}")
    if line.state not in ("in_progress", "confirmed"):
        raise TaskStateError(f"line {line_no} is {line.state}; cannot confirm")
    pending_rows = session.scalars(
        select(TaskTransit).where(
            TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"
        )
    ).all()
    if not pending_rows:
        raise TransitError(
            f"line {line_no} has no pending in-transit record; start the movement first"
        )
    protecting = sum((_dec(t.qty) for t in pending_rows), Decimal(0))

    confirmed = _dec(qty) if qty is not None else _dec(line.qty)
    if not confirmed.is_finite() or confirmed <= 0 or confirmed != round(confirmed, 4):
        raise TransitError("请核对实收数量及精度。")
    if confirmed % 1 and not session.get(Product, line.product_id).decimals_allowed:
        raise TransitError("该物料不允许小数到货。")
    if confirmed > protecting:
        raise TransitError(
            f"line {line_no} is protecting {protecting}; {confirmed} cannot arrive"
        )

    identity = session.get(InventoryIdentity, line.identity_id)
    if pending_rows[0].quantity_source == "IN_TRANSIT":
        from factoryflow.services.transfer_remainder import bucket_claims
        bucket_claims(session, _in_transit_location(session, task.warehouse_id), line, confirmed)
    destination_id = pending_rows[0].to_location_id
    target = session.get(Location, destination_id)
    if target is None:
        raise ValidationError(f"unknown location {destination_id}")
    _validate_transfer_target(
        session, task=task, line=line, identity=identity, target=target, qty=confirmed
    )

    # A partial arrival is a business fact: the units that are here are received now, the
    # rest stays on the road. Nothing is written off implicitly - a shortage only exists
    # once somebody says so (`final=True` here, or accept_short_arrival later).
    _consume_transits(session, pending_rows, arrived=confirmed)
    pending_after = _pending_quantity(session, line)
    if final and pending_after > 0:
        _declare_short_arrival(
            session, task=task, line=line, qty=pending_after,
            reason=note or "destination declared the remainder short", actor=actor,
            note=note)
        pending_after = Decimal(0)

    line.confirmed_qty = _dec(line.confirmed_qty) + confirmed
    line.confirmed_at = _now()
    line.state = "confirmed"
    execution = TaskExecution(
        task_line_id=line.id,
        kind="confirm",
        actor=actor,
        device=device,
        qty=confirmed,
        from_location_id=pending_rows[0].from_location_id,
        to_location_id=target.id,
        note=note,
    )
    session.add(execution)
    session.flush()
    from factoryflow.domain.task import TaskEvidence

    for kind, value in evidence:
        session.add(TaskEvidence(execution_id=execution.id, kind=kind, value=value, actor=actor))
    for row in pending_rows:
        row.evidence_ref = row.evidence_ref or (evidence and dict(evidence).get("scan"))
    if all(ln.state in ("confirmed", "posted", "cancelled") for ln in task.lines):
        task.state = "confirmed"
        task.confirmed_at = task.confirmed_at or _now()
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
            "quantity_sources": [t.quantity_source for t in pending_rows],
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "line_no": line_no,
        "line_state": line.state,
        "confirmed_qty": str(confirmed),
        "posted": False,
    }


def post_transfer_task(session: Session, task_id: int, *, actor: str = "system") -> dict[str, Any]:
    """Move the stock for confirmed lines, conserving, and close the protection."""
    task = _task(session, task_id)
    if task.kind != "transfer":
        raise TaskStateError(f"task {task.task_no} is not a transfer")
    session.flush()
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    if task.state in ("closed", "cancelled", "abandoned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; nothing to post")
    actionable = [ln for ln in task.lines
                  if ln.state == "confirmed"
                  and _dec(ln.confirmed_qty) > _dec(ln.posted_qty)]
    if not actionable:
        raise TaskStateError(f"task {task.task_no} has no confirmed arrival to post")

    # Business origin (`TaskTransit.from_location_id`, kept for I-C2) is not the
    # same thing as the location the stock is *now* posted from: for an IN_TRANSIT
    # movement the units already sit in the bucket, so the pallet check must look
    # at the bucket, otherwise a legitimate cross-warehouse completion is refused
    # for a source that is empty by design (A-F5 §1–3).
    movements: list[tuple[int, Decimal, int, int]] = []
    targets: list[int] = []
    for line in actionable:
        rows = session.scalars(
            select(TaskTransit).where(
                TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"
            )
        ).all()
        if not rows:
            # Everything already arrived and was posted; only the untouched part remains.
            rows = session.scalars(
                select(TaskTransit).where(TaskTransit.task_line_id == line.id)).all()
        if not rows:
            raise TransitError(f"line {line.line_no} lost its in-transit record")
        transit = rows[0]
        posting_source = _posting_source(session, task, transit)
        targets.append(transit.to_location_id)
        movements.append(
            (
                line.identity_id,
                _dec(line.confirmed_qty) - _dec(line.posted_qty),
                posting_source,
                transit.to_location_id,
            )
        )

    _assert_whole_hu_coverage(
        session, movements=movements, context="movement posting"
    )
    _lock_target_locations(session, targets)

    posted_lines: list[dict[str, Any]] = []
    for line in actionable:
        transit_rows = session.scalars(
            select(TaskTransit).where(
                TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"
            )
        ).all()
        if not transit_rows:
            transit_rows = session.scalars(
                select(TaskTransit).where(TaskTransit.task_line_id == line.id)).all()
        transit = transit_rows[0]
        identity = session.get(InventoryIdentity, line.identity_id)
        target = session.get(Location, transit.to_location_id)
        qty = _dec(line.confirmed_qty) - _dec(line.posted_qty)
        _validate_transfer_target(
            session, task=task, line=line, identity=identity, target=target, qty=qty)

        # Reserved stock moves with its reservation: the allocation follows the
        # balance in the same transaction, otherwise the destination would show
        # stock with no reservation and the source would show reserved without
        # stock (S-15).
        # The goods may already be in the in-transit bucket, so the claim is wherever the
        # stock actually is now - not necessarily the line's original source.
        current = _posting_source(session, task, transit)
        if transit.quantity_source == "IN_TRANSIT":
            from factoryflow.services.transfer_remainder import bucket_claims
            bucket_claims(session, session.get(Location, current), line, qty)
        _guard_production(session, current, identity.id, qty, target.warehouse_id != task.warehouse_id)
        pinned = session.scalars(
            select(ReservationAllocation)
            .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
            .where(
                ReservationAllocation.location_id == current,
                ReservationAllocation.identity_id == identity.id,
                ReservationAllocation.qty > ReservationAllocation.fulfilled_qty,
                ReservationGroup.state.in_(("open", "partially_fulfilled")),
            )
            .with_for_update()
        ).all()

        common = dict(
            product_id=identity.product_id,
            uom=line.uom,
            movement_type="transfer",
            actor=actor,
            identity_id=identity.id,
            hu_id=line.hu_id,
            note=f"transfer {task.task_no}",
            task_ref=task.task_no,
        )
        leaving = current
        posting = [
            PostingLine(location_id=leaving, qty_change=-qty, **common),
            PostingLine(location_id=target.id, qty_change=qty, **common),
        ]
        post(
            session,
            # One command per delivery segment: a second partial arrival is a new movement,
            # while a retry of the same segment replays the same command.
            command_ref=f"transfer:{task.task_no}:{line.line_no}:"
                        f"{_dec(line.posted_qty).normalize()}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
            conserving=True,
        )
        if pinned:
            hu_service.relocate_reserved_with_stock(
                session, allocations=list(pinned), to_location_id=target.id
            )
            record_audit(
                session,
                action="reservation.relocate",
                entity_type="task_line",
                entity_id=line.id,
                actor_id=actor,
                metadata={
                    "allocations": [a.id for a in pinned],
                    "from_location_id": transit.from_location_id,
                    "to_location_id": target.id,
                },
            )
        if line.hu_id is not None:
            hu = session.get(HandlingUnit, line.hu_id)
            if hu is not None and _hu_empty_at(session, hu.id, transit.from_location_id):
                hu.location_id = target.id

        line.posted_qty = _dec(line.posted_qty) + qty
        line.posted_at = _now()
        # Full delivery → posted. A part delivered while more is still on the road stays
        # confirmed, so the remaining quantity can still arrive.
        pending_left = _pending_quantity(session, line)
        if pending_left == 0 and _dec(line.posted_qty) >= _dec(line.qty):
            line.state = "posted"
        else:
            line.state = "confirmed"
        session.add(
            TaskExecution(
                task_line_id=line.id,
                kind="post",
                actor=actor,
                qty=qty,
                from_location_id=transit.from_location_id,
                to_location_id=target.id,
            )
        )
        if line.transfer_line_id is not None and pending_left == 0:
            transfer_line = session.get(TransferLine, line.transfer_line_id)
            if transfer_line is not None:
                transfer_line.state = (
                    "completed" if _dec(line.posted_qty) >= _dec(line.qty) else "in_progress")
        posted_lines.append(
            {
                "line_no": line.line_no,
                "qty": str(qty),
                "from_location_id": leaving,
                "to_location_id": target.id,
                "quantity_sources": [r.quantity_source for r in transit_rows],
            }
        )

    done = [ln for ln in task.lines if ln.state in ("posted", "cancelled")]
    if len(done) == len(task.lines):
        task.state = "posted"
        task.posted_at = _now()
        _complete_order(session, task)
    elif posted_lines:
        # S-04c: some lines are done, some are not. That is a real state, not an
        # error — and the stock reflects exactly what was posted.
        task.state = "partially_posted"
    session.flush()
    record_audit(
        session,
        action="transfer.post",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "lines": len(posted_lines), "state": task.state},
    )
    return {"task_id": task.id, "task_state": task.state, "posted_lines": posted_lines}


def _validate_transfer_target(session: Session, *, task, line, identity, target,
                              qty: Decimal) -> None:
    """Destination rules, with the one legitimate difference: another warehouse.

    A cross-warehouse transfer ends in a **different** warehouse by definition, so the
    same-warehouse assertion used for internal movement would refuse every real one. The
    destination must still be an active, allocatable storage location of the *declared*
    target warehouse - crossing a border is not a licence to park stock anywhere.
    """
    order = _order_for_task(session, task)
    if order is not None and order.kind == "cross_warehouse":
        if order.to_warehouse_id is None or target.warehouse_id != order.to_warehouse_id:
            raise TransitError(
                f"location {target.code} is not in the declared target warehouse "
                f"{order.to_warehouse_id}")
        if not target.active:
            raise TransitError(f"location {target.code} is inactive")
        kind = (target.kind or "").lower()
        if kind not in STORAGE_KINDS:
            raise TransitError(
                f"location {target.code} is a {kind!r} location; a delivery goes to "
                f"{STORAGE_KINDS}")
        if not masterdata_service.location_is_allocatable(session, target):
            raise TransitError(
                f"location {target.code} is not allocatable; delivered stock could never "
                "be picked")
        from factoryflow.domain.counting import CountScope
        from factoryflow.services import task_service
        if (inventory_service.scope_gate(session, location_id=target.id, identity_id=identity.id).blocked
                or session.scalar(select(CountScope.id).where(
                    CountScope.location_id == target.id, CountScope.state == "active"))
                or not task_service._capacity_allows(session, location=target, qty=qty)[0]
                or not task_service._mixing_allows(session, location=target, identities=identity)):
            raise ConflictError("目标库位冻结、容量不足或不允许混放。")
        if line.hu_id and qty != line.qty:
            raise ConflictError("请按实际整托办理到货，不能把同一容器拆到两个仓库。")
        task_service._validate_physical(session, location=target, hu_id=line.hu_id,
                                        identity=identity, qty=qty, uom=line.uom)
        return
    _validate_location_rules(session, line=line, identity=identity, target=target, qty=qty)


def _assert_whole_hu_coverage(
    session: Session,
    *,
    movements: list[tuple[int, Decimal, int, int]],
    context: str,
) -> None:
    """A pallet moves with **all** of its content, to one place (A-F5).

    `movements` are the (identity_id, qty, from_location_id, to_location_id) rows
    the caller is about to perform. The unit of protection is the HU's complete
    content across *every* identity it carries: moving one identity in full is
    still a partial pallet move when the pallet holds another identity.

    An HU has exactly one position, so a partial move would leave the same pallet
    holding stock in two locations — the `I-B6-hu-position-mismatch` defect. This
    check runs on the plan *before* any stock is touched; the supported path is
    `hu_service.split()` / repack first, then move the resulting pallet.
    """
    by_hu: dict[int, list[tuple[int, Decimal, int, int]]] = {}
    for row in movements:
        identity = session.get(InventoryIdentity, row[0])
        if identity is None or identity.hu_id is None:
            continue
        by_hu.setdefault(identity.hu_id, []).append(row)

    for hu_id, rows in by_hu.items():
        hu = session.get(HandlingUnit, hu_id)
        if hu is None:  # pragma: no cover - FK guarantees it
            continue
        content = session.execute(
            select(StockBalance, InventoryIdentity)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(InventoryIdentity.hu_id == hu_id, StockBalance.on_hand > 0)
        ).all()
        if not content:
            continue
        content_locations = {balance.location_id for balance, _i in content}
        content_total = sum((_dec(balance.on_hand) for balance, _i in content), Decimal(0))
        covered = sum((_dec(row[1]) for row in rows), Decimal(0))
        destinations = {row[3] for row in rows}
        sources = {row[2] for row in rows}

        if len(content_locations) > 1:
            raise TransitError(
                f"HU {hu.code} already holds stock in {len(content_locations)} "
                f"locations {sorted(content_locations)}; reconcile it before moving"
            )
        if sources != content_locations:
            raise TransitError(
                f"HU {hu.code} is at location {sorted(content_locations)} but the "
                f"{context} moves it from {sorted(sources)}"
            )
        if destinations and len(destinations) > 1:
            raise TransitError(
                f"HU {hu.code} is asked to go to {len(destinations)} locations "
                f"{sorted(destinations)}; split or repack the pallet first — one "
                "pallet has exactly one position"
            )
        if covered != content_total:
            raise TransitError(
                f"HU {hu.code} carries {content_total} across "
                f"{len({_i.id for _b, _i in content})} identity(ies), but the {context} "
                f"covers {covered}; moving part of a pallet would leave its stock in "
                "two locations — split or repack it first (hu_service.split)"
            )


def _movements_from_task(session: Session, task_lines) -> list[tuple[int, Decimal, int, int]]:
    rows: list[tuple[int, Decimal, int, int]] = []
    for line in task_lines:
        destination = line.actual_to_location_id or line.suggested_location_id
        if destination is None:
            continue
        qty = _dec(line.confirmed_qty) if _dec(line.confirmed_qty) > 0 else _dec(line.qty)
        rows.append((line.identity_id, qty, line.from_location_id, destination))
    return rows


def _movements_from_order(order_lines) -> list[tuple[int, Decimal, int, int]]:
    return [
        (line.identity_id, _dec(line.qty), line.from_location_id, line.to_location_id)
        for line in order_lines
        if line.state != "cancelled"
    ]


def _posting_source(
    session: Session, task: WarehouseTask, transit: TaskTransit
) -> int:
    """Where the stock physically is right now for this transit row.

    `IN_TRANSIT` rows keep the business origin in `from_location_id` (that is what
    I-C2 verifies is empty), while the units are actually in the bucket. Every
    other source keeps the stock on the source location.
    """
    if transit.quantity_source == "IN_TRANSIT":
        return _in_transit_location(session, task.warehouse_id).id
    return transit.from_location_id


def _hu_empty_at(session: Session, hu_id: int, location_id: int) -> bool:
    remaining = session.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(
            InventoryIdentity.hu_id == hu_id,
            StockBalance.location_id == location_id,
            StockBalance.on_hand > 0,
        )
    )
    return _dec(remaining) == 0


def close_transfer_order(
    session: Session, *, order_id: int, actor: str = "system",
) -> dict[str, Any]:
    """Close a delivery that ended short, stating the shortage as an accepted fact.

    Closing is a decision, so it is explicit: the remaining in-transit protection is
    released by accepting the shortage, and the order closes only when posted quantity
    plus accepted shortage covers the demand.
    """
    from factoryflow.domain.transfer import TransferVariance

    order = session.get(TransferOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown transfer order {order_id}")
    if order.state == "completed":
        # Everything already arrived and was posted: closing again is a statement of fact,
        # not an error.
        return {"order_id": order.id, "state": order.state, "replayed": True}
    if order.state == "cancelled":
        raise TaskStateError(f"transfer order {order.order_no} is cancelled")
    acquire_scope_lock(session, order.warehouse_id)
    session.expire_all()
    order = session.get(TransferOrder, order_id)

    still_open: list[str] = []
    for line in order.lines:
        if line.state == "completed":
            continue
        open_variances = session.scalars(select(TransferVariance).where(
            TransferVariance.order_id == order.id,
            TransferVariance.transfer_line_id == line.id,
            TransferVariance.state == "open")).all()
        for variance in open_variances:
            variance.state = "accepted"
            variance.resolved_at = _now()
            variance.resolved_by = actor
        if not _line_settled(session, order, line):
            still_open.append(line.line_no)

    if still_open:
        raise TransitError(
            f"order {order.order_no} still has undelivered quantity on lines "
            f"{sorted(still_open)}: receive it, or declare it short and write the stock "
            "off before closing")

    for line in order.lines:
        line.state = "completed"
    order.state = "completed"
    session.flush()
    record_audit(
        session,
        action="transfer.completed",
        entity_type="transfer_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order.order_no,
                  "lines": len(order.lines),
                  "short": str(_dec(session.scalar(
                      select(func.coalesce(func.sum(TransferVariance.short_qty), 0)).where(
                          TransferVariance.order_id == order.id,
                          TransferVariance.state == "accepted")) or 0))},
    )
    return {"order_id": order.id, "state": order.state}


def _line_settled(session: Session, order, line) -> bool:
    """Delivered to the destination, or *written off* — nothing else settles a line.

    An accepted shortage that still sits in the in-transit bucket is not settled: the units
    are on the books, so closing would pretend they were delivered. They must be written
    off (approval + posting) or arrive.
    """
    posted = session.scalar(
        select(func.coalesce(func.sum(TaskLine.posted_qty), 0))
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(WarehouseTask.source_type == "transfer_order",
               WarehouseTask.source_id == str(order.id),
               TaskLine.transfer_line_id == line.id))
    written = session.scalar(
        select(func.coalesce(func.sum(TaskTransit.qty), 0))
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(WarehouseTask.source_type == "transfer_order",
               WarehouseTask.source_id == str(order.id),
               TaskLine.transfer_line_id == line.id,
               TaskTransit.state == "LOST_WRITTEN_OFF"))
    return _dec(posted) + _dec(written) >= _dec(line.qty)


def _complete_order(session: Session, task: WarehouseTask) -> None:
    order = _order_for_task(session, task)
    if order is None:
        return
    if all(ln.state in ("completed", "cancelled") for ln in order.lines):
        order.state = "completed"
        order.closed_at = _now()


# ---------------------------------------------------------------------------
# recovery: pause / exception / resume / takeover
# ---------------------------------------------------------------------------


def pause_task(
    session: Session, task_id: int, *, reason: str, actor: str = "system"
) -> WarehouseTask:
    """Stop the work. Stock and protection are untouched."""
    task = _task(session, task_id)
    if task.state not in ("in_progress", "assigned", "exception"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot pause")
    if not reason:
        raise ValidationError("a pause reason is required")
    previous = task.state
    task.state = "paused"
    for line in task.lines:
        session.add(
            TaskExecution(task_line_id=line.id, kind="retry", actor=actor, note=f"pause: {reason}")
        )
    session.flush()
    record_audit(
        session,
        action="task.paused",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        reason_code="task_paused",
        metadata={"task_no": task.task_no, "from_state": previous, "reason": reason},
    )
    return task


def resume_task(
    session: Session, task_id: int, *, reason: str | None = None, actor: str = "system"
) -> WarehouseTask:
    task = _task(session, task_id)
    if task.state not in ("paused", "exception"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot resume")
    previous = task.state
    task.state = "in_progress"
    for line in task.lines:
        session.add(
            TaskExecution(
                task_line_id=line.id,
                kind="retry",
                actor=actor,
                note=f"resume from {previous}" + (f": {reason}" if reason else ""),
            )
        )
    session.flush()
    record_audit(
        session,
        action="task.resumed",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "from_state": previous},
    )
    return task


def mark_exception(
    session: Session,
    task_id: int,
    *,
    reason_code: str,
    note: str | None = None,
    actor: str = "system",
) -> WarehouseTask:
    """Something went wrong on the floor. No arrival may be claimed from here."""
    task = _task(session, task_id)
    if task.state in ("posted", "closed", "cancelled", "abandoned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot mark exception")
    if not reason_code:
        raise ValidationError("a reason_code is required")
    task.state = "exception"
    for line in task.lines:
        if line.state in ("pending", "in_progress"):
            session.add(
                TaskExecution(
                    task_line_id=line.id,
                    kind="retry",
                    actor=actor,
                    note=f"exception: {reason_code}",
                )
            )
    session.flush()
    record_audit(
        session,
        action="task.exception",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        outcome="failure",
        reason_code=reason_code,
        metadata={"task_no": task.task_no, "note": note},
    )
    return task


def takeover_task(
    session: Session,
    task_id: int,
    *,
    from_actor: str,
    to_actor: str,
    evidence: Iterable[tuple[str, str]] = (),
    reason: str,
    actor: str = "system",
) -> WarehouseTask:
    """Hand the work to a human (or a different executor), with the chain recorded.

    The task keeps its stock state: a takeover changes *who*, never *what
    happened*. Every takeover leaves an execution row and audit entry naming both
    sides, so the chain can be reconstructed during a dispute.
    """
    from factoryflow.domain.task import TaskEvidence

    task = _task(session, task_id)
    if task.state in ("posted", "closed", "cancelled", "abandoned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot take over")
    if not from_actor or not to_actor:
        raise ValidationError("from_actor and to_actor are required")
    if from_actor == to_actor:
        raise ValidationError("a takeover must change the executor")

    task.assigned_to = to_actor
    if task.state in ("exception", "paused"):
        task.state = "in_progress"
    for line in task.lines:
        execution = TaskExecution(
            task_line_id=line.id,
            kind="retry",
            actor=actor,
            note=f"manual_override {from_actor} → {to_actor}: {reason}",
        )
        session.add(execution)
        session.flush()
        for kind, value in evidence:
            session.add(
                TaskEvidence(execution_id=execution.id, kind=kind, value=value, actor=actor)
            )
    session.flush()
    record_audit(
        session,
        action="task.manual_override",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        reason_code="manual_override",
        metadata={
            "task_no": task.task_no,
            "from_actor": from_actor,
            "to_actor": to_actor,
            "reason": reason,
            "evidence": [dict([item]) for item in evidence],
        },
    )
    return task


# ---------------------------------------------------------------------------
# cancellation / abandonment / compensation
# ---------------------------------------------------------------------------


def cancel_transfer_task(
    session: Session, task_id: int, *, reason: str, actor: str = "system"
) -> WarehouseTask:
    """Cancel before anything is posted: release protection, post nothing.

    For a cross-warehouse transfer started already, the stock sits in the
    in_transit bucket, so cancelling posts it back (`transfer_in`) — that is a
    real movement, not a bookkeeping undo.
    """
    task = _task(session, task_id)
    session.flush()
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    if task.state in ("posted", "closed"):
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; reversing a posted movement is a "
            "compensation, not a cancellation"
        )
    if task.state == "partially_posted":
        # Part of the stock already moved. A plain cancel would leave that
        # movement in place while pretending the work never happened, and the
        # pending protections of the rest would vanish without an explanation
        # (P0004.2-C F02).
        raise TaskStateError(
            f"task {task.task_no} is partially_posted: some lines already moved stock. "
            "Cancel is refused — use compensation (CAP-MV-002) so the posted part is "
            "reversed by a recorded movement and the remaining protection is released "
            "with a reason"
        )
    if task.state == "cancelled":
        return task
    if task.state == "abandoned":
        raise TaskStateError(f"task {task.task_no} is already abandoned")
    if not reason:
        raise ValidationError("a cancellation reason is required")

    for line in task.lines:
        if session.scalar(select(TaskTransit.id).where(TaskTransit.task_line_id == line.id,
                TaskTransit.quantity_source == "IN_TRANSIT", TaskTransit.state != "PENDING")) or (
                _dec(line.confirmed_qty) and session.scalar(select(TaskTransit.id).where(
                    TaskTransit.task_line_id == line.id, TaskTransit.quantity_source == "IN_TRANSIT"))):
            raise ConflictError("已确认到货或在途差异未清，不能普通撤回。请核对交接和过账。")
        cancel_rows = session.scalars(
            select(TaskTransit).where(
                TaskTransit.task_line_id == line.id, TaskTransit.state == "PENDING"
            )
        ).all()
        for transit in cancel_rows:
            if transit.quantity_source == "IN_TRANSIT":
                identity = session.get(InventoryIdentity, line.identity_id)
                bucket = _in_transit_location(session, task.warehouse_id)
                from factoryflow.services.transfer_remainder import before_cancel
                claims = before_cancel(session, task, line, transit, identity, bucket)
                common = dict(
                    product_id=identity.product_id,
                    uom=line.uom,
                    movement_type="transfer_in",
                    actor=actor,
                    identity_id=identity.id,
                    hu_id=line.hu_id,
                    note=f"cancel {task.task_no}: {reason}",
                )
                posting = [
                    PostingLine(
                        location_id=bucket.id, qty_change=-_dec(transit.qty), **common
                    ),
                    PostingLine(
                        location_id=line.from_location_id, qty_change=_dec(transit.qty), **common
                    ),
                ]
                post(
                    session,
                    command_ref=f"transfer-cancel:{task.task_no}:{line.line_no}",
                    payload_hash=compute_payload_hash(posting),
                    lines=posting,
                    conserving=True,
                )
                if claims:
                    hu_service.relocate_reserved_with_stock(
                        session, allocations=claims, to_location_id=line.from_location_id)
                    record_audit(session, action="reservation.relocate", entity_type="task_line",
                                 entity_id=line.id, actor_id=actor, metadata={
                                     "allocations": [a.id for a in claims], "from": bucket.id,
                                     "to": line.from_location_id, "reason": reason})
                if line.hu_id is not None:
                    hu = session.get(HandlingUnit, line.hu_id)
                    if hu is not None:
                        hu.location_id = line.from_location_id
            transit.state = "CANCELLED"
            transit.close_reason = reason
        if line.state != "posted":
            line.state = "cancelled"
        session.add(TaskExecution(task_line_id=line.id, kind="cancel", actor=actor, note=reason))
        if line.transfer_line_id is not None:
            transfer_line = session.get(TransferLine, line.transfer_line_id)
            if transfer_line is not None:
                transfer_line.state = "cancelled"

    task.cancelled_from_state = task.state
    task.state = "cancelled"
    task.cancelled_at = _now()
    task.cancel_reason = reason
    order = _order_for_task(session, task)
    if order is not None and all(ln.state in ("completed", "cancelled")
                                 for ln in order.lines):
        order.state = "cancelled"
        order.closed_at = _now()
    session.flush()
    record_audit(
        session,
        action="task.cancelled",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        reason_code="task_cancelled",
        metadata={"task_no": task.task_no, "from_state": task.cancelled_from_state, "reason": reason},
    )
    return task


@dataclass(frozen=True)
class CompensationLine:
    """One posted line of the *actual* compensation set, decided under the lock.

    Built from the rows that really exist (line, identity, transit segments, ledger
    and relocated reservations), never from a pre-lock view: the set is both what
    gets authorised and what gets reversed (W4-5 final).
    """

    line: TaskLine
    identity: InventoryIdentity
    qty: Decimal
    reverse_source_location_id: int
    reverse_target_location_id: int
    transits: tuple[TaskTransit, ...]
    confirmed: tuple[TaskTransit, ...]
    pinned_allocations: tuple[ReservationAllocation, ...]
    hu_id: int | None
    ledger_row_ids: tuple[int, ...]


def _compensation_plan(
    session: Session, task: WarehouseTask, *, lock: bool = True
) -> list[CompensationLine]:
    """Work out what compensating this task really means, from the rows on disk.

    A line may carry several transit segments (RESERVED + FREE, `_transit_plan`), so
    the confirmed quantity is the **sum of its confirmed arrivals**, not "the first
    transit row". Anything that cannot be reversed under the current rules is refused
    with a reason instead of being silently skipped.
    """
    plan: list[CompensationLine] = []
    for line in sorted(task.lines, key=lambda ln: ln.line_no):
        if line.state != "posted":
            continue
        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise TransitError(
                f"line {line.line_no} has no inventory identity to reverse"
            )
        posted_qty = _dec(line.posted_qty) if line.posted_qty is not None else D0
        if posted_qty <= 0:
            raise TransitError(
                f"line {line.line_no} has no posted quantity to compensate"
            )
        transit_stmt = (
            select(TaskTransit)
            .where(TaskTransit.task_line_id == line.id)
            .order_by(TaskTransit.id)
        )
        if lock:
            transit_stmt = transit_stmt.with_for_update()
        transits = tuple(session.scalars(transit_stmt).all())
        if not transits:
            raise TransitError(
                f"line {line.line_no} has no transit record; its protection history is unknown"
            )
        confirmed = tuple(t for t in transits if t.state == "CONFIRMED_ARRIVAL")
        if not confirmed:
            raise TransitError(
                f"line {line.line_no} has no confirmed arrival to reverse"
            )
        pending = [t for t in transits if t.state != "CONFIRMED_ARRIVAL"]
        if pending:
            raise TransitError(
                f"line {line.line_no} is posted but still has {len(pending)} unconfirmed "
                "transit record(s); refusing to guess which part arrived"
            )
        confirmed_qty = sum((_dec(t.qty) for t in confirmed), D0)
        if confirmed_qty != posted_qty:
            raise TransitError(
                f"line {line.line_no} was posted for {posted_qty} but its confirmed "
                f"transits hold {confirmed_qty}; the compensation set is ambiguous"
            )
        pairs: set[tuple[int, int]] = set()
        for transit in confirmed:
            if transit.identity_id != line.identity_id:
                raise TransitError(
                    f"line {line.line_no} transit {transit.id} moves a different identity"
                )
            if transit.from_location_id is None or transit.to_location_id is None:
                raise TransitError(
                    f"line {line.line_no} transit {transit.id} has no source/target location"
                )
            if transit.quantity_source not in ("RESERVED", "FREE"):
                raise TransitError(
                    f"line {line.line_no} transit {transit.id} used quantity_source "
                    f"{transit.quantity_source}; only in-warehouse RESERVED/FREE moves can "
                    "be compensated by the current rules (cross-warehouse custody would need "
                    "a new business decision)"
                )
            pairs.add((transit.from_location_id, transit.to_location_id))
        if len(pairs) != 1:
            raise TransitError(
                f"line {line.line_no} has confirmed transits with different endpoints "
                f"{sorted(pairs)}; there is no single movement to reverse"
            )
        from_location_id, to_location_id = next(iter(pairs))
        if (
            line.from_location_id is not None
            and line.from_location_id != from_location_id
        ):
            raise TransitError(
                f"line {line.line_no} transit source {from_location_id} disagrees with "
                f"its line ({line.from_location_id})"
            )
        if (
            line.actual_to_location_id is not None
            and line.actual_to_location_id != to_location_id
        ):
            raise TransitError(
                f"line {line.line_no} transit target {to_location_id} disagrees with "
                f"its line ({line.actual_to_location_id})"
            )
        from_location = session.get(Location, from_location_id)
        to_location = session.get(Location, to_location_id)
        if from_location is None or to_location is None:
            raise TransitError(f"line {line.line_no} transit endpoints do not exist")
        if from_location.warehouse_id != to_location.warehouse_id:
            raise TransitError(
                f"line {line.line_no} moves stock across warehouses "
                f"({from_location.warehouse_id} -> {to_location.warehouse_id}); the current "
                "rules define no safe compensation for custody change"
            )
        if to_location.warehouse_id != task.warehouse_id:
            raise TransitError(
                f"line {line.line_no} target is outside task warehouse "
                f"{task.warehouse_id}"
            )
        # The original movement is identified by the *stored* task reference on the ledger
        # row plus the identity and the two locations, not by a command naming convention:
        # a delivery that arrived in several segments must still find every one of its
        # commands, and another line must never stand in for this one (W4-5 final).
        expected_command = f"transfer:{task.task_no}:{line.line_no}"
        ledger_stmt = (
            select(StockLedger)
            .join(PostingCommand, PostingCommand.id == StockLedger.command_id)
            .where(
                # The line's own commands: `transfer:<task>:<line>` plus its delivery
                # segments. Another line of the same task carries a different prefix and is
                # therefore not part of this line's movement.
                PostingCommand.command_ref.like(
                    f"transfer:{task.task_no}:{line.line_no}%"),
                StockLedger.task_ref == task.task_no,
                StockLedger.identity_id == line.identity_id,
                StockLedger.movement_type.in_(("transfer", "transfer_out")),
                StockLedger.location_id.in_((from_location_id, to_location_id)),
            )
            .order_by(StockLedger.id)
        )
        if lock:
            ledger_stmt = ledger_stmt.with_for_update()
        ledger_rows = tuple(session.scalars(ledger_stmt).all())
        if not ledger_rows:
            raise TransitError(
                f"line {line.line_no} has no original movement ({expected_command}); "
                "nothing proves what to reverse"
            )
        # Every segment of this line must be conserving, and together they must equal what
        # the line posted: a delivery that arrived in two parts is still one movement.
        out_rows = [r for r in ledger_rows if r.location_id == from_location_id]
        in_rows = [r for r in ledger_rows if r.location_id == to_location_id]
        removed = sum((_dec(r.qty_change) for r in out_rows), D0)
        added = sum((_dec(r.qty_change) for r in in_rows), D0)
        if not out_rows or not in_rows or removed != -posted_qty or added != posted_qty:
            raise TransitError(
                f"line {line.line_no} movement {expected_command} is not a conserving "
                f"set for {posted_qty} ({removed} out, {added} in)"
            )
        for row in ledger_rows:
            if row.movement_type != "transfer":
                raise TransitError(
                    f"line {line.line_no} movement is {row.movement_type!r}, not a transfer"
                )
        pinned_stmt = (
            select(ReservationAllocation)
            .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
            .where(
                ReservationAllocation.location_id == to_location_id,
                ReservationAllocation.identity_id == line.identity_id,
                ReservationGroup.state.in_(("open", "partially_fulfilled")),
            )
            .order_by(ReservationAllocation.id)
        )
        if lock:
            pinned_stmt = pinned_stmt.with_for_update()
        pinned = tuple(session.scalars(pinned_stmt).all())
        # Reservation compensation must be traceable. The model records no link
        # between a reservation slice and the movement that carried it, so only the
        # quantity is available as evidence - and a quantity is not a link (§1).
        reserved_moved = sum(
            (_dec(t.qty) for t in confirmed if t.quantity_source == "RESERVED"), D0
        )
        active_pinned = sum((_dec(a.qty) - _dec(a.fulfilled_qty) for a in pinned), D0)
        if reserved_moved == 0:
            # A free move carries no claim, so any reservation sitting at the target
            # was created afterwards and must not be relocated.
            if active_pinned > 0:
                raise TransitError(
                    f"line {line.line_no} moved free stock but {active_pinned} of "
                    "reserved claim now sits at the target; it cannot be attributed to "
                    "this movement"
                )
            pinned = ()
        # A move that carried reserved claim cannot be compensated safely: nothing in
        # the model ties a reservation slice to the movement that carried it (there is
        # no reservation history), so the active slices at the target may equally be
        # later additions. Refusing is the only honest answer; relocating them would
        # guess (RP-01 W4-5 decision, support boundary recorded in the handoff).
        if reserved_moved > 0:
            raise TransitError(
                f"line {line.line_no} moved {reserved_moved} of reserved (or mixed "
                "reserved/free) claim; the model records no reservation history, so the "
                "original reservation cannot be told apart from a later one and the "
                "compensation scope cannot be proven"
            )
        plan.append(
            CompensationLine(
                line=line,
                identity=identity,
                qty=posted_qty,
                reverse_source_location_id=to_location_id,
                reverse_target_location_id=from_location_id,
                transits=transits,
                confirmed=confirmed,
                pinned_allocations=pinned,
                hu_id=line.hu_id,
                ledger_row_ids=tuple(row.id for row in ledger_rows),
            )
        )
    return plan


def _pending_releases(
    session: Session, task: WarehouseTask, *, lock: bool = True
) -> list[tuple[TaskLine, TaskTransit]]:
    """Unposted lines release their PENDING protection when compensating (F02)."""
    releases: list[tuple[TaskLine, TaskTransit]] = []
    for line in sorted(task.lines, key=lambda ln: ln.line_no):
        if line.state == "posted":
            continue
        stmt = (
            select(TaskTransit)
            .where(
                TaskTransit.task_line_id == line.id,
                TaskTransit.state == "PENDING",
            )
            .order_by(TaskTransit.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        for transit in session.scalars(stmt):
            releases.append((line, transit))
    return releases


def _release_facts(session: Session, line: TaskLine, transit: TaskTransit) -> list:
    """The business facts of one released protection (W4-5 §3)."""
    from factoryflow.domain.transfer import TransferLine

    transfer_line = (
        session.get(TransferLine, line.transfer_line_id)
        if line.transfer_line_id is not None
        else None
    )
    return [
        line.id,
        line.line_no,
        line.state,
        transit.id,
        transit.state,
        transit.identity_id,
        str(transit.qty),
        transit.quantity_source,
        transit.from_location_id,
        transit.to_location_id,
        transit.from_hu_id,
        transit.to_hu_id,
        line.hu_id,
        None if transfer_line is None else transfer_line.id,
        None if transfer_line is None else transfer_line.order_id,
        None if transfer_line is None else transfer_line.state,
        None if transfer_line is None else transfer_line.identity_id,
        None if transfer_line is None else transfer_line.line_no,
        None if transfer_line is None else str(transfer_line.qty),
    ]


def _cancelled_line_facts(
    session: Session, task: WarehouseTask, releases: list[tuple[TaskLine, TaskTransit]]
) -> list[list]:
    """Unposted lines whose cancellation this compensation performs (no PENDING row)."""
    from factoryflow.domain.transfer import TransferLine

    released = {line.id for line, _ in releases}
    facts: list[list] = []
    for line in sorted(task.lines, key=lambda ln: ln.line_no):
        if line.state == "posted" or line.id in released:
            continue
        transfer_line = (
            session.get(TransferLine, line.transfer_line_id)
            if line.transfer_line_id is not None
            else None
        )
        facts.append(
            [
                line.id,
                line.line_no,
                line.state,
                line.identity_id,
                str(line.qty),
                line.from_location_id,
                line.actual_to_location_id,
                line.hu_id,
                None if transfer_line is None else transfer_line.id,
                None if transfer_line is None else transfer_line.order_id,
                None if transfer_line is None else transfer_line.state,
            ]
        )
    return facts


def _require_compensation_grant(grant, scope: dict[str, Any]) -> None:
    """The approval must name *this* compensation, not merely a task (W4-5 §4).

    A scope of only `task_id` would keep authorising a compensation whose lines,
    quantities or transit segments changed after the approval, so the facts it
    binds (task number, action and the fact digest) are required separately.
    """
    # An unresolvable plan must never become an executable approval: the digest of a
    # plan that could not be built is a placeholder, not evidence (§3).
    if str(scope.get("digest", "")).startswith("unresolvable:"):
        raise TransitError(
            f"compensation of task {scope.get('task_no')} cannot be resolved "
            f"({scope['digest']}); no approval may authorise it"
        )
    for field in ("task_id", "task_no", "action", "digest"):
        if grant.scope.get(field) != scope[field]:
            raise TransitError(
                f"approval grant {getattr(grant, 'grant_id', '?')} does not bind "
                f"{field} of this compensation"
            )
    if not grant.covers("CAP-MV-002", scope):
        raise TransitError(
            f"approval grant {getattr(grant, 'grant_id', '?')} does not cover this "
            f"compensation (task {scope['task_no']}, {scope['line_count']} line(s), "
            f"{scope['total_qty']} units, digest {scope['digest'][:12]}...)"
        )


def compensation_scope(
    session: Session,
    task: WarehouseTask,
    *,
    plan: list[CompensationLine] | None = None,
    lock: bool = False,
) -> dict[str, Any]:
    """The business facts an approval for this compensation must bind (W4-5 §4).

    Reused by the approval issuer and by the service under the lock, so an approval
    granted for another line, quantity, transit set or reservation state cannot
    authorise a later, different compensation.
    """
    try:
        plan = _compensation_plan(session, task, lock=lock) if plan is None else plan
        releases = _pending_releases(session, task, lock=lock)
    except DomainError as exc:
        # An approval may be *requested* for a task that turns out not to be safely
        # compensable; that is decided under the lock by the service. The scope still
        # names the task so the grant cannot be reused for a different one.
        return {
            "task_id": task.id,
            "task_no": task.task_no,
            "action": "compensate",
            "digest": f"unresolvable:{getattr(exc, 'code', 'ERROR')}",
            "line_count": -1,
            "total_qty": "0",
        }
    lines = [
        {
            "line_no": entry.line.line_no,
            "line_id": entry.line.id,
            "identity_id": entry.identity.id,
            "hu_id": entry.hu_id,
            "qty": str(entry.qty),
            "reverse_from": entry.reverse_source_location_id,
            "reverse_to": entry.reverse_target_location_id,
            "transits": [
                [t.id, t.state, str(t.qty), t.quantity_source, t.from_location_id,
                 t.to_location_id]
                for t in entry.transits
            ],
            "pinned_allocations": [a.id for a in entry.pinned_allocations],
            "ledger_rows": list(entry.ledger_row_ids),
        }
        for entry in plan
    ]
    scope = {
        "task_id": task.id,
        "task_no": task.task_no,
        "task_state": task.state,
        "action": "compensate",
        "lines": lines,
        # The released protection is part of the subject: its id, state, identity, the
        # quantity and where that claim came from, the endpoints, the HU, and the
        # transfer line whose cancellation rides along with it (§3).
        "releases": [
            _release_facts(session, line, transit) for line, transit in releases
        ],
        # Unposted lines without a PENDING transit are still cancelled (the original
        # cancel semantics), so their transfer lines change too and must be bound.
        "cancelled_lines": [
            facts for facts in _cancelled_line_facts(session, task, releases)
        ],
    }
    digest = sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        "task_id": task.id,
        "task_no": task.task_no,
        "action": "compensate",
        "digest": digest,
        "line_count": len(lines),
        "total_qty": str(sum((entry.qty for entry in plan), D0)),
    }


def _original_command_ref(session: Session, task, *, line, identity_id: int) -> str | None:
    """The command that posted this line's movement, if the ledger still names it."""
    from factoryflow.domain.models import PostingCommand as _Command
    from factoryflow.domain.models import StockLedger as _Ledger

    row = session.execute(
        select(_Ledger.command_id).where(
            _Ledger.identity_id == identity_id,
            _Ledger.task_ref == task.task_no,
            _Ledger.movement_type.not_in(("transfer_compensate",)),
        ).order_by(_Ledger.id).limit(1)
    ).scalar()
    if row is None:
        return None
    return session.scalar(select(_Command.command_ref).where(_Command.id == row))


def compensate_transfer_task(
    session: Session,
    task_id: int,
    *,
    reason: str,
    actor: str = "system",
    data_scope=None,
    grant=None,
) -> dict[str, Any]:
    """Undo posted movements by moving the stock back — never by editing history.

    S-04e: the original ledger rows stay; a reversing conserving pair is posted per
    line with movement_type `transfer_compensate`, and the task is marked abandoned.

    W4-5 final: the *whole* decision happens under the warehouse lock -
    1. locate the task's warehouse and take the existing scope lock;
    2. lock the task row, refresh and re-read the task and its lines;
    3. re-judge kind, state and compensability (a parallel compensation loses here);
    4. build the real compensation set (multi-transit aware) inside the lock;
    5. authorise that exact set (object scope) and require the approval to bind it;
    6. execute the same set - never a pre-lock collection.
    """
    task = _task(session, task_id)
    if not reason:
        raise ValidationError("a compensation reason is required")

    acquire_scope_lock(session, task.warehouse_id)

    # Lock the task row and re-read everything from disk: a pre-lock view may be stale.
    session.execute(
        select(WarehouseTask).where(WarehouseTask.id == task_id).with_for_update()
    )
    session.expire_all()
    task = _task(session, task_id)
    if task.kind not in ("transfer", "putaway", "pick"):
        raise TaskStateError(
            f"task {task.task_no} is a {task.kind} task; it has no movement to compensate"
        )
    if task.state == "abandoned":
        raise TaskStateError(
            f"task {task.task_no} was already compensated; a second compensation would "
            "reverse the same movement twice"
        )
    if session.scalar(select(TaskTransit.id).join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
                      .where(TaskLine.task_id == task.id, TaskTransit.state == "RETURNED")):
        raise TransitError("已有实返余量，不得按整单反向冲销。")
    if task.state not in ("posted", "partially_posted"):
        raise TaskStateError(
            f"task {task.task_no} is {task.state}; only posted work can be compensated"
        )

    releases = _pending_releases(session, task)

    if data_scope is not None:
        from factoryflow.security.authorization import authorize_transfer_compensation

        # Object scope first (a foreign line/owner/warehouse is refused before any
        # deeper history checks), then the real compensation set that will be
        # reversed - and the approval must bind exactly those facts.
        plan = authorize_transfer_compensation(session, data_scope, task)
        if not plan:
            raise TaskStateError(f"task {task.task_no} has no posted line to compensate")
        if grant is None:
            raise TransitError(
                "compensating a posted movement needs a verified approval grant"
            )
        scope = compensation_scope(session, task, plan=plan)
        _require_compensation_grant(grant, scope)
    else:
        plan = _compensation_plan(session, task, lock=True)
        if not plan:
            raise TaskStateError(f"task {task.task_no} has no posted line to compensate")

    if grant is not None and data_scope is None:
        _require_compensation_grant(grant, compensation_scope(session, task, plan=plan))

    # Whole-pallet move: the reverse movement must carry the HU's complete content.
    _assert_whole_hu_coverage(
        session,
        movements=[
            (
                entry.identity.id,
                entry.qty,
                entry.reverse_source_location_id,
                entry.reverse_target_location_id,
            )
            for entry in plan
        ],
        context="movement compensation",
    )
    _lock_target_locations(session, [entry.reverse_target_location_id for entry in plan])

    compensated: list[dict[str, Any]] = []
    for entry in plan:
        line = entry.line
        common = dict(
            product_id=entry.identity.product_id,
            uom=line.uom,
            movement_type="transfer_compensate",
            actor=actor,
            identity_id=entry.identity.id,
            hu_id=entry.hu_id,
            note=f"compensate {task.task_no}: {reason}",
            task_ref=task.task_no,
        )
        posting = [
            PostingLine(
                location_id=entry.reverse_source_location_id,
                qty_change=-entry.qty,
                **common,
            ),
            PostingLine(
                location_id=entry.reverse_target_location_id,
                qty_change=entry.qty,
                **common,
            ),
        ]
        post(
            session,
            command_ref=f"transfer-compensate:{task.task_no}:{line.line_no}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
            conserving=True,
            # A real link to the command being reversed, not a string in a note: the trace
            # walks original → compensation and compensation → original (CAP-AUD-004).
            compensates_ref=_original_command_ref(
                session, task, line=line, identity_id=entry.identity.id),
            approval_ref=None if grant is None else grant.grant_id,
        )
        # Reserved stock moved with the goods when the task posted; the reverse move
        # must bring the reservation back with them, otherwise the source balance
        # would be reserved without stock and the destination the opposite.
        if entry.pinned_allocations:
            hu_service.relocate_reserved_with_stock(
                session,
                allocations=list(entry.pinned_allocations),
                to_location_id=entry.reverse_target_location_id,
            )
            record_audit(
                session,
                action="reservation.relocate",
                entity_type="task_line",
                entity_id=line.id,
                actor_id=actor,
                metadata={
                    "allocations": [a.id for a in entry.pinned_allocations],
                    "from_location_id": entry.reverse_source_location_id,
                    "to_location_id": entry.reverse_target_location_id,
                    "reason": "compensation",
                },
            )
        if entry.hu_id is not None:
            hu = session.get(HandlingUnit, entry.hu_id)
            if hu is not None and _hu_empty_at(session, hu.id, entry.reverse_source_location_id):
                hu.location_id = entry.reverse_target_location_id
        session.add(
            TaskExecution(
                task_line_id=line.id,
                kind="retry",
                actor=actor,
                qty=entry.qty,
                from_location_id=entry.reverse_source_location_id,
                to_location_id=entry.reverse_target_location_id,
                note=f"compensate: {reason}",
            )
        )
        compensated.append(
            {
                "line_no": line.line_no,
                "qty": str(entry.qty),
                "from_location_id": entry.reverse_source_location_id,
                "to_location_id": entry.reverse_target_location_id,
            }
        )

    # The rest of the work never landed: release its protection on purpose, so
    # the quantity is traceable rather than silently dropped (F02).
    released: list[dict[str, Any]] = []
    release_lines: list[TaskLine] = []
    for line, transit in releases:
        transit.state = "CANCELLED"
        transit.close_reason = f"compensated: {reason}"
        released.append(
            {
                "line_no": line.line_no,
                "qty": str(transit.qty),
                "quantity_source": transit.quantity_source,
                "from_location_id": transit.from_location_id,
            }
        )
        if line not in release_lines:
            release_lines.append(line)
    # Every unposted line of the task is cancelled by this compensation, including
    # those that never got a PENDING transit: the plan's `cancelled_lines` already
    # bound them in the approval subject, so execution must match it (§1).
    extra_cancelled: list[TaskLine] = []
    for line in sorted(task.lines, key=lambda ln: ln.line_no):
        if line.state in ("posted", "cancelled") or line in release_lines:
            continue
        release_lines.append(line)
        extra_cancelled.append(line)
    for line in release_lines:
        if line.state not in ("posted", "cancelled"):
            line.state = "cancelled"
        # Exactly one cancel execution row per cancelled line, whether it had a
        # protection to release or not (W4-5 batch 2 §6).
        note = (
            f"cancelled without a transit by compensation: {reason}"
            if line in extra_cancelled
            else f"protection released by compensation: {reason}"
        )
        session.add(
            TaskExecution(task_line_id=line.id, kind="cancel", actor=actor, note=note)
        )
        if line.transfer_line_id is not None:
            transfer_line = session.get(TransferLine, line.transfer_line_id)
            if transfer_line is not None:
                transfer_line.state = "cancelled"

    task.state = "abandoned"
    task.cancel_reason = reason
    task.cancelled_from_state = "posted" if task.posted_at else "partially_posted"
    session.flush()
    record_audit(
        session,
        action="move.compensate",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        reason_code="compensated",
        metadata={
            "task_no": task.task_no,
            "lines": compensated,
            "released_protections": released,
            "reason": reason,
        },
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "compensated_lines": compensated,
        "released_protections": released,
    }


def mark_lost(
    session: Session,
    task_id: int,
    *,
    grant,
    reason: str,
    actor: str = "system",
) -> dict[str, Any]:
    """Declare the goods lost — the only path that may do so.

    A loss is never inferred: it needs a verified approval grant and it produces
    an actual difference (a stock hold on the source balance), because the units
    are still on the books until someone decides otherwise.
    """
    from factoryflow.capabilities.approval import ApprovalGrant
    from factoryflow.services import reservation_service

    task = _task(session, task_id)
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    task = _task(session, task_id)
    if task.state not in ("exception", "paused", "in_progress", "partially_posted"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot mark loss")
    if not isinstance(grant, ApprovalGrant):
        raise TransitError("declaring a loss needs a verified approval grant")
    scope = {"task_id": task.id, "task_no": task.task_no, "action": "mark_lost",
             "loss_digest": loss_scope(session, task, include_pending=True)["loss_digest"]}
    if not grant.covers("CAP-TASK-005", scope):
        raise TransitError(
            f"approval grant {grant.grant_id} does not cover declaring this loss"
        )

    held: list[dict[str, Any]] = []
    for line in task.lines:
        # Units suspected lost are whatever has not arrived yet: still-protected quantity
        # or a remainder somebody already declared short.
        lost_rows = session.scalars(
            select(TaskTransit).where(
                TaskTransit.task_line_id == line.id,
                TaskTransit.state.in_(("PENDING", "SHORT", "LOST")),
            )
        ).all()
        if not lost_rows:
            continue
        transit = lost_rows[0]
        qty_total = sum((_dec(t.qty) for t in lost_rows), Decimal(0))
        # Where the units actually are: for a cross-warehouse movement they already sit
        # in the in-transit bucket, so protecting the empty source would protect nothing.
        hold = reservation_service.create_hold(
            session,
            scope="location",
            qty=qty_total,
            uom=line.uom,
            reason_code=f"in_transit_lost:{task.task_no}:{line.line_no}",
            responsible=grant.approver,
            location_id=_posting_source(session, task, transit),
            identity_id=transit.identity_id,
        )
        for row in lost_rows:
            row.state = "LOST"
            row.close_reason = reason
        if line.state != "posted":
            line.state = "cancelled"
        held.append({"line_no": line.line_no, "hold_id": getattr(hold, "id", None),
                     "qty": str(qty_total), "identity_id": transit.identity_id})

    task.state = "abandoned"
    task.cancel_reason = reason
    session.flush()
    record_audit(
        session,
        action="transit.loss_confirmed",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        outcome="failure",
        reason_code="in_transit_lost",
        metadata={"task_no": task.task_no, "holds": held, "grant": grant.grant_id},
    )
    return {"task_id": task.id, "task_state": task.state, "holds": held}


def write_off_loss(
    session: Session, task_id: int, *, grant, reason: str, actor: str = "system"
) -> dict[str, Any]:
    """Turn a *verified* loss into a stock fact, with approval and a real posting.

    Declaring a loss only protects the units; this is the step that removes them from
    stock. It is high risk on purpose: it posts `-q` out of wherever the goods actually
    were, references the approval on the command, releases the protective hold (the stock
    is gone, so the hold would otherwise protect a balance that no longer exists) and
    leaves the ledger as the record - nothing is deleted or reverted.
    """
    from factoryflow.capabilities.approval import ApprovalGrant
    from factoryflow.services import reservation_service

    task = _task(session, task_id)
    if not isinstance(grant, ApprovalGrant):
        raise TransitError("writing off a loss needs a verified approval grant")

    # The decision is taken *inside* the warehouse lock: the task, its loss records and the
    # facts the approval binds are all re-read here, so a loss that changed while the
    # approval was pending cannot be written off under the old grant.
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    task = _task(session, task_id)
    expected = loss_scope(session, task)
    if not grant.covers("CAP-TASK-005", {
            "task_id": task.id, "task_no": task.task_no,
            "action": "write_off_loss", "loss_digest": expected["loss_digest"]}):
        raise TransitError(
            f"approval grant {grant.grant_id} does not cover these loss facts "
            "(task, action or the loss record set changed since approval)")
    written: list[dict[str, Any]] = []
    for line in task.lines:
        lost_rows = session.scalars(select(TaskTransit).where(
            TaskTransit.task_line_id == line.id,
            TaskTransit.state.in_(("LOST", "SHORT")))).all()
        if not lost_rows:
            continue
        transit = lost_rows[0]
        qty = sum((_dec(row.qty) for row in lost_rows), Decimal(0))
        location_id = _posting_source(session, task, transit)
        identity = session.get(InventoryIdentity, line.identity_id)
        if transit.quantity_source == "IN_TRANSIT":
            balance = session.scalar(select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity.id).with_for_update())
            if (line.confirmed_qty != line.posted_qty or not balance
                    or balance.on_hand - qty < balance.reserved or balance.reserved != _reserved_at(
                        session, location_id=location_id, identity_id=identity.id)):
                raise ConflictError("先核清已确认未过账到货及原始订单占用，再按实物差异核销。")
        posting = [PostingLine(
            location_id=location_id, product_id=identity.product_id, qty_change=-qty,
            uom=line.uom, movement_type="loss_write_off", actor=actor,
            identity_id=identity.id, hu_id=line.hu_id,
            note=f"approved loss write-off for {task.task_no}: {reason}")]
        post(session, command_ref=f"loss:{task.task_no}:{line.line_no}",
             payload_hash=compute_payload_hash(posting), lines=posting,
             approval_ref=grant.grant_id)
        for row in lost_rows:
            row.state = "LOST_WRITTEN_OFF"
            row.close_reason = reason[:200]
            # The protective hold belonged to the loss decision; the stock is gone, so it
            # must not keep protecting a balance that no longer exists.
            # Only the protection this task's loss created; another task may hold the same
            # identity for its own loss, and that one is not ours to release.
            holds = session.scalars(select(StockHold).where(
                StockHold.reason_code == f"in_transit_lost:{task.task_no}:"
                                         f"{line.line_no}",
                StockHold.state != "released")).all()
            for hold_row in holds:
                reservation_service.release_hold(session, hold_id=hold_row.id)
        line.state = "cancelled"
        written.append({"line_no": line.line_no, "qty": str(qty),
                        "location_id": location_id})
    if not written:
        raise TransitError(f"task {task.task_no} has no confirmed loss to write off")
    task.state = "abandoned"
    task.cancel_reason = reason
    session.flush()
    record_audit(
        session,
        action="transit.loss_written_off",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        outcome="failure",
        reason_code="in_transit_lost",
        metadata={"task_no": task.task_no, "lines": written,
                  "grant": grant.grant_id, "reason": reason},
    )
    return {"task_id": task.id, "task_state": task.state, "written_off": written}


def _written_off_facts(session: Session, task) -> list[dict[str, Any]]:
    """What was really written off for this task, per line, and how much came back.

    The loss command is resolved from the *task line* and its written-off transit records -
    never "the most recent loss of this identity", which could belong to another task.
    """
    from factoryflow.domain.models import PostingCommand as _Command

    out: list[dict[str, Any]] = []
    for line in sorted(task.lines, key=lambda ln: ln.line_no):
        rows = session.scalars(select(TaskTransit).where(
            TaskTransit.task_line_id == line.id,
            TaskTransit.state == "LOST_WRITTEN_OFF").order_by(TaskTransit.id)).all()
        if not rows:
            continue
        written = sum((_dec(r.qty) for r in rows), Decimal(0))
        loss_ref = f"loss:{task.task_no}:{line.line_no}"
        loss_command = session.scalar(select(_Command).where(
            _Command.command_ref == loss_ref))
        # How much came back is read from the *real* recovery postings that reference this
        # loss command, not from a command-name prefix (which could match another line).
        restored = _dec(session.scalar(
            select(func.coalesce(func.sum(StockLedger.qty_change), 0))
            .join(_Command, _Command.id == StockLedger.command_id)
            .where(_Command.compensates_command_id.is_not(None),
                   StockLedger.qty_change > 0,
                   StockLedger.identity_id == line.identity_id,
                   StockLedger.movement_type == "loss_recovery",
                   _Command.compensates_command_id == (
                       None if loss_command is None else loss_command.id))) or 0)
        out.append({
            "line_no": line.line_no,
            "task_line_id": line.id,
            "identity_id": line.identity_id,
            "uom": line.uom,
            "written_qty": str(written),
            "restored_qty": str(restored),
            "open_qty": str(written - restored),
            "loss_command_ref": None if loss_command is None else loss_command.command_ref,
            "transit_ids": [r.id for r in rows],
        })
    return out


def restore_scope(session: Session, task, *, location_id: int, qty=None) -> dict[str, Any]:
    """The subject an approval must bind for recovering written-off stock."""
    import hashlib
    import json

    facts = _written_off_facts(session, task)
    open_total = sum((_dec(f["open_qty"]) for f in facts), Decimal(0))
    amount = open_total if qty is None else _dec(qty)
    digest = hashlib.sha256(json.dumps({
        "locs": location_id,
        "facts": facts,
        "qty": str(amount),
    }, sort_keys=True).encode()).hexdigest()
    return {
        "task_id": task.id,
        "task_no": task.task_no,
        "action": "restore_loss",
        "restore_digest": digest,
        "restore_qty": str(amount),
        "location_id": location_id,
        "facts": facts,
    }


def restore_written_off_loss(
    session: Session, task_id: int, *, grant, location_id: int, qty=None,
    reason: str, actor: str = "system",
) -> dict[str, Any]:
    """A written-off loss is found: put the units back through a real posting.

    The recovery answers *actual written-off facts*: the approval binds the loss commands,
    identities, written quantity, already-restored quantity, this restoration's quantity and
    location. The cumulative restoration can never exceed what was written off, repeated
    commands do not add stock twice, and the original loss ledger rows stay untouched -
    the recovery is a new command that references the loss command it answers.
    """
    from factoryflow.capabilities.approval import ApprovalGrant

    if not isinstance(grant, ApprovalGrant):
        raise TransitError("restoring written-off stock needs a verified approval grant")
    task = _task(session, task_id)
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    task = _task(session, task_id)

    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != task.warehouse_id:
        raise TransitError("the recovery location is not in this task's warehouse")

    facts = _written_off_facts(session, task)
    if not facts:
        raise TransitError(f"task {task.task_no} has no written-off loss to restore")
    unproven = [f["line_no"] for f in facts if f["loss_command_ref"] is None]
    if unproven:
        # Without the original loss command there is nothing to answer: refuse instead of
        # posting an unrelated recovery.
        raise TransitError(
            f"task {task.task_no} lines {unproven} have no provable original loss command; "
            "refusing to restore")
    open_facts = [f for f in facts if _dec(f["open_qty"]) > 0]
    if not open_facts:
        raise TransitError(f"task {task.task_no} has nothing left to restore")
    uoms = {f["uom"] for f in open_facts}
    if len(uoms) > 1:
        # Units are never added together: a restoration that spans kilograms and pieces has
        # no single quantity to approve.
        raise ValidationError(
            "the written-off quantity spans several units of measure; restore per line",
            details={"uoms": sorted(uoms)})
    open_total = sum((_dec(f["open_qty"]) for f in open_facts), Decimal(0))
    if qty is not None:
        amount = _dec(qty)
        if amount <= 0:
            raise ValidationError("a restoration needs a positive quantity")
        if amount > open_total:
            raise TransitError(
                f"task {task.task_no} has {open_total} left to restore; "
                f"{amount} cannot be restored")
    subject = restore_scope(session, task, location_id=location_id, qty=qty)
    if not grant.covers("CAP-TASK-005", {
            "task_id": task.id, "task_no": task.task_no, "action": "restore_loss",
            "loss_digest": loss_scope(session, task)["loss_digest"],
            "restore_digest": subject["restore_digest"],
            "restore_qty": subject["restore_qty"],
            "location_id": location_id}):
        raise TransitError(
            f"approval grant {grant.grant_id} does not cover this restoration "
            "(quantity, location or the written-off facts changed since approval)")

    remaining = _dec(subject["restore_qty"])
    restored: list[dict[str, Any]] = []
    allocated = Decimal(0)
    for fact in facts:
        if remaining <= 0:
            break
        open_qty = _dec(fact["open_qty"])
        if open_qty <= 0:
            continue
        amount = min(open_qty, remaining)
        line = session.get(TaskLine, fact["task_line_id"])
        identity = session.get(InventoryIdentity, fact["identity_id"])
        # One command per restoration segment: the cumulative restored quantity is part of
        # the reference, so a second partial recovery is a new movement while a retry of the
        # same one replays instead of adding stock twice.
        command_ref = (f"loss-recovery:{task.task_no}:{line.line_no}:"
                       f"{_dec(fact['restored_qty']).normalize()}")
        from factoryflow.domain.models import PostingCommand as _CommandModel

        already = session.scalar(select(func.count()).select_from(_CommandModel).where(
            _CommandModel.command_ref == command_ref))
        if already:
            # The command exists: the units were already put back. Replaying must not add
            # stock a second time.
            restored.append({"line_no": line.line_no, "qty": "0", "replayed": True,
                             "command_ref": command_ref})
            taken = min(open_qty, remaining)
            remaining -= taken
            allocated += taken
            continue
        posting = [PostingLine(
            location_id=location.id, product_id=identity.product_id,
            qty_change=amount, uom=line.uom, movement_type="loss_recovery",
            actor=actor, identity_id=identity.id, hu_id=line.hu_id,
            note=f"recovered after written-off loss on {task.task_no}: {reason}")]
        post(session, command_ref=command_ref,
             payload_hash=compute_payload_hash(posting), lines=posting,
             compensates_ref=fact["loss_command_ref"], approval_ref=grant.grant_id)
        restored.append({"line_no": line.line_no, "qty": str(amount),
                         "location_id": location.id,
                         "compensates": fact["loss_command_ref"],
                         "identity_id": fact["identity_id"]})
        remaining -= amount
        allocated += amount

    if not restored:
        raise TransitError(f"task {task.task_no} has nothing left to restore")
    if allocated != _dec(subject["restore_qty"]):
        # Saying "restore 4" and silently posting 3 would be a lie: the whole request is
        # refused instead (raised inside the transaction, so nothing is posted).
        raise TransitError(
            f"restoration asked for {subject['restore_qty']} but only {allocated} could be "
            "matched to written-off facts")
    session.flush()
    record_audit(
        session, action="transit.loss_restored", entity_type="warehouse_task",
        entity_id=task.id, actor_id=actor,
        metadata={"task_no": task.task_no, "lines": restored,
                  "grant": grant.grant_id, "reason": reason,
                  "location_id": location_id})
    return {"task_id": task.id, "restored": restored, "requested_qty": str(subject["restore_qty"])}


def recover_lost(
    session: Session, task_id: int, *, reason: str, actor: str = "system"
) -> dict[str, Any]:
    """The units were found: release the protection and let the movement continue.

    Recovery changes no stock - the units never left the books - so this is deliberately
    not the mirror image of a write-off.
    """
    from factoryflow.services import reservation_service

    task = _task(session, task_id)
    acquire_scope_lock(session, task.warehouse_id)
    session.expire_all()
    task = _task(session, task_id)
    recovered: list[dict[str, Any]] = []
    for line in task.lines:
        lost_rows = session.scalars(select(TaskTransit).where(
            TaskTransit.task_line_id == line.id,
            TaskTransit.state == "LOST")).all()
        if not lost_rows:
            continue
        for row in lost_rows:
            row.state = "PENDING"
            row.close_reason = f"recovered: {reason}"[:200]
        holds = session.scalars(select(StockHold).where(
            StockHold.reason_code == f"in_transit_lost:{task.task_no}:{line.line_no}",
            StockHold.state != "released")).all()
        for hold_row in holds:
            reservation_service.release_hold(session, hold_id=hold_row.id)
        if line.state == "cancelled":
            line.state = "in_progress"
        recovered.append({"line_no": line.line_no,
                          "qty": str(sum((_dec(r.qty) for r in lost_rows), Decimal(0)))})
    if not recovered:
        raise TransitError(f"task {task.task_no} has no loss record to recover")
    task.state = "in_progress"
    task.cancel_reason = None
    session.flush()
    record_audit(
        session,
        action="transit.loss_recovered",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "lines": recovered, "reason": reason},
    )
    return {"task_id": task.id, "task_state": task.state, "recovered": recovered}


# ---------------------------------------------------------------------------
# diagnostics: a timeout proves nothing
# ---------------------------------------------------------------------------


def diagnose_stalled(
    session: Session, task_id: int, *, now: datetime | None = None
) -> dict[str, Any]:
    """Report what is unknown about a movement. **Never concludes an outcome.**

    CAP-TASK-007: a lost message, a timeout or a silent device is evidence of a
    communication problem, not of arrival, loss or completion. The only actions
    this produces are "pause" and "reconcile".
    """
    task = _task(session, task_id)
    moment = now or _now()
    transits = session.scalars(
        select(TaskTransit)
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .where(TaskLine.task_id == task.id, TaskTransit.state == "PENDING")
    ).all()
    stalled = [
        {
            "task_line_id": t.task_line_id,
            "qty": str(t.qty),
            "quantity_source": t.quantity_source,
            "from_location_id": t.from_location_id,
            "to_location_id": t.to_location_id,
            "pending_since": str(t.started_at),
            "age_minutes": int((moment - t.started_at).total_seconds() // 60)
            if t.started_at
            else None,
        }
        for t in transits
        if t.started_at and (moment - t.started_at) > STALL_THRESHOLD
    ]
    # Book position vs confirmed position: still the only two facts we have.
    book_positions = {}
    for line in task.lines:
        transit = session.scalar(
            select(TaskTransit).where(TaskTransit.task_line_id == line.id)
        )
        if transit is None:
            continue
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == transit.from_location_id,
                StockBalance.identity_id == transit.identity_id,
            )
        )
        book_positions[line.line_no] = {
            "book_location_id": transit.from_location_id,
            "book_on_hand": str(_dec(balance.on_hand) if balance else 0),
            "confirmed_position": None,
        }
    return {
        "task_id": task.id,
        "task_no": task.task_no,
        "task_state": task.state,
        "stalled_transits": stalled,
        "book_positions": book_positions,
        "diagnosis": (
            "awaiting_verification" if stalled else "no_stall_detected"
        ),
        # Hard rule, spelled out in the payload so no caller can misread it.
        "concludes_arrival": False,
        "concludes_loss": False,
        "recommended_actions": ["pause", "reconcile", "verify_on_site"],
    }


def persist_position_mismatches(session: Session, *, warehouse_id: int,
                                actor: str = "system") -> list[dict[str, Any]]:
    """Store the discrepancies `report_position_mismatch` finds, once each.

    A mismatch is a business fact that someone must verify; recomputing it on every read
    would lose the "we looked and it disagreed" evidence.
    """
    from factoryflow.domain.masterdata import PositionMismatch
    from factoryflow.domain.models import InventoryIdentity

    findings = report_position_mismatch(session, warehouse_id=warehouse_id)
    stored = []
    for finding in findings:
        key = (finding.get("hu_id"), finding.get("identity_id"),
               finding.get("kind"))
        existing = session.scalars(select(PositionMismatch).where(
            PositionMismatch.warehouse_id == warehouse_id,
            PositionMismatch.state.in_(("open", "verified")))).all()
        if any((row.hu_id, row.identity_id, row.kind) == key for row in existing):
            continue
        identity = (session.get(InventoryIdentity, finding["identity_id"])
                    if finding.get("identity_id") else None)
        owner_id = None if identity is None else identity.owner_id
        if owner_id is None and finding.get("hu_id") is not None:
            # A container-level discrepancy knows its owner through the container; without
            # this the record could not be authorised at all.
            hu = session.get(HandlingUnit, finding["hu_id"])
            owner_id = None if hu is None else hu.owner_id
        row = PositionMismatch(
            warehouse_id=warehouse_id,
            owner_id=owner_id,
            hu_id=finding.get("hu_id"), identity_id=finding.get("identity_id"),
            task_id=finding.get("task_id"),
            expected_location_id=finding.get("expected_location_id"),
            observed_location_id=finding.get("observed_location_id"),
            kind=finding.get("kind", "unknown"), state="open",
            diagnosis=finding,
        )
        session.add(row)
        session.flush()
        stored.append({"id": row.id, "kind": row.kind, "hu_id": row.hu_id,
                       "identity_id": row.identity_id})
    return stored


def mismatch_protection_hold(session: Session, *, row) -> int | None:
    """The hold this discrepancy created, identified by its own scope reference."""
    from factoryflow.domain.reservation import StockHold

    hit = session.scalar(select(StockHold).where(
        StockHold.reason_code == f"position_mismatch:{row.id}",
        StockHold.state != "released"))
    return None if hit is None else hit.id


def protect_position_mismatch(session: Session, *, mismatch_id: int,
                              responsible: str, scope=None) -> dict[str, Any]:
    """Freeze **everything** one discrepancy puts in doubt, as its own protection.

    A container can carry several products, owners and units. Protecting only the first
    balance would leave the rest allocatable, so the range of the discrepancy is resolved
    to every affected (identity, location, uom) row, authorised row by row, and frozen
    exactly like a HU/library range freeze. Each hold carries
    `position_mismatch:<id>`, so releasing it cannot touch another discrepancy's freeze.
    """
    from factoryflow.domain.masterdata import PositionMismatch
    from factoryflow.domain.reservation import StockHold
    from factoryflow.services import reservation_service

    row = session.get(PositionMismatch, mismatch_id)
    if row is None:
        raise ValidationError(f"unknown position mismatch {mismatch_id}")
    if row.state not in ("open", "verified"):
        raise ConflictError(f"mismatch {mismatch_id} is {row.state}")
    if mismatch_protection_hold(session, row=row) is not None:
        raise ConflictError(f"mismatch {mismatch_id} is already protected")
    if scope is not None:
        scope.assert_warehouse(row.warehouse_id)

    stmt = (select(StockBalance, Location)
            .join(Location, Location.id == StockBalance.location_id)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(StockBalance.on_hand > StockBalance.reserved + StockBalance.held))
    if row.hu_id is not None and row.identity_id is None:
        stmt = stmt.where(InventoryIdentity.hu_id == row.hu_id)
    elif row.identity_id is not None:
        stmt = stmt.where(StockBalance.identity_id == row.identity_id)
    else:
        raise TransitError(
            f"mismatch {mismatch_id} names no stock, so there is nothing to protect")

    rows = session.execute(stmt.order_by(StockBalance.id)).all()
    if not rows:
        raise TransitError(f"mismatch {mismatch_id} has no stock left to protect")

    frozen: list[dict[str, Any]] = []
    for balance, location in rows:
        identity = session.get(InventoryIdentity, balance.identity_id)
        if identity is None:
            continue
        if scope is not None:
            from factoryflow.security.authorization import authorize_object

            # Each row is authorised: a partially visible range is refused as a whole.
            authorize_object(session, scope, identity)
            authorize_object(session, scope, location)
        free = _dec(balance.on_hand) - _dec(balance.reserved) - _dec(balance.held)
        if free <= 0:
            continue
        hold = reservation_service.create_hold(
            session,
            scope="location",
            qty=free,
            uom=balance.uom,
            reason_code=f"position_mismatch:{row.id}",
            responsible=responsible,
            location_id=balance.location_id,
            identity_id=balance.identity_id,
        )
        frozen.append({"hold_id": hold.id, "identity_id": balance.identity_id,
                       "location_id": balance.location_id, "qty": str(free),
                       "uom": balance.uom,
                       "owner_id": identity.owner_id})
    if not frozen:
        raise TransitError(f"mismatch {mismatch_id} has nothing free to protect")
    if row.hu_id is None:
        # Only an identity-level discrepancy remembers the concrete identity/location. A
        # container-level record keeps its HU scope, so protecting it again after an
        # unprotect still covers *everything* the container carries.
        row.identity_id = row.identity_id or frozen[0]["identity_id"]
        row.expected_location_id = row.expected_location_id or frozen[0]["location_id"]
    record_audit(
        session, action="mismatch.protected", entity_type="position_mismatch",
        entity_id=row.id, actor_id=responsible,
        metadata={"holds": frozen})
    return {"id": row.id, "hold_id": frozen[0]["hold_id"], "holds": frozen}


def release_mismatch_protection(session: Session, *, row, actor: str) -> list[int]:
    """Release every hold belonging to *this* discrepancy, and no other."""
    from factoryflow.domain.reservation import StockHold
    from factoryflow.services import reservation_service

    holds = session.scalars(select(StockHold).where(
        StockHold.reason_code == f"position_mismatch:{row.id}",
        StockHold.state != "released")).all()
    released = []
    for hold in holds:
        reservation_service.release_hold(session, hold_id=hold.id)
        released.append(hold.id)
    if released:
        record_audit(session, action="mismatch.unprotected",
                     entity_type="position_mismatch", entity_id=row.id,
                     actor_id=actor, metadata={"hold_ids": released})
    return released


def _recheck_mismatch(session: Session, *, row) -> list[dict[str, Any]]:
    """Run the detection again and return the findings that still involve this record."""
    findings = report_position_mismatch(session, warehouse_id=row.warehouse_id)
    still: list[dict[str, Any]] = []
    for finding in findings:
        if row.hu_id is not None and finding.get("hu_id") == row.hu_id:
            still.append(finding)
        elif row.task_id is not None and finding.get("task_transit_id") is not None:
            transit = session.get(TaskTransit, finding["task_transit_id"])
            if transit is not None and transit.task_line_id in {
                    line.id for line in session.scalars(select(TaskLine).where(
                        TaskLine.task_id == row.task_id)).all()}:
                still.append(finding)
    return still


def resolve_position_mismatch(session: Session, *, mismatch_id: int,
                             action: str, note: str, actor: str = "system",
                             scope=None) -> dict[str, Any]:
    """Verify, resolve or reject one discrepancy - on its real facts.

    Resolution is a *decision*, not a data edit: it never writes `hu.location_id`, a
    balance or the state of somebody else's record. Before a mismatch may be called
    resolved the detection runs again, and if the discrepancy is still there the call is
    refused: the correction has to be a real business movement.
    """
    from factoryflow.domain.masterdata import PositionMismatch
    from factoryflow.services import reservation_service

    row = session.get(PositionMismatch, mismatch_id)
    if row is None:
        raise ValidationError(f"unknown position mismatch {mismatch_id}")
    if row.state in ("resolved", "rejected"):
        raise ConflictError(f"mismatch {mismatch_id} is already {row.state}")
    if action not in ("verify", "resolve", "reject", "protect", "unprotect"):
        raise ValidationError(f"unknown action {action!r}")
    if scope is not None:
        scope.assert_warehouse(row.warehouse_id)
        if row.owner_id is None:
            raise ValidationError(
                f"mismatch {mismatch_id} has no resolvable owner; refusing to expose or "
                "change it")
        scope.assert_owner(row.owner_id)

    if action == "protect":
        return protect_position_mismatch(session, mismatch_id=row.id,
                                         responsible=actor, scope=scope)
    if action == "unprotect":
        # Releasing is explicit and limited to *this* discrepancy's protections.
        released = release_mismatch_protection(session, row=row, actor=actor)
        if not released:
            raise ConflictError(f"mismatch {row.id} has no protection to release")
        return {"id": row.id, "hold_ids": released, "state": row.state}

    if action == "resolve":
        still = _recheck_mismatch(session, row=row)
        if still:
            raise ConflictError(
                f"mismatch {row.id} is still present ({still[0].get('verdict')}); correct "
                "it with a real movement before resolving")

    previous = row.state
    row.resolution = {"action": action, "note": note, "from_state": previous}
    row.resolved_by = actor
    row.state = {"verify": "verified", "resolve": "resolved",
                 "reject": "rejected"}[action]
    from datetime import datetime, timezone

    row.resolved_at = datetime.now(timezone.utc)

    if action in ("resolve", "reject"):
        # Only the protection this discrepancy created may be released.
        release_mismatch_protection(session, row=row, actor=actor)
    session.flush()
    record_audit(
        session, action=f"mismatch.{action}", entity_type="position_mismatch",
        entity_id=row.id, actor_id=actor,
        metadata={"kind": row.kind, "note": note, "from_state": previous})
    return {"id": row.id, "state": row.state, "kind": row.kind}


def shortages(session: Session, order_id: int):
    """Accepted shortage rows for an order (read-only helper for lifecycle views)."""
    from factoryflow.domain.transfer import TransferVariance

    return session.scalars(select(TransferVariance).where(
        TransferVariance.order_id == order_id,
        TransferVariance.state == "accepted").order_by(TransferVariance.id)).all()


def list_transits(
    session: Session, *, warehouse_id: int, owner_id: int | None = None,
    order_id: int | None = None, task_id: int | None = None, hu_id: int | None = None,
    identity_id: int | None = None, state: str | None = None,
    include_closed: bool = False, now: datetime | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """What is on the road, where from, where to, and for how long.

    The duration is informational: a long transit is a question, never a conclusion.
    """
    stmt = (select(TaskTransit, TaskLine, WarehouseTask, Location)
            .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
            .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
            .join(Location, Location.id == TaskTransit.to_location_id))
    if order_id is not None:
        stmt = stmt.where(WarehouseTask.source_type == "transfer_order",
                          WarehouseTask.source_id == str(order_id))
    if task_id is not None:
        stmt = stmt.where(WarehouseTask.id == task_id)
    if owner_id is not None:
        stmt = stmt.where(TaskLine.identity_id.in_(
            select(InventoryIdentity.id).where(
                InventoryIdentity.owner_id == owner_id)))
    if hu_id is not None:
        stmt = stmt.where(TaskTransit.from_hu_id == hu_id)
    if identity_id is not None:
        stmt = stmt.where(TaskTransit.identity_id == identity_id)
    if state is not None:
        stmt = stmt.where(TaskTransit.state == state)
    elif not include_closed:
        stmt = stmt.where(TaskTransit.state.in_(("PENDING", "LOST")))

    moment = now or _now()
    out: list[dict[str, Any]] = []
    for transit, line, task, destination in session.execute(
            stmt.order_by(TaskTransit.id.desc()).limit(limit)).all():
        source = session.get(Location, transit.from_location_id)
        if source is not None and source.warehouse_id != warehouse_id:
            # The goods may be on the road *to* this warehouse: show them there too.
            if destination.warehouse_id != warehouse_id:
                continue
        identity = session.get(InventoryIdentity, transit.identity_id)
        if identity is not None and owner_id is not None and identity.owner_id != owner_id:
            continue
        started = transit.started_at
        age_hours = None
        if started is not None:
            age_hours = round((moment - started).total_seconds() / 3600.0, 2)
        out.append({
            "transit_id": transit.id,
            "task_id": task.id, "task_no": task.task_no, "task_state": task.state,
            "line_no": line.line_no, "identity_id": transit.identity_id,
            "owner_id": None if identity is None else identity.owner_id,
            "product_id": None if identity is None else identity.product_id,
            "serial_id": None if identity is None else identity.serial_id,
            "qty": str(transit.qty), "quantity_source": transit.quantity_source,
            "state": transit.state,
            "from_location_id": transit.from_location_id,
            "from_location_code": None if source is None else source.code,
            "from_warehouse_id": None if source is None else source.warehouse_id,
            "to_location_id": transit.to_location_id,
            "to_location_code": destination.code,
            "to_warehouse_id": destination.warehouse_id,
            "started_at": None if started is None else started.isoformat(),
            "age_hours": age_hours,
            "confirmed_at": (transit.confirmed_at.isoformat()
                             if transit.confirmed_at else None),
            "close_reason": transit.close_reason,
        })
    return out


def transit_detail(session: Session, *, warehouse_id: int, transit_id: int) -> dict[str, Any]:
    """One protection record with the facts needed to diagnose it."""
    row = session.get(TaskTransit, transit_id)
    if row is None:
        raise ValidationError(f"unknown in-transit record {transit_id}")
    line = session.get(TaskLine, row.task_line_id)
    task = session.get(WarehouseTask, line.task_id) if line is not None else None
    source = session.get(Location, row.from_location_id)
    destination = session.get(Location, row.to_location_id)
    if task is None or task.warehouse_id != warehouse_id:
        if (destination is None or destination.warehouse_id != warehouse_id):
            raise ValidationError(f"in-transit record {transit_id} is outside this warehouse")
    identity = session.get(InventoryIdentity, row.identity_id)
    balances = session.execute(select(StockBalance.location_id, StockBalance.on_hand,
                                      StockBalance.reserved, StockBalance.held).where(
        StockBalance.identity_id == row.identity_id)).all()
    return {
        "transit_id": row.id,
        "state": row.state,
        "qty": str(row.qty),
        "quantity_source": row.quantity_source,
        "identity_id": row.identity_id,
        "owner_id": None if identity is None else identity.owner_id,
        "product_id": None if identity is None else identity.product_id,
        "serial_id": None if identity is None else identity.serial_id,
        "task": None if task is None else {
            "task_id": task.id, "task_no": task.task_no, "kind": task.kind,
            "state": task.state},
        "line_no": None if line is None else line.line_no,
        "from_location": None if source is None else {
            "id": source.id, "code": source.code, "warehouse_id": source.warehouse_id},
        "to_location": None if destination is None else {
            "id": destination.id, "code": destination.code,
            "warehouse_id": destination.warehouse_id},
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "evidence_ref": row.evidence_ref,
        "close_reason": row.close_reason,
        "balances": [{"location_id": location_id, "on_hand": str(on_hand),
                      "reserved": str(reserved), "held": str(held)}
                     for location_id, on_hand, reserved, held in balances],
    }


def list_position_mismatches(session: Session, *, warehouse_id: int,
                             include_closed: bool = False,
                             limit: int = 200) -> list[dict[str, Any]]:
    from factoryflow.domain.masterdata import PositionMismatch

    stmt = select(PositionMismatch).where(PositionMismatch.warehouse_id == warehouse_id)
    if not include_closed:
        stmt = stmt.where(PositionMismatch.state.in_(("open", "verified")))
    rows = session.scalars(stmt.order_by(PositionMismatch.id.desc()).limit(limit)).all()
    return [{"id": row.id, "kind": row.kind, "state": row.state,
             "owner_id": row.owner_id,
             "hu_id": row.hu_id, "identity_id": row.identity_id,
             "task_id": row.task_id,
             "expected_location_id": row.expected_location_id,
             "observed_location_id": row.observed_location_id,
             "diagnosis": row.diagnosis, "resolution": row.resolution,
             "detected_at": row.detected_at.isoformat() if row.detected_at else None}
            for row in rows]


def report_position_mismatch(
    session: Session, *, warehouse_id: int
) -> list[dict[str, Any]]:
    """Compare booked locations with the last confirmed position (S-16).

    A mismatch is a *question*, not an answer: it produces a discrepancy to
    verify, and never a silent relocation of the stock.
    """
    rows: list[dict[str, Any]] = []

    # 1. A container has one position; its content can only be in one place too.
    from factoryflow.domain.hu import HandlingUnit

    for hu in session.scalars(select(HandlingUnit).where(
            HandlingUnit.warehouse_id == warehouse_id)).all():
        placements = session.execute(
            select(StockBalance.location_id, func.coalesce(func.sum(StockBalance.on_hand), 0))
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(InventoryIdentity.hu_id == hu.id, StockBalance.on_hand > 0)
            .group_by(StockBalance.location_id)).all()
        places = [location_id for location_id, qty in placements if _dec(qty) > 0]
        if not places:
            continue
        if hu.location_id is None or (len(places) == 1 and places[0] != hu.location_id):
            rows.append({
                "kind": "hu_position",
                "hu_id": hu.id,
                "identity_id": None,
                "expected_location_id": places[0],
                "observed_location_id": hu.location_id,
                "diagnosis": {"content_locations": places,
                              "hu_location_id": hu.location_id},
                "verdict": "container_position_disagrees_with_its_content",
            })
        elif len(places) > 1:
            rows.append({
                "kind": "hu_split_content",
                "hu_id": hu.id,
                "identity_id": None,
                "expected_location_id": None,
                "observed_location_id": hu.location_id,
                "diagnosis": {"content_locations": sorted(places)},
                "verdict": "one_container_reports_content_in_several_locations",
            })

    # 2. A protection that no longer has stock behind it.
    transits = session.scalars(
        select(TaskTransit)
        .join(TaskLine, TaskLine.id == TaskTransit.task_line_id)
        .join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(
            WarehouseTask.warehouse_id == warehouse_id,
            TaskTransit.state == "PENDING",
        )
    ).all()
    for transit in transits:
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == transit.from_location_id,
                StockBalance.identity_id == transit.identity_id,
            )
        )
        if transit.quantity_source == "IN_TRANSIT":
            # The stock is in the bucket by design; the source being empty is
            # the expected state, not a mismatch.
            continue
        on_hand = _dec(balance.on_hand) if balance else Decimal(0)
        if on_hand < _dec(transit.qty):
            rows.append(
                {
                    "task_transit_id": transit.id,
                    "identity_id": transit.identity_id,
                    "book_location_id": transit.from_location_id,
                    "book_on_hand": str(on_hand),
                    "protected_qty": str(transit.qty),
                    "verdict": "book_position_does_not_cover_protection",
                }
            )
    return rows


# ---------------------------------------------------------------------------
# invariants
# ---------------------------------------------------------------------------


def transit_invariant_violations(session: Session, *,
                                 warehouse_id: int | None = None
                                 ) -> list[dict[str, Any]]:
    """In-transit invariants (I-C1..I-C6). Empty list = healthy.

    `warehouse_id` narrows the diagnostic to one warehouse's transits. Production callers use
    the whole set; a test that creates its own warehouse uses the filter so it reports on *its*
    facts instead of on rows another test left behind in a shared database.
    """
    problems: list[dict[str, Any]] = []

    stmt = select(TaskTransit).where(TaskTransit.state == "PENDING")
    if warehouse_id is not None:
        stmt = stmt.where(TaskTransit.from_location_id.in_(
            select(Location.id).where(Location.warehouse_id == warehouse_id)))
    pending = session.scalars(stmt).all()

    for transit in pending:
        # I-C1: an internal movement's stock must still be at the source, and the
        # balance must cover the protected quantity.
        if transit.quantity_source in ("FREE", "RESERVED"):
            balance = session.scalar(
                select(StockBalance).where(
                    StockBalance.location_id == transit.from_location_id,
                    StockBalance.identity_id == transit.identity_id,
                )
            )
            on_hand = _dec(balance.on_hand) if balance else Decimal(0)
            if on_hand < _dec(transit.qty):
                problems.append(
                    {
                        "invariant": "I-C1-protection-exceeds-on-hand",
                        "task_transit_id": transit.id,
                        "on_hand": str(on_hand),
                        "protected": str(transit.qty),
                    }
                )
        # I-C2: an IN_TRANSIT movement already left the source, so protecting it
        # again would double count (the ADJ-4 defect).
        if transit.quantity_source == "IN_TRANSIT":
            balance = session.scalar(
                select(StockBalance).where(
                    StockBalance.location_id == transit.from_location_id,
                    StockBalance.identity_id == transit.identity_id,
                )
            )
            if balance is not None and _dec(balance.on_hand) > 0:
                problems.append(
                    {
                        "invariant": "I-C2-in-transit-double-count",
                        "task_transit_id": transit.id,
                        "source_on_hand": str(balance.on_hand),
                    }
                )

    # I-C6: total protection on one balance key never exceeds the stock, and the
    # free part never exceeds the *unreserved* stock. This is the aggregate view
    # of F01: two tasks could each be individually plausible and still promise
    # 160 units out of a 100-unit balance.
    pair_stmt = (
        select(TaskTransit.from_location_id, TaskTransit.identity_id)
        .where(TaskTransit.state == "PENDING", TaskTransit.quantity_source != "IN_TRANSIT")
        .distinct()
    )
    if warehouse_id is not None:
        pair_stmt = pair_stmt.where(TaskTransit.from_location_id.in_(
            select(Location.id).where(Location.warehouse_id == warehouse_id)))
    for location_id, identity_id in session.execute(pair_stmt).all():
        rows = session.scalars(
            select(TaskTransit).where(
                TaskTransit.from_location_id == location_id,
                TaskTransit.identity_id == identity_id,
                TaskTransit.state == "PENDING",
                TaskTransit.quantity_source != "IN_TRANSIT",
            )
        ).all()
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity_id,
            )
        )
        on_hand = _dec(balance.on_hand) if balance else Decimal(0)
        reserved = _dec(balance.reserved) if balance else Decimal(0)
        held = _dec(balance.held) if balance else Decimal(0)
        free_protected = sum(
            (_dec(t.qty) for t in rows if t.quantity_source == "FREE"), Decimal(0)
        )
        total_protected = sum((_dec(t.qty) for t in rows), Decimal(0))
        if total_protected > on_hand:
            problems.append(
                {
                    "invariant": "I-C6-protection-exceeds-stock",
                    "location_id": location_id,
                    "identity_id": identity_id,
                    "protected_total": str(total_protected),
                    "on_hand": str(on_hand),
                }
            )
        reserved_protected = sum(
            (_dec(t.qty) for t in rows if t.quantity_source == "RESERVED"), Decimal(0)
        )
        if reserved_protected > 0:
            # A reservation covers a quantity once. Protecting it in two tasks
            # means the same units were promised twice (F01).
            still_reserved = _reserved_at(
                session, location_id=location_id, identity_id=identity_id
            )
            if reserved_protected > still_reserved:
                problems.append(
                    {
                        "invariant": "I-C6-reserved-protection-exceeds-reservation",
                        "location_id": location_id,
                        "identity_id": identity_id,
                        "reserved_protected": str(reserved_protected),
                        "reservation_remaining": str(still_reserved),
                    }
                )
        if free_protected > on_hand - reserved - held:
            problems.append(
                {
                    "invariant": "I-C6-free-protection-exceeds-unreserved",
                    "location_id": location_id,
                    "identity_id": identity_id,
                    "free_protected": str(free_protected),
                    "on_hand": str(on_hand),
                    "reserved": str(reserved),
                    "held": str(held),
                }
            )

    # I-C3: free-stock protection must never coexist with an equal reserved
    # deduction on the same key (that is the double-deduction defect).
    free_stmt = (
        select(TaskTransit.from_location_id, TaskTransit.identity_id).where(
            TaskTransit.state == "PENDING", TaskTransit.quantity_source == "FREE"
        ).distinct()
    )
    if warehouse_id is not None:
        free_stmt = free_stmt.where(TaskTransit.from_location_id.in_(
            select(Location.id).where(Location.warehouse_id == warehouse_id)))
    for key in session.execute(free_stmt).all():
        location_id, identity_id = key
        balance = session.scalar(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                StockBalance.identity_id == identity_id,
            )
        )
        if balance is None:
            continue
        on_hand = _dec(balance.on_hand)
        reserved = _dec(balance.reserved)
        held = _dec(balance.held)
        protected = inventory_service.protected_free_of(
            session, location_id=location_id, identity_id=identity_id
        )
        raw = on_hand - reserved - held - protected
        # Computed here rather than through `available()`: that function raises on
        # a negative raw value, and this checker exists precisely to *report* it.
        if raw < 0:
            problems.append(
                {
                    "invariant": "I-C3-negative-allocatable",
                    "location_id": location_id,
                    "identity_id": identity_id,
                    "allocatable": str(raw),
                    "reserved": str(reserved),
                    "protected_free": str(protected),
                }
            )

    # I-C4: a landed movement must have both timestamps and a matching ledger.
    for transit in session.scalars(
        select(TaskTransit).where(TaskTransit.state == "CONFIRMED_ARRIVAL")
    ).all():
        # Arrival and posting are different facts (P0005.5 C): an arrival that has not been
        # posted yet is pending work, not a broken chain.
        line = session.get(TaskLine, transit.task_line_id)
        if line is not None and _dec(line.posted_qty) < _dec(line.confirmed_qty):
            continue
        if transit.confirmed_at is None:
            problems.append(
                {"invariant": "I-C4-arrival-without-timestamp", "task_transit_id": transit.id}
            )
        landed = session.scalar(
            select(func.count())
            .select_from(StockLedger)
            .where(
                StockLedger.identity_id == transit.identity_id,
                StockLedger.location_id == transit.to_location_id,
                StockLedger.movement_type.in_(("transfer", "transfer_in")),
                StockLedger.qty_change > 0,
            )
        )
        if not landed:
            problems.append(
                {"invariant": "I-C4-arrival-without-ledger", "task_transit_id": transit.id}
            )

    # I-C5: at most one pending protection per (line, identity) — enforced by the
    # unique constraint, re-checked here so a restored dump is caught too.
    duplicates = session.execute(
        select(
            TaskTransit.task_line_id,
            TaskTransit.identity_id,
            TaskTransit.quantity_source,
            func.count(),
        )
        .where(TaskTransit.state == "PENDING")
        .group_by(
            TaskTransit.task_line_id, TaskTransit.identity_id, TaskTransit.quantity_source
        )
        .having(func.count() > 1)
    ).all()
    for task_line_id, identity_id, source, count in duplicates:
        problems.append(
            {
                "invariant": "I-C5-duplicate-protection",
                "task_line_id": task_line_id,
                "identity_id": identity_id,
                "quantity_source": source,
                "count": count,
            }
        )
    return problems
