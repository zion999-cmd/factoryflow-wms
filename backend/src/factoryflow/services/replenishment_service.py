"""Standard replenishment and put-back between storage and pick faces (P0005.4 §3.4).

The rule is a level: a pickface must not fall below `min_level` and is topped up towards
`target_level`. What makes this safe is what it *does not* do:

* it never uses reserved, frozen or in-transit stock as if it were free;
* it counts replenishments already booked or in progress, so running the evaluation twice
  does not book the same movement twice;
* it never overfills a pickface: the legally movable quantity is capped by the target level,
  the source's free stock and the destination's remaining physical capacity;
* a suggestion changes nothing; the task books work; only confirmation moves stock, through
  the existing conserving move.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import ReplenishmentRule, StrategyRun
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.errors import EquipmentError
from factoryflow.services import hu_service, resource_service

D = Decimal
RUN_CODE = "replenishment"
LIVE_TASK_KINDS = ("replenish",)
OPEN_STATES = ("created", "assigned", "in_progress", "paused", "exception", "confirmed")


# ------------------------------------------------------------------- rules
def create_rule(session: Session, *, warehouse_id: int, owner_id: int, product_id: int,
                to_location_id: int, min_level: Decimal | str,
                target_level: Decimal | str, uom: str,
                from_location_id: int | None = None,
                safety_stock: Decimal | str | None = None,
                batch_qty: Decimal | str | None = None) -> ReplenishmentRule:
    for location_id in (to_location_id, from_location_id):
        if location_id is None:
            continue
        location = session.get(Location, location_id)
        if location is None or location.warehouse_id != warehouse_id:
            raise ValidationError(f"location {location_id} is not in warehouse {warehouse_id}")
    minimum = D(str(min_level))
    target = D(str(target_level))
    if minimum < 0 or target <= minimum:
        raise ValidationError("target level must be above the minimum, both non-negative")
    if session.scalar(select(ReplenishmentRule).where(
            ReplenishmentRule.warehouse_id == warehouse_id,
            ReplenishmentRule.owner_id == owner_id,
            ReplenishmentRule.product_id == product_id,
            ReplenishmentRule.to_location_id == to_location_id)):
        raise ConflictError("a replenishment rule already exists for that target")
    rule = ReplenishmentRule(
        warehouse_id=warehouse_id, owner_id=owner_id, product_id=product_id,
        from_location_id=from_location_id, to_location_id=to_location_id,
        min_level=minimum, target_level=target,
        safety_stock=D(str(safety_stock or 0)),
        batch_qty=None if batch_qty is None else D(str(batch_qty)), uom=uom,
    )
    session.add(rule)
    session.flush()
    return rule


def set_rule_enabled(session: Session, *, rule_id: int, enabled: bool) -> ReplenishmentRule:
    rule = session.get(ReplenishmentRule, rule_id)
    if rule is None:
        raise ValidationError(f"unknown replenishment rule {rule_id}")
    rule.enabled = enabled
    session.flush()
    return rule


def _free_at(session: Session, *, location_id: int, product_id: int,
             owner_id: int) -> tuple[Decimal, Decimal]:
    """(present, free) quantity in one location for one product/owner.

    `present` is what is physically there; `free` subtracts reservations and holds, because
    stock promised to another order is not available for replenishment.
    """
    rows = session.execute(
        select(StockBalance.on_hand, StockBalance.reserved, StockBalance.held)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == location_id,
               InventoryIdentity.product_id == product_id,
               InventoryIdentity.owner_id == owner_id,
               StockBalance.on_hand > 0)
    ).all()
    present = sum((D(on_hand) for on_hand, _r, _h in rows), D(0))
    free = sum((max(D(0), D(on_hand) - D(reserved) - D(held))
                for on_hand, reserved, held in rows), D(0))
    return present, free


def _booked(session: Session, *, rule: ReplenishmentRule) -> Decimal:
    """Quantity already booked by open replenishment tasks for this rule's target."""
    rows = session.execute(
        select(TaskLine.qty).join(WarehouseTask, WarehouseTask.id == TaskLine.task_id)
        .where(WarehouseTask.kind.in_(LIVE_TASK_KINDS),
               WarehouseTask.state.in_(OPEN_STATES),
               TaskLine.product_id == rule.product_id,
               TaskLine.suggested_location_id == rule.to_location_id)
    ).all()
    return sum((D(qty) for (qty,) in rows), D(0))


def evaluate(session: Session, *, rule: ReplenishmentRule,
             source: str = "manual", actor: str = "system") -> dict[str, Any]:
    """What (if anything) should move. Pure read - no task, no stock."""
    present, free_pick = _free_at(session, location_id=rule.to_location_id,
                                  product_id=rule.product_id,
                                  owner_id=rule.owner_id)
    booked = _booked(session, rule=rule)
    deficit = D(rule.target_level) - present
    ready = deficit - booked
    result: dict[str, Any] = {
        "rule_id": rule.id, "product_id": rule.product_id,
        "to_location_id": rule.to_location_id,
        "present": str(present), "free": str(free_pick),
        "booked": str(booked), "min_level": str(rule.min_level),
        "target_level": str(rule.target_level),
        "triggered": present < D(rule.min_level),
        "suggested_qty": "0", "source_location_id": None,
        "reasons": [], "run": None,
    }
    if not rule.enabled:
        result["reasons"].append("rule_disabled")
    elif not result["triggered"]:
        result["reasons"].append("above_min_level")
    else:
        want = min(ready, D(rule.target_level) - present)
        if want <= 0:
            result["reasons"].append("already_covered_by_open_tasks")
        else:
            source_id, movable, source_reason = _source(session, rule=rule, want=want)
            if source_id is None:
                result["reasons"].append(source_reason)
            else:
                remaining = resource_service.location_occupancy(
                    session, session.get(Location, rule.to_location_id))["remaining"]
                room = None
                if remaining.get("quantity") is not None:
                    room = D(remaining["quantity"])
                if room is not None and room <= 0:
                    result["reasons"].append("target_location_full")
                else:
                    qty = movable if room is None else min(movable, room)
                    if rule.batch_qty:
                        batch = D(rule.batch_qty)
                        steps = int(qty / batch)
                        qty = batch * steps if steps else D(0)
                    if qty <= 0:
                        result["reasons"].append("no_legal_quantity")
                    else:
                        result["suggested_qty"] = str(qty)
                        result["source_location_id"] = source_id
    run = StrategyRun(code=RUN_CODE, warehouse_id=rule.warehouse_id,
                      owner_id=rule.owner_id, params={"rule_id": rule.id},
                      result={k: result[k] for k in ("triggered", "suggested_qty",
                                                     "present", "booked", "reasons")},
                      source=source, actor=actor)
    session.add(run)
    session.flush()
    result["run"] = {"id": run.id, "code": run.code, "source": source}
    return result


def _source(session: Session, *, rule: ReplenishmentRule,
            want: Decimal) -> tuple[int | None, Decimal, str]:
    """The legal source location and how much may move out of it."""
    if rule.from_location_id is not None:
        candidates = [session.get(Location, rule.from_location_id)]
    else:
        from factoryflow.domain.models import Location as _Location

        candidates = session.scalars(select(_Location).where(
            _Location.warehouse_id == rule.warehouse_id,
            _Location.active.is_(True),
            _Location.id != rule.to_location_id,
            _Location.kind != "staging",
            _Location.storage_mode != "fixed",
        ).order_by(_Location.pick_sequence, _Location.code)).all()
    for location in candidates:
        if location is None:
            continue
        _present, free = _free_at(session, location_id=location.id,
                                  product_id=rule.product_id, owner_id=rule.owner_id)
        if free <= 0:
            continue
        # The source must be able to hand the stock over: nothing reserved or frozen.
        return location.id, min(free, want), "ok"
    return None, D(0), "no_free_source_stock"


def create_task(session: Session, *, rule: ReplenishmentRule, qty: Decimal | str,
                to_location_id: int | None = None, actor: str = "system",
                reason: str | None = None) -> WarehouseTask:
    """Book the movement. Nothing moves until the task is confirmed."""
    quantity = D(str(qty))
    if quantity <= 0:
        raise ValidationError("a replenishment quantity must be positive")
    target_id = to_location_id or rule.to_location_id
    verdict = evaluate(session, rule=rule, source="task-create", actor=actor)
    if D(verdict["suggested_qty"]) <= 0:
        raise ConflictError(
            f"nothing to replenish now: {', '.join(verdict['reasons']) or 'no deficit'}"
        )
    if quantity > D(verdict["suggested_qty"]):
        raise ConflictError(
            f"requested {quantity} but only {verdict['suggested_qty']} is legal now"
        )
    source_id = verdict["source_location_id"]
    identity = _free_identity(session, location_id=source_id,
                              product_id=rule.product_id, owner_id=rule.owner_id,
                              qty=quantity)
    task = WarehouseTask(
        task_no=_task_no(session, "RPL"), kind="replenish", state="created",
        warehouse_id=rule.warehouse_id, source_type="replenishment_rule",
        source_id=str(rule.id), note=reason,
        params={"rule_id": rule.id, "product_id": rule.product_id,
                "from_location_id": source_id, "to_location_id": target_id,
                "qty": str(quantity), "identity_id": identity.id,
                "hu_id": identity.hu_id},
    )
    session.add(task)
    session.flush()
    session.add(TaskLine(
        task_id=task.id, line_no=1, product_id=rule.product_id,
        identity_id=identity.id, hu_id=identity.hu_id, qty=quantity, uom=rule.uom,
        from_location_id=source_id, suggested_location_id=target_id, state="pending",
        confirmed_qty=D(0), posted_qty=D(0),
    ))
    session.flush()
    return task


def _free_identity(session: Session, *, location_id: int, product_id: int,
                   owner_id: int, qty: Decimal) -> InventoryIdentity:
    rows = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == location_id,
               InventoryIdentity.product_id == product_id,
               InventoryIdentity.owner_id == owner_id,
               StockBalance.on_hand > 0)
    ).all()
    best = None
    best_free = D(0)
    for balance, identity in rows:
        free = D(balance.on_hand) - D(balance.reserved) - D(balance.held)
        if free >= qty and free > best_free:
            best, best_free = identity, free
    if best is None:
        raise ConflictError(
            "no single free balance can cover the replenishment without touching "
            "reserved or frozen stock"
        )
    return best


def confirm_task(session: Session, *, task_id: int,
                 actor: str = "system") -> dict[str, Any]:
    """Execute the movement through the existing conserving move."""
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "replenish":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task")
    if task.state in ("posted", "confirmed", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    params = task.params or {}
    line = session.scalar(select(TaskLine).where(TaskLine.task_id == task.id))
    if line is None:
        raise ValidationError(f"task {task.task_no} has no line")
    identity = session.get(InventoryIdentity, line.identity_id)
    if identity is None:
        raise ConflictError("the planned stock no longer exists")
    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == line.from_location_id))
    qty = D(line.qty)
    if balance is None or D(balance.on_hand) - D(balance.reserved) - D(balance.held) < qty:
        raise ConflictError(
            "the planned quantity is reserved or gone; evaluate the rule again"
        )
    target = session.get(Location, int(params["to_location_id"]))
    if target is None:
        raise ValidationError("the target location no longer exists")

    task_service.start_task(session, task_id=task.id, actor=actor)
    _move_stock(session, task=task, line=line, identity=identity, target=target,
                qty=qty, actor=actor)
    task.confirmed_at = task.confirmed_at or _now()
    line.state = "posted"
    line.confirmed_qty = line.posted_qty = qty
    task.state = "posted"
    task.posted_at = _now()
    session.flush()
    present, _free = _free_at(session, location_id=target.id,
                              product_id=identity.product_id,
                              owner_id=identity.owner_id)
    return {"task_id": task.id, "task_no": task.task_no, "state": task.state,
            "moved": str(qty), "target_present": str(present)}


def _move_stock(session: Session, *, task: WarehouseTask, line: TaskLine,
                identity: InventoryIdentity, target: Location, qty: Decimal,
                actor: str) -> None:
    """Conserving movement through the existing posting path.

    A whole pallet moves as a pallet (`hu_service.move` keeps its position with it); a partial
    quantity breaks the pallet, so the picked pieces become loose stock in the pickface - which
    is what physically happens when a pallet is opened.
    """
    from factoryflow.domain.posting import move as posting_move

    if identity.hu_id is not None:
        hu = session.get(__import__("factoryflow.domain.hu",
                                    fromlist=["HandlingUnit"]).HandlingUnit,
                         identity.hu_id)
        whole = hu_service.content_total(session, hu, include_nested=True) == qty
        if whole:
            hu_service.move(session, hu=hu, to_location_id=target.id,
                            command_ref=f"replenish:{task.task_no}", actor=actor,
                            reason=f"replenishment {task.task_no}")
            return
    posting_move(
        session, command_ref=f"replenish:{task.task_no}",
        from_location_id=line.from_location_id, to_location_id=target.id,
        product_id=identity.product_id, qty=qty, uom=line.uom,
        identity_id=identity.id, owner_id=identity.owner_id,
        quality_status=identity.quality_status, actor=actor,
        note=f"replenishment {task.task_no}", hu_id=None,
    )


def cancel_task(session: Session, *, task_id: int, reason: str | None = None,
                actor: str = "system") -> WarehouseTask:
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "replenish":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task")
    if task.state in ("posted", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    task_service.cancel_task(session, task_id=task.id, reason=reason or "cancelled",
                             actor=actor)
    return task


def return_to_reserve(session: Session, *, rule: ReplenishmentRule,
                      qty: Decimal | str, actor: str = "system",
                      reason: str | None = None) -> WarehouseTask:
    """Move excess pickface stock back to a reserve location (standard put-back)."""
    quantity = D(str(qty))
    if quantity <= 0:
        raise ValidationError("a put-back quantity must be positive")
    if rule.from_location_id is None:
        raise ValidationError("the rule has no reserve location to return stock to")
    _present, free = _free_at(session, location_id=rule.to_location_id,
                              product_id=rule.product_id, owner_id=rule.owner_id)
    if quantity > free:
        raise ConflictError(
            f"only {free} is free at the pickface; reserved stock cannot be moved back"
        )
    identity = _free_identity(session, location_id=rule.to_location_id,
                              product_id=rule.product_id, owner_id=rule.owner_id,
                              qty=quantity)
    task = WarehouseTask(
        task_no=_task_no(session, "RTN"), kind="relocation", state="created",
        warehouse_id=rule.warehouse_id, source_type="replenishment_rule",
        source_id=str(rule.id), note=reason or "put-back",
        params={"rule_id": rule.id, "product_id": rule.product_id,
                "from_location_id": rule.to_location_id,
                "to_location_id": rule.from_location_id,
                "qty": str(quantity), "identity_id": identity.id,
                "direction": "put_back"},
    )
    session.add(task)
    session.flush()
    session.add(TaskLine(
        task_id=task.id, line_no=1, product_id=rule.product_id,
        identity_id=identity.id, hu_id=identity.hu_id, qty=quantity, uom=rule.uom,
        from_location_id=rule.to_location_id,
        suggested_location_id=rule.from_location_id, state="pending",
        confirmed_qty=D(0), posted_qty=D(0),
    ))
    session.flush()
    return task


def _task_no(session: Session, prefix: str) -> str:
    count = session.scalar(select(func.count()).select_from(WarehouseTask)) or 0
    while True:
        candidate = f"{prefix}-{count + 1:06d}"
        if session.scalar(select(WarehouseTask).where(
                WarehouseTask.task_no == candidate)) is None:
            return candidate
        count += 1


def _now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
