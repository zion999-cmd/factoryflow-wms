"""以任务和实际事件还原生产批次进度，不存第二套余额。"""
from collections import defaultdict
from decimal import Decimal as D

from sqlalchemy import func, select

from factoryflow.domain.production import ProductionEvent as Event
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError


def issued(session, line):
    return session.scalar(select(func.coalesce(func.sum(Event.issued_qty), 0)).where(Event.line_id == line.id))


def batches(session, *, group_ids=None, line_ids=None):
    query = select(Event).order_by(Event.id)
    if group_ids is not None:
        query = query.where(Event.group_id.in_(group_ids))
    if line_ids is not None:
        query = query.where(Event.line_id.in_(line_ids))
    result = defaultdict(list)
    for event in session.scalars(query):
        result[event.task_id].append(event)
    return result


def progress(events):
    state = "prepare"
    remaining = events[0].qty
    for event in events[1:]:
        if event.action == "withdraw":
            return "withdraw", D(0)
        if event.action in ("consume", "return"):
            remaining -= event.qty
        else:
            state = event.action
    return (state if remaining else "done"), remaining


def protects(events):
    state, remaining = progress(events)
    # MES 已接管，后续仅回传消耗，无本仓占用。
    if state == "handover" and any(e.issued_qty for e in events if e.action == "handover"):
        return D(0)
    return remaining


def in_use(session, group_ids):
    return any(protects(events) for events in batches(session, group_ids=group_ids).values())


def unplanned(session, piece):
    free = piece.remaining
    for task_id, events in batches(session, group_ids=[piece.group_id]).items():
        held = protects(events)
        if held:
            task = session.get(WarehouseTask, task_id)
            line, = task.lines
            location = line.from_location_id if task.state != "posted" else line.actual_to_location_id
            if piece.location_id == location and piece.identity_id == line.identity_id:
                free -= held
    if free < 0:
        raise ConflictError("备料任务与工单占用不符，请先核对实物。")
    return free


def stop_exists(order_id):
    from factoryflow.domain.production import ProductionDisposition as Decision
    return select(Decision.id).where(Decision.order_id == order_id, Decision.action == "stop").exists()


def stopped(session, order_id):
    return session.scalar(select(stop_exists(order_id)))
