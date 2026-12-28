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

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import Wave, WaveOrder
from factoryflow.domain.models import Location
from factoryflow.domain.outbound import OutboundOrder, OutboundLine, OutboundAllocation
from factoryflow.domain.task import WarehouseTask, TaskLine
from factoryflow.services import outbound_service

D = Decimal
ELIGIBLE = ("open", "allocated", "partially_allocated")


def _eligible():
    active = (
        select(WarehouseTask.id)
        .where(
            WarehouseTask.kind == "pick",
            WarehouseTask.source_type == "outbound_order",
            WarehouseTask.source_id == cast(OutboundOrder.id, String),
            WarehouseTask.state.not_in(("cancelled", "closed", "posted")),
        )
        .exists()
    )
    protected = (
        select(OutboundLine.id)
        .join(OutboundAllocation)
        .where(
            OutboundLine.order_id == OutboundOrder.id,
            OutboundAllocation.state != "released",
            (
                OutboundAllocation.dock_demand_id.is_not(None)
                | (OutboundAllocation.state != "allocated")
            ),
        )
        .exists()
    )
    return select(OutboundOrder).where(
        OutboundOrder.state.in_(ELIGIBLE), ~active, ~protected
    )


def _tasks(session, wave):
    """Only tasks created at release or subsequently proven by wave-zone binding."""
    if not wave.released_at:
        return []
    from factoryflow.approvals import ApiCommand

    task = WarehouseTask
    orders = set(
        session.scalars(select(WaveOrder.order_id).where(WaveOrder.wave_id == wave.id))
    )
    ordinary = (task.source_type == "outbound_order") & (
        task.params["release_wave_id"].as_string() == str(wave.id)
    )
    split = (task.source_type == "wave_zone") & (
        task.params["wave_id"].as_string() == str(wave.id)
    )
    stmt = select(task).where(
        task.kind == "pick", task.warehouse_id == wave.warehouse_id
    )
    tasks = list(session.scalars(stmt.where(ordinary | split).order_by(task.id)))
    assigned = {t.source_id for t in tasks if t.source_type == "outbound_order"}
    if not assigned <= {str(i) for i in orders}:
        raise ConflictError("任务与波次成员不一致，请核实。")
    if not assigned:
        # Before release_wave_id, the command receipt proved the precise task-order pair.
        # Never infer it from time, a similar task number or the order alone.
        proofs = session.scalars(
            select(ApiCommand.result).where(
                ApiCommand.capability_id == "CAP-OUT-014",
                ApiCommand.status == "succeeded",
                ApiCommand.result["action"].as_string() == "release",
                ApiCommand.result["wave"]["id"].as_string() == str(wave.id),
            )
        ).all()
        if len(proofs) == 1:
            expected = {
                x["task_id"]: str(x["order_id"])
                for x in proofs[0]["released"]
                if x.get("order_id") in orders and x.get("task_id")
            }
            original = session.scalars(
                stmt.where(task.id.in_(expected), task.source_type == "outbound_order")
            ).all()
            if any(
                t.source_id != expected[t.id] or (t.params or {}).get("release_wave_id")
                for t in original
            ) or len(original) != len(expected):
                raise ConflictError("原波次回执与实际任务不一致。")
            tasks.extend(original)
    return sorted(tasks, key=lambda t: t.id)


# ------------------------------------------------------------------- waves
def create_wave(
    session: Session,
    *,
    warehouse_id: int,
    owner_id: int,
    wave_no: str,
    note: str | None = None,
    params: dict | None = None,
) -> Wave:
    if not wave_no or not wave_no.strip():
        raise ValidationError("a wave needs a number")
    if session.scalar(
        select(Wave).where(Wave.warehouse_id == warehouse_id, Wave.wave_no == wave_no)
    ):
        raise ConflictError(f"wave {wave_no!r} already exists")
    wave = Wave(
        wave_no=wave_no,
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        state="draft",
        note=note,
        params=params,
    )
    session.add(wave)
    session.flush()
    return wave


def add_orders(
    session: Session, *, wave_id: int, order_ids: Iterable[int]
) -> list[int]:
    """Attach orders. An order in another live wave is refused, not silently moved."""
    wave = _wave(session, wave_id)
    if wave.state not in ("draft", "planned"):
        raise ConflictError("已下达或结束的波次不能编组。")
    added: list[int] = []
    for order_id in order_ids:
        order = session.get(OutboundOrder, order_id)
        if order is None:
            raise ValidationError(f"unknown outbound order {order_id}")
        if order.warehouse_id != wave.warehouse_id or order.owner_id != wave.owner_id:
            raise ValidationError(
                "a wave only groups orders of its own warehouse and owner"
            )
        if not session.scalar(_eligible().where(OutboundOrder.id == order.id)):
            raise ConflictError("请选择尚未预占、派工或关闭的普通出库需求。")
        previous = session.get(WaveOrder, (wave.id, order.id))
        if previous and previous.removed_at:
            raise ConflictError("原成员已移出，请保留历史并选择新波次。")
        existing = session.scalar(
            select(WaveOrder).where(
                WaveOrder.order_id == order.id, WaveOrder.removed_at.is_(None)
            )
        )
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
        raise ConflictError(
            f"wave {wave.wave_no} is {wave.state}; orders cannot be removed"
        )
    row = session.scalar(
        select(WaveOrder).where(
            WaveOrder.wave_id == wave.id,
            WaveOrder.order_id == order_id,
            WaveOrder.removed_at.is_(None),
        )
    )
    if row is None:
        raise ValidationError("that order is not part of this wave")
    # History is kept: the membership row stays, marked as removed.
    row.removed_at = _now()
    session.flush()
    return wave


def orders_of(session: Session, *, wave_id: int) -> list[OutboundOrder]:
    """Orders currently in the wave (removed ones stay in history, not in this list)."""
    rows = (
        session.execute(
            select(OutboundOrder)
            .join(WaveOrder, WaveOrder.order_id == OutboundOrder.id)
            .where(WaveOrder.wave_id == wave_id, WaveOrder.removed_at.is_(None))
            .order_by(OutboundOrder.id)
        )
        .scalars()
        .all()
    )
    return list(rows)


def membership_history(session: Session, *, wave_id: int) -> list[dict[str, Any]]:
    """Every order that was ever in this wave, including ones that left it."""
    rows = session.execute(
        select(WaveOrder.order_id, WaveOrder.added_at, WaveOrder.removed_at)
        .where(WaveOrder.wave_id == wave_id)
        .order_by(WaveOrder.added_at)
    ).all()
    return [
        {
            "order_id": order_id,
            "added_at": added_at.isoformat() if added_at else None,
            "removed_at": removed_at.isoformat() if removed_at else None,
        }
        for order_id, added_at, removed_at in rows
    ]


def preview(session: Session, *, wave_id: int) -> dict[str, Any]:
    """What releasing this wave would do, without doing it."""
    wave = _wave(session, wave_id)
    orders = orders_of(session, wave_id=wave.id)
    lines = []
    for order in orders:
        for line in order.lines:
            lines.append(
                {
                    "order_id": order.id,
                    "order_no": order.order_no,
                    "line_no": line.line_no,
                    "product_id": line.product_id,
                    "qty": str(line.qty),
                    "allocated": str(line.allocated_qty),
                    "state": line.state,
                }
            )
    return {
        "wave_no": wave.wave_no,
        "state": wave.state,
        "orders": [
            {"id": order.id, "order_no": order.order_no, "state": order.state}
            for order in orders
        ],
        "lines": lines,
        "note": "preview only: nothing is allocated or reserved",
    }


def release(
    session: Session,
    *,
    wave_id: int,
    staging_location_id: int,
    actor: str = "system",
    scope=None,
) -> dict[str, Any]:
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
        if not session.scalar(_eligible().where(OutboundOrder.id == order.id)):
            raise ConflictError("需求已变化，请核对预占与派工，移出无法下达的订单。")
        ref = f"wv:{wave.id}:{order.id}"
        outbound_service.allocate_order(
            session,
            order_id=order.id,
            command_ref=ref + ":a",
            actor=actor,
            wave_zones=used_zones,
            scope=scope,
        )
        outbound_service.reserve_order(
            session, order_id=order.id, command_ref=ref + ":r", actor=actor, scope=scope
        )
        task = outbound_service.create_pick_task(
            session,
            order_id=order.id,
            staging_location_id=staging_location_id,
            actor=actor,
            scope=scope,
        )
        task.params = {**(task.params or {}), "release_wave_id": wave.id}
        session.flush()
        used_zones.update(
            session.scalars(
                select(Location.zone_id).where(
                    Location.id.in_([line.from_location_id for line in task.lines]),
                    Location.warehouse_id == wave.warehouse_id,
                    Location.zone_id.is_not(None),
                )
            )
        )
        results.append(
            {
                "order_id": order.id,
                "task_id": task.id,
                "task_no": task.task_no,
                "state": order.state,
            }
        )
    wave.state = "picking"
    wave.released_at = _now()
    session.flush()
    return {"wave_no": wave.wave_no, "state": wave.state, "released": results}


def zone_tasks(
    session: Session,
    *,
    wave_id: int,
    zone_id: int | None = None,
    order_ids: Iterable[int] | None = None,
) -> list[dict[str, Any]]:
    """Order the wave's pick work by zone and location order (or stated distance)."""
    wave = _wave(session, wave_id)
    members = {order.id for order in orders_of(session, wave_id=wave.id)}
    wanted = set(order_ids) if order_ids is not None else members
    if not wanted <= members:
        raise ValidationError("只能查询本波次的订单。")
    rows = []
    for task in _tasks(session, wave):
        if task.state not in ("created", "assigned", "in_progress"):
            continue
        for line in task.lines:
            oid = session.scalar(
                select(OutboundLine.order_id)
                .join(OutboundAllocation)
                .where(OutboundAllocation.id == line.outbound_allocation_id)
            )
            if oid not in members:
                raise ConflictError("请核实分区拣货归属。")
            if oid not in wanted:
                continue
            location = session.get(Location, line.from_location_id)
            if zone_id is not None and (
                location is None or location.zone_id != zone_id
            ):
                continue
            rows.append(
                {
                    "task_id": task.id,
                    "task_no": task.task_no,
                    "order_id": oid,
                    "product_id": line.product_id,
                    "uom": line.uom,
                    "line_no": line.line_no,
                    "from_location_id": line.from_location_id,
                    "zone_id": None if location is None else location.zone_id,
                    "pick_sequence": (
                        None if location is None else location.pick_sequence
                    ),
                    "hu_id": line.hu_id,
                    "qty": str(line.qty),
                }
            )
    rows.sort(
        key=lambda row: (
            row["zone_id"] or 0,
            row["pick_sequence"] or 0,
            row["task_id"],
            row["line_no"],
        )
    )
    return rows


SUGGESTED_STATES = ("draft", "planned", "released", "picking", "completed", "cancelled")


def auto_group(
    session: Session,
    *,
    warehouse_id: int,
    owner_id: int,
    wave_no: str,
    params: dict | None = None,
) -> dict[str, Any]:
    """Group eligible draft orders by an explicit, explainable rule set.

    Rules are filters the business can read: same warehouse/owner, still open, and optional
    `zone_ids` (only orders that have a line allocated in those zones). Nothing is allocated
    here - a preview lists what would join.
    """
    settings = params or {}
    limit = settings.get("limit", 20)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValidationError("每次自动分组可选 1 至 200 单。")
    live = (
        select(WaveOrder.order_id)
        .join(Wave)
        .where(
            WaveOrder.removed_at.is_(None),
            Wave.state.not_in(("cancelled", "completed")),
        )
    )
    stmt = _eligible().where(
        OutboundOrder.warehouse_id == warehouse_id,
        OutboundOrder.owner_id == owner_id,
        OutboundOrder.id.not_in(live),
    )
    if settings.get("zone_ids"):
        stmt = stmt.where(
            OutboundOrder.id.in_(
                select(OutboundLine.order_id)
                .join(OutboundAllocation)
                .join(Location, Location.id == OutboundAllocation.location_id)
                .where(
                    OutboundAllocation.state == "allocated",
                    Location.warehouse_id == warehouse_id,
                    Location.zone_id.in_(settings["zone_ids"]),
                )
            )
        )
    candidates = session.scalars(stmt.order_by(OutboundOrder.id).limit(limit)).all()
    wave = create_wave(
        session,
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        wave_no=wave_no,
        params=settings,
    )
    added = add_orders(
        session, wave_id=wave.id, order_ids=[order.id for order in candidates]
    )
    wave.state = "planned"
    session.flush()
    return {
        "wave_id": wave.id,
        "wave_no": wave.wave_no,
        "state": wave.state,
        "orders": added,
        "rule": {"limit": limit},
    }


def create_zone_pick_tasks(
    session: Session, *, wave_id: int, actor: str = "system"
) -> list[dict[str, Any]]:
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

    source_tasks = [
        t
        for t in _tasks(session, wave)
        if t.source_type == "outbound_order"
        and t.source_id in {str(i) for i in order_ids}
        and t.state == "created"
    ]
    if not source_tasks:
        # A repeat request after assignment or confirmation creates zero new tasks.
        return []
    original_orders = {task.id: int(task.source_id) for task in source_tasks}
    by_zone: dict[int | None, list[TaskLine]] = {}
    for task in source_tasks:
        # A task that has already started (any line confirmed or posted) keeps its own
        # execution: moving those lines would reset recorded picking facts.
        if any(
            line.state != "pending" or D(line.confirmed_qty or 0) > 0
            for line in task.lines
        ):
            continue
        for line in task.lines:
            location = session.get(Location, line.from_location_id)
            if not location or location.warehouse_id != wave.warehouse_id:
                raise ConflictError("来源库位已变化，请核对原分配。")
            zone_id = location.zone_id
            by_zone.setdefault(zone_id, []).append(line)

    if not by_zone:
        return []
    created: list[dict[str, Any]] = []
    for zone_id, lines in by_zone.items():
        zone_orders = sorted({original_orders[line.task_id] for line in lines})
        task = WarehouseTask(
            task_no=_task_no(session, "ZPK"),
            kind="pick",
            state="created",
            warehouse_id=wave.warehouse_id,
            source_type="wave_zone",
            source_id=f"{wave.id}:{zone_id}",
            params={"wave_id": wave.id, "zone_id": zone_id, "order_ids": zone_orders},
        )
        session.add(task)
        session.flush()
        for index, line in enumerate(lines, start=1):
            # Only untouched lines are moved, so nothing recorded is reset here.
            line.task_id = task.id
            line.line_no = index
        session.flush()
        created.append(
            {
                "task_id": task.id,
                "task_no": task.task_no,
                "zone_id": zone_id,
                "lines": len(lines),
                "order_ids": zone_orders,
            }
        )

    # The original per-order tasks no longer hold any work.
    for task in source_tasks:
        session.expire(task)
        if not task.lines:
            task_service.cancel_task(
                session,
                task_id=task.id,
                reason=f"work moved into zone tasks for wave {wave.wave_no}",
                actor=actor,
                release_demand=False,
            )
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
        key = (row["zone_id"], row["from_location_id"], row["product_id"], row["uom"])
        group = groups.setdefault(
            key,
            {
                "zone_id": row["zone_id"],
                "location_id": row["from_location_id"],
                "product_id": row["product_id"],
                "uom": row["uom"],
                "pick_sequence": row["pick_sequence"],
                "lines": [],
                "qty": D(0),
            },
        )
        group["lines"].append(
            {
                "task_id": row["task_id"],
                "task_no": row["task_no"],
                "order_id": row["order_id"],
                "line_no": row["line_no"],
                "qty": row["qty"],
                "hu_id": row["hu_id"],
            }
        )
        group["qty"] += D(row["qty"])
    ordered = sorted(
        groups.values(),
        key=lambda item: (item["zone_id"] or 0, item["pick_sequence"] or 0),
    )
    return {
        "groups": [{**group, "qty": str(group["qty"])} for group in ordered],
        "note": "shared work groups; each line keeps its own order and task",
    }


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
    tasks = _tasks(session, wave)
    for task in tasks:
        for line in task.lines:
            bucket = lines.setdefault(line.state, {"count": 0, "qty": "0"})
            bucket["count"] += 1
            bucket["qty"] = str(D(bucket["qty"]) + D(line.qty))
            total += 1
            if line.state == "posted":
                posted += 1
    return {
        "wave_no": wave.wave_no,
        "state": wave.state,
        "orders": len(orders),
        "order_states": states,
        "can_split": any(
            t.source_type == "outbound_order"
            and t.state == "created"
            and t.lines
            and all(l.state == "pending" and not l.confirmed_qty for l in t.lines)
            for t in tasks
        ),
        "lines": lines,
        "attribution_unknown": bool(wave.released_at and not tasks),
        "tasks": [{"id": t.id, "number": t.task_no, "state": t.state} for t in tasks],
        "complete": bool(total) and posted == total,
        "progress": None if not total else round(posted / total, 4),
    }


def cancel(
    session: Session, *, wave_id: int, reason: str | None = None, actor: str = "system"
) -> dict[str, Any]:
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
    from factoryflow.domain.reservation import ReservationGroup, ReservationAllocation
    from factoryflow.services import reservation_service

    tasks = _tasks(session, wave)
    orders = {o.id: o for o in orders_of(session, wave_id=wave.id)}
    lines = {line.id: line for o in orders.values() for line in o.lines}
    touched = set()
    if wave.released_at:
        proven = set(
            session.scalars(
                select(OutboundLine.order_id)
                .join(OutboundAllocation)
                .join(
                    TaskLine, TaskLine.outbound_allocation_id == OutboundAllocation.id
                )
                .where(TaskLine.task_id.in_([t.id for t in tasks]))
            )
        )
        if proven != set(orders):
            raise ConflictError("原派工归属无法证明，请按订单核实。")
    for task in tasks:
        if task.state in ("posted", "closed"):
            continue
        if task.state != "cancelled":
            task_service.cancel_task(
                session,
                task_id=task.id,
                reason=reason or f"wave {wave.wave_no} cancelled",
                actor=actor,
            )
            cancelled_tasks.append(task.task_no)
        for work in task.lines:
            allocation = session.get(OutboundAllocation, work.outbound_allocation_id)
            if not allocation or allocation.order_line_id not in lines:
                raise ConflictError("拣货分配与波次成员不一致。")
            line = lines[allocation.order_line_id]
            if allocation.state == "released":
                continue
            if (
                allocation.state != "reserved"
                or allocation.picked_qty
                or allocation.dock_demand_id
                or allocation.qty != work.qty
                or line.allocated_qty < allocation.qty
                or not allocation.reservation_group_id
            ):
                raise ConflictError("已有实物执行或分配变化，请先核对拣货与退拣。")
            group = session.get(ReservationGroup, allocation.reservation_group_id)
            if (
                not group
                or group.state != "open"
                or group.source_type != "outbound_allocation"
                or group.source_id != str(allocation.id)
                or group.allocated_qty != allocation.qty
            ):
                raise ConflictError("分配与实际预占不一致，请核实原单。")
            reservation_service.release(
                session,
                group_id=group.id,
                warehouse_id=wave.warehouse_id,
                command_ref=f"wvc:{wave.id}:{allocation.id}",
                reason="wave cancelled",
            )
            released_groups.append(group.id)
            allocation.state = "released"
            line.allocated_qty -= allocation.qty
            line.short_qty = line.qty - line.allocated_qty
            line.state = "partially_allocated" if line.allocated_qty else "open"
            touched.add(line.order_id)
            session.flush()
    for oid in touched:
        order = orders[oid]
        if (
            order.state != "picking"
            or any(l.picked_qty or l.shipped_qty for l in order.lines)
            or session.scalar(
                select(OutboundAllocation.id).where(
                    OutboundAllocation.order_line_id.in_([l.id for l in order.lines]),
                    OutboundAllocation.state.not_in(("released", "allocated")),
                )
            )
        ):
            raise ConflictError("请先核对订单余量及其他在办占用。")
        order.state = (
            "partially_allocated"
            if any(l.allocated_qty for l in order.lines)
            else "open"
        )
    leaked = session.scalars(
        select(ReservationAllocation.id).where(
            ReservationAllocation.group_id.in_(released_groups),
            ReservationAllocation.state == "open",
        )
    ).all()
    if leaked:
        raise ConflictError("仍有活动预占，已撤回本次取消。")
    wave.state = "cancelled"
    wave.closed_at = _now()
    session.flush()
    return {
        "wave_no": wave.wave_no,
        "state": wave.state,
        "cancelled_tasks": cancelled_tasks,
        "released_groups": released_groups,
        "unreleased_reservations": leaked,
    }


def close(session: Session, *, wave_id: int, actor: str = "system") -> Wave:
    wave = _wave(session, wave_id)
    if wave.state not in ("released", "picking"):
        raise ConflictError(
            f"wave {wave.wave_no} is {wave.state}; only a released wave closes"
        )
    status = progress(session, wave_id=wave.id)
    if not status["complete"]:
        raise ConflictError(
            f"wave {wave.wave_no} still has open picking work: {status['lines']}"
        )
    orders = orders_of(session, wave_id=wave.id)
    unfinished = [
        order.order_no
        for order in orders
        if order.state not in ("shipped", "cancelled", "closed")
    ]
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
    count = session.scalar(select(func.count()).select_from(WarehouseTask)) or 0
    while True:
        candidate = f"{prefix}-{count + 1:06d}"
        if (
            session.scalar(
                select(WarehouseTask).where(WarehouseTask.task_no == candidate)
            )
            is None
        ):
            return candidate
        count += 1


def page(session, scope, data):
    """Bound the page to authorised owners before filtering, counting or loading details."""
    from factoryflow.domain.masterdata import Owner, Zone
    from factoryflow.security import ScopeViolation

    wh = data["warehouse_id"]
    scope.assert_warehouse(wh)
    scope.assert_owner(data.get("owner_id"))
    stmt = select(Wave, Owner.code).join(Owner).where(Wave.warehouse_id == wh)
    if not scope.is_global:
        stmt = stmt.where(Wave.owner_id.in_(scope.owner_ids))
    if "owner_id" in data:
        stmt = stmt.where(Wave.owner_id == data["owner_id"])
    if "wave_id" in data:
        stmt = stmt.where(Wave.id == data["wave_id"])
    if "search" in data:
        stmt = stmt.where(Wave.wave_no.icontains(data["search"], autoescape=True))
    if data.get("open_only"):
        stmt = stmt.where(Wave.state.not_in(("completed", "cancelled")))
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = []
    for wave, owner in session.execute(
        stmt.order_by(Wave.id.desc())
        .limit(data.get("limit", 20))
        .offset(data.get("offset", 0))
    ):
        row = {
            "id": wave.id,
            "wave_no": wave.wave_no,
            "owner_id": wave.owner_id,
            "owner": owner,
            "state": wave.state,
        }
        if "wave_id" in data:
            history = membership_history(session, wave_id=wave.id)
            for member in history:
                order = session.get(OutboundOrder, member["order_id"])
                if not order or (order.warehouse_id, order.owner_id) != (
                    wh,
                    wave.owner_id,
                ):
                    raise ScopeViolation()
                member.update(order_no=order.order_no, state=order.state)
            zones = zone_tasks(session, wave_id=wave.id)
            for task in zones:
                location = session.get(Location, task["from_location_id"])
                if not location or location.warehouse_id != wh:
                    raise ScopeViolation()
                zone = session.get(Zone, location.zone_id) if location.zone_id else None
                task.update(zone=zone.code if zone else None, location=location.code)
            row.update(
                members=history,
                progress=progress(session, wave_id=wave.id),
                zones=zones,
            )
        rows.append(row)
    if "wave_id" in data and not rows:
        raise ScopeViolation()
    return {"rows": rows, "total": total}
