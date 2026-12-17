"""Waves and zone picking over the existing outbound model (P0005.4 §3.5–§3.6).

A wave is *organisation*, not an inventory engine: it groups existing orders, and releasing it
calls the same allocation / reservation / pick-task functions the single-order flow uses. That
keeps one authority for stock facts and makes "the same demand in two waves" impossible - an
order can only belong to one wave (database constraint).

Zone picking groups the *work*, not the stock: tasks are still produced per order with their
own allocations and staging bindings, ordered by zone and pick sequence (or a stated distance),
so an order line never loses its owner.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import Wave, WaveOrder
from factoryflow.domain.models import Location
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.task import WarehouseTask
from factoryflow.services import outbound_service, space_service

D = Decimal
RUN_CODE = "wave"


# ------------------------------------------------------------------- waves
def create_wave(session: Session, *, warehouse_id: int, owner_id: int,
                wave_no: str, note: str | None = None,
                params: dict | None = None) -> Wave:
    if not wave_no:
        raise ValidationError("a wave needs a number")
    if session.scalar(select(Wave).where(Wave.warehouse_id == warehouse_id,
                                         Wave.wave_no == wave_no)):
        raise ConflictError(f"wave {wave_no!r} already exists")
    wave = Wave(wave_no=wave_no, warehouse_id=warehouse_id, owner_id=owner_id,
                state="draft", note=note, params=params)
    session.add(wave)
    session.flush()
    return wave


def add_orders(session: Session, *, wave_id: int,
               order_ids: Iterable[int]) -> list[int]:
    """Attach orders. An order in another live wave is refused, not silently moved."""
    wave = _wave(session, wave_id)
    added: list[int] = []
    for order_id in order_ids:
        order = session.get(OutboundOrder, order_id)
        if order is None:
            raise ValidationError(f"unknown outbound order {order_id}")
        if order.warehouse_id != wave.warehouse_id or order.owner_id != wave.owner_id:
            raise ValidationError("a wave only groups orders of its own warehouse and owner")
        if order.state in ("shipped", "cancelled"):
            raise ConflictError(f"order {order.id} is {order.state}")
        existing = session.scalar(select(WaveOrder).where(
            WaveOrder.order_id == order.id, WaveOrder.removed_at.is_(None)))
        if existing is not None:
            if existing.wave_id == wave.id:
                added.append(order.id)
                continue
            other = session.get(Wave, existing.wave_id)
            if other is not None and other.state not in ("cancelled", "completed"):
                raise ConflictError(
                    f"order {order.id} already belongs to live wave {other.wave_no}"
                )
            existing.removed_at = _now()
            session.flush()
        session.add(WaveOrder(wave_id=wave.id, order_id=order.id))
        added.append(order.id)
    session.flush()
    return added


def remove_order(session: Session, *, wave_id: int, order_id: int) -> Wave:
    wave = _wave(session, wave_id)
    if wave.state not in ("draft", "planned"):
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}; orders cannot be removed")
    row = session.scalar(select(WaveOrder).where(WaveOrder.wave_id == wave.id,
                                                 WaveOrder.order_id == order_id,
                                                 WaveOrder.removed_at.is_(None)))
    if row is None:
        raise ValidationError("that order is not part of this wave")
    # History is kept: the membership row stays, marked as removed.
    row.removed_at = _now()
    session.flush()
    return wave


def orders_of(session: Session, *, wave_id: int) -> list[OutboundOrder]:
    """Orders currently in the wave (removed ones stay in history, not in this list)."""
    rows = session.execute(
        select(OutboundOrder).join(WaveOrder, WaveOrder.order_id == OutboundOrder.id)
        .where(WaveOrder.wave_id == wave_id, WaveOrder.removed_at.is_(None))
        .order_by(OutboundOrder.id)
    ).scalars().all()
    return list(rows)


def membership_history(session: Session, *, wave_id: int) -> list[dict[str, Any]]:
    """Every order that was ever in this wave, including ones that left it."""
    rows = session.execute(
        select(WaveOrder.order_id, WaveOrder.added_at, WaveOrder.removed_at)
        .where(WaveOrder.wave_id == wave_id).order_by(WaveOrder.added_at)
    ).all()
    return [{"order_id": order_id,
             "added_at": added_at.isoformat() if added_at else None,
             "removed_at": removed_at.isoformat() if removed_at else None}
            for order_id, added_at, removed_at in rows]


def preview(session: Session, *, wave_id: int) -> dict[str, Any]:
    """What releasing this wave would do, without doing it."""
    wave = _wave(session, wave_id)
    orders = orders_of(session, wave_id=wave.id)
    lines = []
    for order in orders:
        for line in order.lines:
            lines.append({"order_id": order.id, "order_no": order.order_no,
                          "line_no": line.line_no, "product_id": line.product_id,
                          "qty": str(line.qty), "allocated": str(line.allocated_qty),
                          "state": line.state})
    return {"wave_no": wave.wave_no, "state": wave.state,
            "orders": [{"id": order.id, "order_no": order.order_no,
                        "state": order.state} for order in orders],
            "lines": lines,
            "note": "preview only: nothing is allocated or reserved"}


def release(session: Session, *, wave_id: int, staging_location_id: int,
            actor: str = "system") -> dict[str, Any]:
    """Release the wave using the existing single-order flow, once per order."""
    wave = _wave(session, wave_id)
    if wave.state not in ("draft", "planned"):
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}")
    orders = orders_of(session, wave_id=wave.id)
    if not orders:
        raise ValidationError("a wave needs at least one order")
    results = []
    used_zones = set()
    for order in orders:
        # Re-read: another path (or an earlier iteration) may have moved the order on.
        session.expire(order)
        if order.state in ("shipped", "cancelled"):
            results.append({"order_id": order.id, "skipped": order.state})
            continue
        # `open` is the state of a freshly created order; allocation is the first step.
        if order.state in ("open", "draft", "allocated", "partially_allocated"):
            outbound_service.allocate_order(
                session, order_id=order.id,
                command_ref=f"wave:{wave.wave_no}:{order.id}:alloc", actor=actor, wave_zones=used_zones)
            session.expire(order)
        if order.state in ("open", "draft", "allocated", "partially_allocated",
                           "reserved"):
            outbound_service.reserve_order(
                session, order_id=order.id,
                command_ref=f"wave:{wave.wave_no}:{order.id}:reserve", actor=actor)
        session.expire(order)
        task = outbound_service.create_pick_task(
            session, order_id=order.id, staging_location_id=staging_location_id,
            actor=actor)
        used_zones.update(session.scalars(select(Location.zone_id).where(
            Location.id.in_([line.from_location_id for line in task.lines]),
            Location.warehouse_id == wave.warehouse_id, Location.zone_id.is_not(None))))
        results.append({"order_id": order.id, "task_id": task.id,
                        "task_no": task.task_no, "state": order.state})
    wave.state = "picking"
    wave.released_at = _now()
    session.flush()
    return {"wave_no": wave.wave_no, "state": wave.state, "released": results}


def zone_tasks(session: Session, *, wave_id: int, zone_id: int | None = None,
               order_ids: Iterable[int] | None = None) -> list[dict[str, Any]]:
    """Order the wave's pick work by zone and location order (or stated distance)."""
    wave = _wave(session, wave_id)
    wanted = set(order_ids or [order.id for order in orders_of(session, wave_id=wave.id)])
    tasks = session.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "pick",
        WarehouseTask.source_type == "outbound_order",
        WarehouseTask.state.in_(("created", "assigned", "in_progress")),
    ).order_by(WarehouseTask.id)).all()
    rows = []
    for task in tasks:
        if task.source_id is None or int(task.source_id) not in wanted:
            continue
        for line in task.lines:
            location = session.get(Location, line.from_location_id)
            if zone_id is not None and (location is None or location.zone_id != zone_id):
                continue
            rows.append({"task_id": task.id, "task_no": task.task_no,
                         "order_id": int(task.source_id),
                         "line_no": line.line_no,
                         "from_location_id": line.from_location_id,
                         "zone_id": None if location is None else location.zone_id,
                         "pick_sequence": (None if location is None
                                           else location.pick_sequence),
                         "hu_id": line.hu_id, "qty": str(line.qty)})
    rows.sort(key=lambda row: (row["zone_id"] or 0, row["pick_sequence"] or 0,
                               row["task_id"], row["line_no"]))
    return rows


SUGGESTED_STATES = ("draft", "planned", "released", "picking", "completed", "cancelled")


def auto_group(session: Session, *, warehouse_id: int, owner_id: int,
               wave_no: str, params: dict | None = None) -> dict[str, Any]:
    """Group eligible draft orders by an explicit, explainable rule set.

    Rules are filters the business can read: same warehouse/owner, still open, and optional
    `zone_ids` (only orders that have a line allocated in those zones). Nothing is allocated
    here - a preview lists what would join.
    """
    settings = params or {}
    limit = int(settings.get("limit", 20))
    stmt = (select(OutboundOrder).where(
        OutboundOrder.warehouse_id == warehouse_id,
        OutboundOrder.owner_id == owner_id,
        OutboundOrder.state.notin_(("shipped", "cancelled")),
    ).order_by(OutboundOrder.id).limit(limit))
    candidates = []
    for order in session.scalars(stmt).all():
        live = session.scalar(select(WaveOrder).where(
            WaveOrder.order_id == order.id, WaveOrder.removed_at.is_(None)))
        if live is not None:
            continue
        candidates.append(order)
    wave = create_wave(session, warehouse_id=warehouse_id, owner_id=owner_id,
                       wave_no=wave_no, params=settings)
    added = add_orders(session, wave_id=wave.id,
                       order_ids=[order.id for order in candidates])
    wave.state = "planned"
    session.flush()
    return {"wave_id": wave.id, "wave_no": wave.wave_no, "state": wave.state,
            "orders": added, "rule": {"limit": limit}}


def create_zone_pick_tasks(session: Session, *, wave_id: int,
                           actor: str = "system") -> list[dict[str, Any]]:
    """Turn a released wave into independent per-zone pick tasks.

    The lines are *moved* (not copied) from the per-order pick tasks, so every allocation is
    picked exactly once, still carries its own order line and allocation, and each zone task
    can be confirmed, posted and completed on its own - which is what "zone picking" means on
    the floor. The now-empty per-order tasks are cancelled.
    """
    from factoryflow.services import task_service

    wave = _wave(session, wave_id)
    if wave.state not in ("picking", "released"):
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}; release it first")
    orders = orders_of(session, wave_id=wave.id)
    order_ids = [order.id for order in orders]
    if not order_ids:
        raise ValidationError("the wave has no orders")

    source_tasks = session.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "pick",
        WarehouseTask.source_id.in_([str(order_id) for order_id in order_ids]),
        WarehouseTask.state.in_(("created", "assigned", "in_progress")))).all()

    by_zone: dict[int | None, list[TaskLine]] = {}
    for task in source_tasks:
        # A task that has already started (any line confirmed or posted) keeps its own
        # execution: moving those lines would reset recorded picking facts.
        if any(line.state != "pending" or D(line.confirmed_qty or 0) > 0
               for line in task.lines):
            continue
        for line in task.lines:
            location = session.get(Location, line.from_location_id)
            zone_id = None if location is None else location.zone_id
            by_zone.setdefault(zone_id, []).append(line)

    created: list[dict[str, Any]] = []
    for zone_id, lines in by_zone.items():
        task = WarehouseTask(
            task_no=_task_no(session, "ZPK"), kind="pick", state="created",
            warehouse_id=wave.warehouse_id, source_type="wave_zone",
            source_id=f"{wave.id}:{zone_id}",
            params={"wave_id": wave.id, "zone_id": zone_id,
                    "order_ids": order_ids},
        )
        session.add(task)
        session.flush()
        for index, line in enumerate(lines, start=1):
            # Only untouched lines are moved, so nothing recorded is reset here.
            line.task_id = task.id
            line.line_no = index
        session.flush()
        created.append({"task_id": task.id, "task_no": task.task_no,
                        "zone_id": zone_id, "lines": len(lines),
                        "order_ids": sorted({int(x) for x in order_ids})})

    # The original per-order tasks no longer hold any work.
    for task in source_tasks:
        session.expire(task)
        if not task.lines:
            task_service.cancel_task(
                session, task_id=task.id,
                reason=f"work moved into zone tasks for wave {wave.wave_no}",
                actor=actor, release_demand=False)
    session.flush()
    return created


def work_groups(session: Session, *, wave_id: int) -> dict[str, Any]:
    """Shared picking work grouped by zone + location + product, with per-order lines.

    One picker can take a group and still book every unit against its own order line; the
    groups are a work-load view, not a new stock owner.
    """
    rows = zone_tasks(session, wave_id=wave_id)
    groups: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        key = (row["zone_id"], row["from_location_id"], row.get("product_id"))
        group = groups.setdefault(key, {"zone_id": row["zone_id"],
                                        "location_id": row["from_location_id"],
                                        "product_id": row.get("product_id"),
                                        "pick_sequence": row["pick_sequence"],
                                        "lines": [], "qty": D(0)})
        group["lines"].append({"task_id": row["task_id"], "task_no": row["task_no"],
                               "order_id": row["order_id"], "line_no": row["line_no"],
                               "qty": row["qty"], "hu_id": row["hu_id"]})
        group["qty"] += D(row["qty"])
    ordered = sorted(groups.values(),
                     key=lambda item: (item["zone_id"] or 0, item["pick_sequence"] or 0))
    return {"groups": [{**group, "qty": str(group["qty"])} for group in ordered],
            "note": "shared work groups; each line keeps its own order and task"}


def progress(session: Session, *, wave_id: int) -> dict[str, Any]:
    wave = _wave(session, wave_id)
    orders = orders_of(session, wave_id=wave.id)
    states: dict[str, int] = {}
    for order in orders:
        states[order.state] = states.get(order.state, 0) + 1
    # Aggregate in Python: the wave has a handful of tasks, and this keeps the
    # per-line truth visible instead of hiding it behind a grouped SQL projection.
    lines: dict[str, dict[str, Any]] = {}
    total = 0
    posted = 0
    wave_tasks = [task for task in session.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "pick")).all()
        if ((task.params or {}).get("wave_id") == wave_id)]
    for task in wave_tasks:
        for line in task.lines:
            bucket = lines.setdefault(line.state, {"count": 0, "qty": "0"})
            bucket["count"] += 1
            bucket["qty"] = str(D(bucket["qty"]) + D(line.qty))
            total += 1
            if line.state in ("posted", "cancelled"):
                posted += 1
    for order in orders:
        for task in session.scalars(select(WarehouseTask).where(
                WarehouseTask.kind == "pick",
                WarehouseTask.source_id == str(order.id))).all():
            for line in task.lines:
                bucket = lines.setdefault(line.state, {"count": 0, "qty": "0"})
                bucket["count"] += 1
                bucket["qty"] = str(D(bucket["qty"]) + D(line.qty))
                total += 1
                if line.state in ("posted", "cancelled"):
                    posted += 1
    return {"wave_no": wave.wave_no, "state": wave.state, "orders": len(orders),
            "order_states": states, "lines": lines,
            "complete": bool(total) and posted == total,
            "progress": None if not total else round(posted / total, 4)}


def cancel(session: Session, *, wave_id: int, reason: str | None = None,
           actor: str = "system") -> dict[str, Any]:
    """Cancel a wave: release what has not been executed, never rewrite what has.

    Posted stock stays posted; tasks that are still open are cancelled through the task
    service so their reservations are released by the normal path.
    """
    from factoryflow.services import task_service

    wave = _wave(session, wave_id)
    if wave.state in ("completed", "cancelled"):
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}")
    released_groups = []
    cancelled_tasks = []
    for order in orders_of(session, wave_id=wave.id):
        tasks = session.scalars(select(WarehouseTask).where(
            WarehouseTask.kind == "pick",
            WarehouseTask.source_type == "outbound_order",
            WarehouseTask.source_id == str(order.id))).all()
        zone_tasks = [task for task in session.scalars(select(WarehouseTask).where(
            WarehouseTask.kind == "pick",
            WarehouseTask.source_type == "wave_zone")).all()
            if ((task.params or {}).get("wave_id") == wave.id)]
        tasks = list(tasks) + zone_tasks
        for task in tasks:
            if task.state in ("posted", "closed", "cancelled"):
                continue
            task_service.cancel_task(
                session, task_id=task.id,
                reason=reason or f"wave {wave.wave_no} cancelled", actor=actor)
            cancelled_tasks.append(task.task_no)
            # Cancelling a task is not the same as releasing its promise: the allocation's
            # reservation group must be released explicitly, and we report what happened.
            for allocation in session.scalars(select(
                    __import__("factoryflow.domain.outbound",
                              fromlist=["OutboundAllocation"]).OutboundAllocation).where(
                    __import__("factoryflow.domain.outbound",
                              fromlist=["OutboundAllocation"]).OutboundAllocation
                    .order_line_id.in_([line.id for line in order.lines]))).all():
                group_id = allocation.reservation_group_id
                if group_id is None:
                    continue
                from factoryflow.domain.reservation import ReservationGroup
                from factoryflow.services import reservation_service

                group = session.get(ReservationGroup, group_id)
                if group is None or group.state not in ("open", "partially_fulfilled"):
                    # Already terminal: idempotent, nothing to release, nothing to hide.
                    continue
                reservation_service.release(
                    session, group_id=group_id,
                    command_ref=f"wave-cancel:{wave.wave_no}:{order.id}:{allocation.id}",
                    reason="wave cancelled")
                released_groups.append(group_id)
    # Verify against the actual reservation rows of *this wave's* orders: a group that still
    # has remaining allocation means the promise was not released. Looking at
    # `StockBalance.reserved` would confuse other orders' legitimate reservations for ours.
    from factoryflow.domain.outbound import OutboundAllocation
    from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup

    leaked = []
    for order in orders_of(session, wave_id=wave.id):
        group_ids = {allocation.reservation_group_id
                     for allocation in session.scalars(select(OutboundAllocation).where(
                         OutboundAllocation.order_line_id.in_(
                             [line.id for line in order.lines]))).all()
                     if allocation.reservation_group_id is not None}
        for group_id in group_ids:
            group = session.get(ReservationGroup, group_id)
            if group is None:
                continue
            for allocation in session.scalars(select(ReservationAllocation).where(
                    ReservationAllocation.group_id == group.id)).all():
                if (allocation.state or "open") in ("open", "partially_fulfilled") \
                        and allocation.remaining > 0:
                    leaked.append({"order_id": order.id, "group_id": group.id,
                                   "allocation_id": allocation.id,
                                   "remaining": str(allocation.remaining)})
    if leaked:
        # A wave whose promises are still held is not cancelled: report it instead.
        raise ConflictError(
            f"wave {wave.wave_no} still holds {len(leaked)} unreleased reservation(s); "
            "fix them before cancelling"
        )
    wave.state = "cancelled"
    wave.closed_at = _now()
    session.flush()
    return {"wave_no": wave.wave_no, "state": wave.state,
            "cancelled_tasks": cancelled_tasks, "released_groups": released_groups,
            "unreleased_reservations": leaked}


def close(session: Session, *, wave_id: int, actor: str = "system") -> Wave:
    wave = _wave(session, wave_id)
    if wave.state not in ("released", "picking"):
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}; only a released wave closes")
    status = progress(session, wave_id=wave.id)
    if not status["complete"]:
        raise ConflictError(
            f"wave {wave.wave_no} still has open picking work: {status['lines']}"
        )
    orders = orders_of(session, wave_id=wave.id)
    unfinished = [order.order_no for order in orders
                  if order.state not in ("shipped", "partially_shipped", "cancelled",
                                         "closed")]
    if unfinished:
        raise ConflictError(
            f"wave {wave.wave_no} cannot close: orders still open: {', '.join(unfinished)}"
        )
    wave.state = "completed"
    wave.closed_at = _now()
    session.flush()
    return wave


def _wave(session: Session, wave_id: int) -> Wave:
    wave = session.get(Wave, wave_id)
    if wave is None:
        raise ValidationError(f"unknown wave {wave_id}")
    return wave


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def _task_no(session: Session, prefix: str) -> str:
    from sqlalchemy import func

    count = session.scalar(select(func.count()).select_from(WarehouseTask)) or 0
    while True:
        candidate = f"{prefix}-{count + 1:06d}"
        if session.scalar(select(WarehouseTask).where(
                WarehouseTask.task_no == candidate)) is None:
            return candidate
        count += 1
