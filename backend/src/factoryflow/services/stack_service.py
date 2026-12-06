"""Physical stacking and reachability (P0005.3 §3.4–§3.5).

Stacking is *not* HU nesting: a stack is a set of positions at one location, and an HU stands
in exactly one position. This module owns three facts:

* who stands where (`StackPosition.occupied_by_hu_id`),
* whether a given HU can be taken out right now (reachability + blockers),
* what has to move first (a `removal` warehouse task, executed through the existing conserving
  move).

Nothing here invents stock movement: placing/releasing only records physical occupancy, and a
removal task only moves an HU through `hu_service.move` when it is confirmed.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import StackPosition, StorageStack
from factoryflow.domain.models import Location
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.errors import EquipmentError
from factoryflow.services import hu_service, resource_service

D = Decimal
DIRECT = "DIRECT"
BLOCKED_BY_ABOVE = "BLOCKED_BY_ABOVE"
BLOCKED_BY_FRONT = "BLOCKED_BY_FRONT"
SHUTTLE_REQUIRED = "SHUTTLE_REQUIRED"


# ------------------------------------------------------------------ configure
def create_stack(session: Session, *, location_id: int, code: str, max_layers: int = 2,
                 max_total_weight: Decimal | str | None = None,
                 allowed_hu_types: list[str] | None = None) -> StorageStack:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if max_layers < 1:
        raise ValidationError("a stack needs at least one layer")
    if max_layers > 1 and max_total_weight is None:
        # Two layers mean something stands on something: the physical bound must be stated
        # rather than discovered during the first pick.
        raise ValidationError(
            "a multi-layer stack needs its total weight limit; a load cannot be presumed "
            "light enough"
        )
    if session.scalar(select(StorageStack).where(
            StorageStack.location_id == location_id, StorageStack.code == code)):
        raise ConflictError(f"stack {code!r} already exists at location {location.code}")
    stack = StorageStack(
        location_id=location_id, code=code, max_layers=max_layers,
        max_total_weight=None if max_total_weight is None else D(str(max_total_weight)),
        allowed_hu_types=None if allowed_hu_types is None else list(allowed_hu_types),
    )
    session.add(stack)
    session.flush()
    for layer in range(1, max_layers + 1):
        session.add(StackPosition(stack_id=stack.id, layer_no=layer, position_no=1,
                                  weight_limit=None, accessibility=DIRECT))
    session.flush()
    return stack


def set_position(session: Session, *, stack_id: int, layer_no: int, position_no: int = 1,
                 weight_limit: Decimal | str | None = None) -> StackPosition:
    stack = _stack(session, stack_id)
    if layer_no < 1 or layer_no > stack.max_layers:
        raise ValidationError(
            f"stack {stack.code} has {stack.max_layers} layers; {layer_no} does not exist"
        )
    row = session.scalar(select(StackPosition).where(
        StackPosition.stack_id == stack.id, StackPosition.layer_no == layer_no,
        StackPosition.position_no == position_no))
    limit = None if weight_limit is None else D(str(weight_limit))
    if limit is not None and limit <= 0:
        raise ValidationError("a layer weight limit must be positive")
    if row is None:
        row = StackPosition(stack_id=stack.id, layer_no=layer_no,
                            position_no=position_no, weight_limit=limit)
        session.add(row)
    else:
        row.weight_limit = limit
    session.flush()
    return row


# -------------------------------------------------------------------- occupy
def place(session: Session, *, hu: HandlingUnit, location_id: int, layer_no: int,
          position_no: int = 1) -> StackPosition:
    """Record that this HU physically stands in that stack position."""
    stack = resource_service.stack_of(session, location_id=location_id)
    if stack is None:
        raise ValidationError("that location has no active stack configuration")
    # Physical facts must agree with stock facts: an HU carrying goods cannot be recorded
    # at a location it was not actually moved to.
    if hu.location_id != location_id:
        raise ValidationError(
            f"HU {hu.code} is at another location; move it first, then place it"
        )
    if hu.location_id is None and hu_service.content_total(session, hu,
                                                          include_nested=True) > 0:
        raise ValidationError(
            f"HU {hu.code} carries stock but has no location; move it before placing"
        )
    if stack.allowed_hu_types and (hu.hu_type_code or hu.hu_type) not in set(
            stack.allowed_hu_types):
        raise EquipmentError(
            f"stack {stack.code} does not accept HU type {hu.hu_type_code or hu.hu_type}"
        )
    position = session.scalar(select(StackPosition).where(
        StackPosition.stack_id == stack.id, StackPosition.layer_no == layer_no,
        StackPosition.position_no == position_no).with_for_update())
    if position is None or not position.active:
        raise ValidationError(
            f"stack {stack.code} has no position at layer {layer_no}/{position_no}"
        )
    if position.occupied_by_hu_id not in (None, hu.id):
        raise ConflictError(
            f"position {layer_no}/{position_no} of stack {stack.code} is occupied"
        )
    other = session.scalar(select(StackPosition).where(
        StackPosition.stack_id == stack.id, StackPosition.occupied_by_hu_id == hu.id,
        StackPosition.id != position.id))
    if other is not None:
        # One independent HU, one physical position - never two at once.
        raise ConflictError(f"HU {hu.code} already occupies another stack position")
    if layer_no > 1:
        below = session.scalar(select(StackPosition).where(
            StackPosition.stack_id == stack.id,
            StackPosition.layer_no == layer_no - 1,
            StackPosition.position_no == position_no))
        if below is None or below.occupied_by_hu_id is None:
            raise EquipmentError(
                f"layer {layer_no} cannot be filled while layer {layer_no - 1} is empty "
                "(no floating stacks)"
            )
    if layer_no > 1:
        _assert_lower_layer_bears(session, stack=stack, layer_no=layer_no,
                                  position_no=position_no, incoming=hu)
    physical = resource_service.hu_physical(session, hu)
    if position.weight_limit is not None:
        if not physical["weight_known"]:
            raise EquipmentError(
                f"weight of HU {hu.code} is unknown; layer {layer_no} has a limit"
            )
        if D(physical["gross_weight_kg"]) > D(position.weight_limit):
            raise EquipmentError(
                f"HU {hu.code} weighs {physical['gross_weight_kg']}kg; layer {layer_no} "
                f"allows {position.weight_limit}kg"
            )
    if stack.max_total_weight is not None:
        current = stack_weight(session, stack=stack, exclude_hu_id=hu.id)
        if not physical["weight_known"]:
            raise EquipmentError(
                f"weight of HU {hu.code} is unknown; stack {stack.code} has a total limit"
            )
        if current + D(physical["gross_weight_kg"]) > D(stack.max_total_weight):
            raise EquipmentError(
                f"stack {stack.code} allows {stack.max_total_weight}kg in total"
            )
    position.occupied_by_hu_id = hu.id
    session.flush()
    assert_bearing_chain(session, stack=stack, position_no=position_no)
    _refresh_accessibility(session, stack=stack)
    return position


def _bearing_limit(session: Session, hu: HandlingUnit) -> Decimal | None:
    """The container's declared bearing capacity - nothing else stands in for it.

    A stack's total limit is not a bearing rating of the container in the middle, and a
    layer's floor limit says nothing about what the pallet underneath can take.
    """
    hu_type = session.scalar(select(HuType).where(
        HuType.code == (hu.hu_type_code or hu.hu_type)))
    if hu_type is not None and hu_type.max_bearing_weight_kg is not None:
        return D(hu_type.max_bearing_weight_kg)
    carrier = (session.get(__import__("factoryflow.domain.hu", fromlist=["Carrier"]).Carrier,
                           hu.carrier_id) if hu.carrier_id else None)
    if carrier is not None and carrier.max_bearing_weight_kg is not None:
        return D(carrier.max_bearing_weight_kg)
    return None


def assert_bearing_chain(session: Session, *, stack: StorageStack, position_no: int,
                         incoming: HandlingUnit | None = None,
                         incoming_layer: int | None = None) -> None:
    """Every lower container must be able to carry *all* the load standing above it.

    The check is cumulative for each column: a three-layer stack puts the weight of layer 3
    on layer 2 *and* on layer 1, so each of them is verified against the whole load above.
    """
    column = {row.layer_no: row for row in session.scalars(
        select(StackPosition).where(StackPosition.stack_id == stack.id,
                                    StackPosition.position_no == position_no)).all()}
    loads: dict[int, Decimal] = {}
    for layer, row in column.items():
        if layer == incoming_layer and incoming is not None:
            physical = resource_service.hu_physical(session, incoming)
            if not physical["weight_known"]:
                raise EquipmentError(
                    f"weight of HU {incoming.code} is unknown; the stack has bearing limits"
                )
            loads[layer] = D(physical["gross_weight_kg"])
            continue
        if row.occupied_by_hu_id is None:
            continue
        occupant = session.get(HandlingUnit, row.occupied_by_hu_id)
        if occupant is None:
            continue
        physical = resource_service.hu_physical(session, occupant)
        if not physical["weight_known"]:
            raise EquipmentError(
                f"weight of HU {occupant.code} is unknown; the stack has bearing limits"
            )
        loads[layer] = D(physical["gross_weight_kg"])
    for layer in sorted(loads):
        above = sum((weight for other, weight in loads.items() if other > layer), D(0))
        if above == 0:
            continue
        row = column.get(layer)
        if row is None or row.occupied_by_hu_id is None:
            continue
        bearer = session.get(HandlingUnit, row.occupied_by_hu_id)
        limit = _bearing_limit(session, bearer) if bearer is not None else None
        if limit is None:
            raise EquipmentError(
                f"HU {bearer.code if bearer else layer} does not state a bearing limit; "
                f"it cannot carry {above}kg"
            )
        if above > limit:
            raise EquipmentError(
                f"HU {bearer.code} can bear {limit}kg but {above}kg stands above it"
            )


def _assert_lower_layer_bears(session: Session, *, stack: StorageStack, layer_no: int,
                              position_no: int, incoming: HandlingUnit) -> None:
    assert_bearing_chain(session, stack=stack, position_no=position_no,
                         incoming=incoming, incoming_layer=layer_no)


def _first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None


def release(session: Session, *, hu: HandlingUnit) -> StackPosition | None:
    """The HU left its position (move/ship). Occupancy is a physical fact, not stock."""
    position = session.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == hu.id))
    if position is None:
        return None
    stack = session.get(StorageStack, position.stack_id)
    position.occupied_by_hu_id = None
    session.flush()
    if stack is not None:
        _refresh_accessibility(session, stack=stack)
    return position


def stack_weight(session: Session, *, stack: StorageStack,
                 exclude_hu_id: int | None = None) -> Decimal:
    total = D(0)
    for position in session.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack.id)).all():
        if position.occupied_by_hu_id is None or position.occupied_by_hu_id == exclude_hu_id:
            continue
        hu = session.get(HandlingUnit, position.occupied_by_hu_id)
        if hu is None:
            continue
        physical = resource_service.hu_physical(session, hu)
        if not physical["weight_known"]:
            raise EquipmentError(
                f"weight of HU {hu.code} in stack {stack.code} is unknown; "
                "the stack has a total limit"
            )
        total += D(physical["gross_weight_kg"])
    return total


def positions(session: Session, *, stack_id: int) -> list[dict[str, Any]]:
    rows = session.scalars(select(StackPosition).where(
        StackPosition.stack_id == stack_id).order_by(StackPosition.layer_no,
                                                    StackPosition.position_no)).all()
    return [{"id": row.id, "layer_no": row.layer_no, "position_no": row.position_no,
             "occupied_by_hu_id": row.occupied_by_hu_id,
             "weight_limit": None if row.weight_limit is None else str(row.weight_limit),
             "accessibility": row.accessibility, "active": row.active} for row in rows]


# -------------------------------------------------------------- reachability
def reachability(session: Session, hu: HandlingUnit) -> dict[str, Any]:
    """Can this HU be taken out right now, and if not, what is in the way?"""
    position = session.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == hu.id))
    if position is None:
        location = session.get(Location, hu.location_id) if hu.location_id else None
        if location is not None and (location.access or "ground") == "shuttle":
            return {"state": SHUTTLE_REQUIRED, "blockers": [], "stack_id": None,
                    "layer_no": None, "position_no": None,
                    "reason": "device-based storage: movement is not proven by the system"}
        return {"state": DIRECT, "blockers": [], "stack_id": None, "layer_no": None,
                "position_no": None, "reason": None}
    stack = session.get(StorageStack, position.stack_id)
    above = session.scalars(select(StackPosition).where(
        StackPosition.stack_id == position.stack_id,
        StackPosition.layer_no > position.layer_no,
        StackPosition.occupied_by_hu_id.is_not(None)).order_by(
            StackPosition.layer_no)).all()
    front = session.scalars(select(StackPosition).where(
        StackPosition.stack_id == position.stack_id,
        StackPosition.layer_no == position.layer_no,
        StackPosition.position_no < position.position_no,
        StackPosition.occupied_by_hu_id.is_not(None))).all()
    blockers = [row.occupied_by_hu_id for row in [*above, *front]]
    if above:
        state = BLOCKED_BY_ABOVE
    elif front:
        state = BLOCKED_BY_FRONT
    else:
        state = DIRECT
    return {
        "state": state,
        "blockers": blockers,
        "blocker_codes": [session.get(HandlingUnit, hu_id).code for hu_id in blockers
                          if session.get(HandlingUnit, hu_id) is not None],
        "stack_id": stack.id if stack else None,
        "stack_code": stack.code if stack else None,
        "layer_no": position.layer_no,
        "position_no": position.position_no,
        "reason": None if state == DIRECT else "a load stands in the way",
    }


def assert_reachable(session: Session, hu: HandlingUnit) -> dict[str, Any]:
    verdict = reachability(session, hu)
    if verdict["state"] == DIRECT:
        return verdict
    raise EquipmentError(
        f"HU {hu.code} is not directly reachable ({verdict['state']}); "
        f"move {', '.join(verdict.get('blocker_codes') or ['the blocking load'])} first"
    )


# ------------------------------------------------------ removal tasks (§3.5)
def create_removal_task(session: Session, *, hu: HandlingUnit, to_location_id: int,
                        actor: str = "system", reason: str | None = None) -> WarehouseTask:
    """Book the move that unblocks something. No stock changes here."""
    target = session.get(Location, to_location_id)
    if target is None:
        raise ValidationError(f"unknown location {to_location_id}")
    if hu.location_id is None:
        raise ValidationError(f"HU {hu.code} has no location")
    verdict = resource_service.evaluate(session, location=target, hu=hu)
    if not verdict["allowed"]:
        raise EquipmentError(
            f"temporary location {target.code} refuses the load: "
            f"{', '.join(verdict['reasons'])}"
        )
    if target.id == hu.location_id:
        raise ValidationError("a removal task must move the HU somewhere else")
    contents = hu_service.contents(session, hu, include_nested=True)
    task = WarehouseTask(
        task_no=_task_no(session, "RMV"), kind="removal", state="created",
        warehouse_id=target.warehouse_id, source_type="handling_unit",
        source_id=str(hu.id), note=reason,
        params={"hu_code": hu.code, "to_location_id": target.id,
                "from_location_id": hu.location_id,
                "planned": [{"identity_id": int(item["identity_id"]),
                             "qty": str(item["qty"])} for item in contents]},
    )
    session.add(task)
    session.flush()
    for index, item in enumerate(contents, start=1):
        identity = session.get(__import__(
            "factoryflow.domain.models", fromlist=["InventoryIdentity"]).InventoryIdentity,
            int(item["identity_id"]))
        session.add(TaskLine(
            task_id=task.id, line_no=index, product_id=identity.product_id,
            identity_id=identity.id, hu_id=hu.id, qty=D(item["qty"]),
            uom=item["uom"], from_location_id=hu.location_id,
            suggested_location_id=target.id, state="pending",
            confirmed_qty=D(0), posted_qty=D(0),
        ))
    session.flush()
    return task


def confirm_removal_task(session: Session, *, task_id: int,
                         actor: str = "system") -> dict[str, Any]:
    """Execute the move. The blocking HU really moves; the stack is updated with it."""
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "removal":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task, not a removal")
    if task.state in ("posted", "confirmed", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    params = task.params or {}
    hu = session.get(HandlingUnit, int(task.source_id)) if task.source_id else None
    if hu is None:
        raise ValidationError(f"task {task.task_no} references a missing HU")
    if params.get("hu_code") not in (None, hu.code):
        raise ConflictError("the task's HU no longer matches its plan")
    target_id = params.get("to_location_id")
    if target_id is None:
        raise ValidationError(f"task {task.task_no} has no structured target location")
    planned_from = params.get("from_location_id")
    if planned_from is not None and hu.location_id != int(planned_from):
        raise ConflictError(
            f"HU {hu.code} is no longer where the plan assumed; book the task again"
        )
    planned_contents = {(int(item["identity_id"]), str(item["qty"]))
                        for item in params.get("planned") or []}
    current_contents = {(int(item["identity_id"]), str(item["qty"]))
                        for item in hu_service.contents(session, hu, include_nested=True)}
    if planned_contents and current_contents != planned_contents:
        raise ConflictError(
            f"content of {hu.code} changed since the removal was planned; book it again"
        )
    # The blocker must be reachable *before* anything is touched: moving it is what
    # unblocks the load below, and releasing the position first would hide that check.
    assert_reachable(session, hu)
    verdict = resource_service.evaluate(
        session, location=session.get(Location, int(target_id)), hu=hu)
    if not verdict["allowed"]:
        raise ConflictError(
            f"temporary location refuses the load now: {', '.join(verdict['reasons'])}"
        )

    task_service.start_task(session, task_id=task.id, actor=actor)
    # Release + move + place stay in one transaction: the position never lies about stock.
    hu_service.move(session, hu=hu, to_location_id=int(target_id),
                    command_ref=f"removal:{task.task_no}", actor=actor,
                    reason=f"task {task.task_no}")
    _place_if_stacked(session, hu=hu, location_id=int(target_id))
    task.confirmed_at = task.confirmed_at or _now()
    for line in task.lines:
        line.state = "posted"
        line.confirmed_qty = line.qty
        line.posted_qty = line.qty
    task.state = "posted"
    task.posted_at = _now()
    session.flush()
    return {"task_id": task.id, "task_no": task.task_no, "state": task.state,
            "hu_code": hu.code, "to_location_id": int(target_id),
            "reachability": reachability(session, hu)}


def cancel_removal_task(session: Session, *, task_id: int, reason: str | None = None,
                        actor: str = "system") -> WarehouseTask:
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "removal":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task, not a removal")
    if task.state in ("posted", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    task_service.cancel_task(session, task_id=task.id, reason=reason or "cancelled",
                             actor=actor)
    return task


def plan_removal(session: Session, *, hu: HandlingUnit, actor: str = "system",
                 exclude_location_ids: set[int] | None = None) -> dict[str, Any]:
    """What would unblock this HU: the blockers, and candidate temporary homes.

    A plan is a *recommendation*; it changes nothing until a removal task is created and
    confirmed.
    """
    verdict = reachability(session, hu)
    if verdict["state"] == DIRECT:
        return {"state": DIRECT, "blockers": [], "candidates": [], "task": None}
    if verdict["state"] == SHUTTLE_REQUIRED:
        raise EquipmentError(
            "device-based storage: the system cannot prove the load is reachable"
        )
    blockers = [session.get(HandlingUnit, hu_id) for hu_id in verdict["blockers"]]
    candidates = []
    blocked_here = {blocker.id for blocker in blockers if blocker is not None}
    for blocker in blockers:
        if blocker is None:
            continue
        excluded = set(exclude_location_ids or set()) | {blocker.location_id}
        for candidate in resource_service.legal_candidates(
                session, warehouse_id=blocker.warehouse_id, hu=blocker):
            if candidate["location_id"] in excluded:
                continue
            location = session.get(Location, candidate["location_id"])
            stack = resource_service.stack_of(session, location_id=location.id)
            if stack is not None and not _has_free_position(session, stack):
                continue
            candidates.append({"blocker_code": blocker.code,
                               "hu_id": blocker.id,
                               **candidate})
    return {"state": verdict["state"], "blockers": [b.code for b in blockers if b],
            "candidates": candidates, "task": None,
            "blocked_hu_ids": sorted(blocked_here)}


# -------------------------------------------------------------------- helpers
def _has_free_position(session: Session, stack: StorageStack) -> bool:
    return session.scalar(select(StackPosition).where(
        StackPosition.stack_id == stack.id,
        StackPosition.active.is_(True),
        StackPosition.occupied_by_hu_id.is_(None))) is not None


def free_positions(session: Session, *, stack: StorageStack,
                   for_hu: HandlingUnit) -> list[StackPosition]:
    """Positions this HU could legally take right now (type, floating, bearing, weight)."""
    out: list[StackPosition] = []
    for position in session.scalars(select(StackPosition).where(
            StackPosition.stack_id == stack.id,
            StackPosition.active.is_(True),
            StackPosition.occupied_by_hu_id.is_(None)).order_by(
                StackPosition.layer_no, StackPosition.position_no)).all():
        if stack.allowed_hu_types and (for_hu.hu_type_code or for_hu.hu_type) not in set(
                stack.allowed_hu_types):
            continue
        if position.layer_no > 1:
            below = session.scalar(select(StackPosition).where(
                StackPosition.stack_id == stack.id,
                StackPosition.layer_no == position.layer_no - 1,
                StackPosition.position_no == position.position_no))
            if below is None or below.occupied_by_hu_id is None:
                continue
        out.append(position)
    return out


def place_in_first_free(session: Session, *, hu: HandlingUnit, location_id: int) -> None:
    """Public wrapper used when an HU moves into a stacked location.

    Refuses when no legal position remains - a stacked location that cannot hold the load is
    a refusal, not a silent "moved anyway".
    """
    _place_if_stacked(session, hu=hu, location_id=location_id)


def _place_if_stacked(session: Session, *, hu: HandlingUnit, location_id: int) -> None:
    stack = resource_service.stack_of(session, location_id=location_id)
    if stack is None:
        return
    if session.scalar(select(StackPosition).where(
            StackPosition.stack_id == stack.id,
            StackPosition.occupied_by_hu_id == hu.id)) is not None:
        return  # already standing in this stack
    free = session.scalars(select(StackPosition).where(
        StackPosition.stack_id == stack.id,
        StackPosition.active.is_(True),
        StackPosition.occupied_by_hu_id.is_(None)
    ).order_by(StackPosition.layer_no, StackPosition.position_no)).all()
    for position in free:
        if position.layer_no > 1:
            below = session.scalar(select(StackPosition).where(
                StackPosition.stack_id == stack.id,
                StackPosition.layer_no == position.layer_no - 1,
                StackPosition.position_no == position.position_no))
            if below is None or below.occupied_by_hu_id is None:
                continue
        try:
            place(session, hu=hu, location_id=location_id,
                  layer_no=position.layer_no, position_no=position.position_no)
            return
        except (EquipmentError, ConflictError):
            continue
    raise EquipmentError(
        f"stack {stack.code} at that location has no legal position for {hu.code}"
    )


def _refresh_accessibility(session: Session, *, stack: StorageStack) -> None:
    """Recompute the physical access state of every position in the stack."""
    rows = session.scalars(select(StackPosition).where(
        StackPosition.stack_id == stack.id)).all()
    occupied = [row for row in rows if row.occupied_by_hu_id is not None]
    for row in rows:
        if row.occupied_by_hu_id is None:
            row.accessibility = DIRECT
            continue
        above = [other for other in occupied
                 if other.layer_no > row.layer_no]
        front = [other for other in occupied
                 if other.layer_no == row.layer_no
                 and other.position_no < row.position_no]
        row.accessibility = (BLOCKED_BY_ABOVE if above
                             else BLOCKED_BY_FRONT if front else DIRECT)
    session.flush()


def _stack(session: Session, stack_id: int) -> StorageStack:
    stack = session.get(StorageStack, stack_id)
    if stack is None:
        raise ValidationError(f"unknown stack {stack_id}")
    return stack


def _task_no(session: Session, prefix: str) -> str:
    from sqlalchemy import func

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
