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
        existing = session.scalar(select(WaveOrder).where(WaveOrder.order_id == order.id))
        if existing is not None:
            if existing.wave_id == wave.id:
                added.append(order.id)
                continue
            other = session.get(Wave, existing.wave_id)
            if other is not None and other.state not in ("cancelled", "completed"):
                raise ConflictError(
                    f"order {order.id} already belongs to live wave {other.wave_no}"
                )
            session.delete(existing)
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
                                                 WaveOrder.order_id == order_id))
    if row is None:
        raise ValidationError("that order is not part of this wave")
    session.delete(row)
    session.flush()
    return wave


def orders_of(session: Session, *, wave_id: int) -> list[OutboundOrder]:
    rows = session.execute(
        select(OutboundOrder).join(WaveOrder, WaveOrder.order_id == OutboundOrder.id)
        .where(WaveOrder.wave_id == wave_id).order_by(OutboundOrder.id)
    ).scalars().all()
    return list(rows)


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
                command_ref=f"wave:{wave.wave_no}:{order.id}:alloc", actor=actor)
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
        results.append({"order_id": order.id, "task_id": task.id,
                        "task_no": task.task_no, "state": order.state})
    wave.state = "released"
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


def progress(session: Session, *, wave_id: int) -> dict[str, Any]:
    wave = _wave(session, wave_id)
    orders = orders_of(session, wave_id=wave.id)
    states: dict[str, int] = {}
    for order in orders:
        states[order.state] = states.get(order.state, 0) + 1
    return {"wave_no": wave.wave_no, "state": wave.state, "orders": len(orders),
            "order_states": states}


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
    cancelled_tasks = []
    for order in orders_of(session, wave_id=wave.id):
        tasks = session.scalars(select(WarehouseTask).where(
            WarehouseTask.kind == "pick",
            WarehouseTask.source_type == "outbound_order",
            WarehouseTask.source_id == str(order.id))).all()
        for task in tasks:
            if task.state in ("posted", "closed", "cancelled"):
                continue
            task_service.cancel_task(
                session, task_id=task.id,
                reason=reason or f"wave {wave.wave_no} cancelled", actor=actor)
            cancelled_tasks.append(task.task_no)
    wave.state = "cancelled"
    wave.closed_at = _now()
    session.flush()
    return {"wave_no": wave.wave_no, "state": wave.state,
            "cancelled_tasks": cancelled_tasks}


def close(session: Session, *, wave_id: int, actor: str = "system") -> Wave:
    wave = _wave(session, wave_id)
    if wave.state != "released":
        raise ConflictError(f"wave {wave.wave_no} is {wave.state}; only a released wave closes")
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
