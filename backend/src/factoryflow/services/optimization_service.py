"""Deterministic layout optimisation: findings, suggestions, then real tasks (P0005.4 §3.7).

The analysis is a set of explicit, explainable checks over facts the system has - ABC class,
where stock actually sits, how much of a location is used and what the stated distances are.
It does not optimise mathematically and does not claim a saving it cannot compute.

A plan is a *recommendation*: applying it books real relocation tasks (kind `relocation`), each
of which is confirmed through the existing conserving move. Targets inside one plan are
reserved against each other, so two suggested moves cannot both claim the same free capacity.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.masterdata import StrategyRun
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
from factoryflow.domain.task import TaskLine, WarehouseTask
from factoryflow.services import abc_service, resource_service, space_service

D = Decimal
RUN_CODE = "layout_optimization"


def analyze(session: Session, *, warehouse_id: int, owner_id: int,
            source: str = "manual", actor: str = "system") -> dict[str, Any]:
    """Find layout inefficiencies. Read-only: nothing moves here."""
    findings: list[dict[str, Any]] = []
    locations = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse_id, Location.active.is_(True))).all()
    by_id = {location.id: location for location in locations}

    stock = session.execute(
        select(InventoryIdentity.product_id, StockBalance.location_id,
               func.sum(StockBalance.on_hand))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.owner_id == owner_id, StockBalance.on_hand > 0)
        .group_by(InventoryIdentity.product_id, StockBalance.location_id)
    ).all()

    # 1) a fast mover (class A) sitting in a bulk location, or spread over several.
    per_product: dict[int, list[tuple[int, Decimal]]] = {}
    for product_id, location_id, qty in stock:
        per_product.setdefault(product_id, []).append((location_id, D(qty or 0)))
    for product_id, places in per_product.items():
        klass = abc_service.class_of(session, warehouse_id=warehouse_id,
                                     owner_id=owner_id, product_id=product_id)
        if klass["class"] != "A":
            continue
        bulk = [place for place, _qty in places
                if (by_id.get(place) is not None
                    and by_id[place].kind not in ("pickface",))] 
        if bulk:
            findings.append({
                "kind": "fast_mover_in_bulk", "product_id": product_id,
                "locations": sorted(place for place, _qty in places),
                "explanation": "an A-class product is stored outside a pickface",
                "abc": klass["class"],
            })
        if len(places) > 1:
            findings.append({
                "kind": "scattered_stock", "product_id": product_id,
                "locations": sorted(place for place, _qty in places),
                "explanation": f"stock of an A-class product is split over "
                               f"{len(places)} locations",
                "abc": klass["class"],
            })

    # 2) ABC mismatch: class A in bulk / class C occupying a pickface.
    for product_id, places in per_product.items():
        klass = abc_service.class_of(session, warehouse_id=warehouse_id,
                                     owner_id=owner_id, product_id=product_id)
        for place, _qty in places:
            location = by_id.get(place)
            if location is None:
                continue
            if klass["class"] == "C" and location.kind == "pickface":
                findings.append({
                    "kind": "slow_mover_in_pickface", "product_id": product_id,
                    "locations": [place],
                    "explanation": "a C-class product occupies a pickface location",
                })

    # 3) low utilisation of a pickface.
    for location in locations:
        if location.kind != "pickface" or location.capacity is None:
            continue
        occupancy = resource_service.location_occupancy(session, location)
        used = D(occupancy["quantity_by_uom"].get(location.capacity_uom or "", "0"))
        if D(location.capacity) and used / D(location.capacity) < D("0.2"):
            findings.append({
                "kind": "low_utilisation", "location_id": location.id,
                "code": location.code,
                "explanation": f"{used} of {location.capacity} used",
            })

    run = StrategyRun(code=RUN_CODE, warehouse_id=warehouse_id, owner_id=owner_id,
                      params={"checks": ["fast_mover_in_bulk", "scattered_stock",
                                         "slow_mover_in_pickface", "low_utilisation"]},
                      result={"findings": len(findings)}, source=source, actor=actor)
    session.add(run)
    session.flush()
    return {"findings": findings, "run": {"id": run.id, "code": run.code,
                                          "source": source}}


def plan(session: Session, *, warehouse_id: int, owner_id: int,
         findings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Concrete, legal moves with an explainable rationale - a recommendation only.

    Rules that keep it honest: only *free, available* stock is proposed; the source is never
    its own target; the unit comes from the stock itself; and capacity already promised earlier
    in the same plan is deducted before the next move is allowed to use it.
    """
    if findings is None:
        findings = analyze(session, warehouse_id=warehouse_id,
                           owner_id=owner_id)["findings"]
    moves: list[dict[str, Any]] = []
    promised: dict[int, Decimal] = {}
    for finding in findings:
        if finding["kind"] not in ("fast_mover_in_bulk", "scattered_stock"):
            continue
        product_id = finding["product_id"]
        places = list(finding["locations"])
        keep = _best_location(session, warehouse_id=warehouse_id, owner_id=owner_id,
                              product_id=product_id, places=places)
        keep_id = None if keep is None else keep["location_id"]
        for place in places:
            if keep_id is not None and place == keep_id:
                continue
            stock = _movable(session, location_id=place, product_id=product_id,
                             owner_id=owner_id)
            if stock is None:
                continue
            qty, uom, identity_id, hu_id = stock
            exclude = set(promised) | {place}
            if keep_id is not None:
                exclude.add(keep_id)
            target = _legal_target(session, warehouse_id=warehouse_id, owner_id=owner_id,
                                   product_id=product_id, qty=qty, uom=uom,
                                   exclude_location_ids=exclude)
            if target is None:
                moves.append({"from_location_id": place, "product_id": product_id,
                              "qty": str(qty), "uom": uom, "to_location_id": None,
                              "reason": finding["kind"], "status": "no_legal_target"})
                continue
            promised[target["location_id"]] = promised.get(
                target["location_id"], D(0)) + qty
            moves.append({
                "from_location_id": place, "product_id": product_id, "qty": str(qty),
                "uom": uom, "identity_id": identity_id, "hu_id": hu_id,
                "owner_id": owner_id,
                "to_location_id": target["location_id"], "to_code": target["code"],
                "reason": finding["kind"],
                "expected_effect": "consolidates stock into one legal location",
                "distance_note": _distance_note(session, warehouse_id=warehouse_id,
                                                from_location_id=place,
                                                to_location_id=target["location_id"]),
            })
    return {"moves": moves, "note": "plan only: no task and no stock change"}


def _movable(session: Session, *, location_id: int, product_id: int,
             owner_id: int) -> tuple[Decimal, str, int, int | None] | None:
    """Free, available stock at a location, with its real unit; None when not movable."""
    rows = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == location_id,
               InventoryIdentity.product_id == product_id,
               InventoryIdentity.owner_id == owner_id,
               StockBalance.on_hand > 0)).all()
    free = D(0)
    uom = None
    identity_id = None
    hu_id = None
    for balance, identity in rows:
        if (identity.quality_status or "AVAILABLE") != "AVAILABLE":
            continue
        available = D(balance.on_hand) - D(balance.reserved) - D(balance.held)
        if available <= 0:
            continue
        if uom is not None and balance.uom != uom:
            return None  # mixed units: not a single, provable move
        uom = balance.uom
        free += available
        identity_id = identity.id
        hu_id = identity.hu_id
    if free <= 0 or identity_id is None:
        return None
    return free, uom, identity_id, hu_id


def _legal_target(session: Session, *, warehouse_id: int, owner_id: int,
                  product_id: int, qty: Decimal, uom: str,
                  exclude_location_ids: set[int]) -> dict[str, Any] | None:
    candidates = resource_service.legal_candidates(
        session, warehouse_id=warehouse_id, product_id=product_id, owner_id=owner_id,
        qty=qty, uom=uom, exclude_location_ids=exclude_location_ids)
    return candidates[0] if candidates else None


def _best_location(session: Session, *, warehouse_id: int, owner_id: int,
                   product_id: int, places: list[int]) -> dict[str, Any] | None:
    """Keep the pickface (or the largest holding) when consolidating."""
    best = None
    best_score = -1
    for place in places:
        location = session.get(Location, place)
        if location is None:
            continue
        qty = session.scalar(select(func.sum(StockBalance.on_hand)).where(
            StockBalance.location_id == place, StockBalance.on_hand > 0)) or 0
        score = (1 if location.kind == "pickface" else 0, D(qty))
        if best is None or score > best_score:
            best, best_score = {"location_id": place, "code": location.code}, score
    return best


def _distance_note(session: Session, *, warehouse_id: int, from_location_id: int,
                   to_location_id: int) -> dict[str, Any]:
    a = session.get(Location, from_location_id)
    b = session.get(Location, to_location_id)
    if a is None or b is None:
        return {"known": False, "kind": "unknown"}
    found = space_service.distance(session, warehouse_id=warehouse_id,
                                   from_ref=a.code, to_ref=b.code)
    # Only a stated distance is reported; a straight line is not a saving.
    return found


def apply(session: Session, *, warehouse_id: int, owner_id: int,
          moves: list[dict[str, Any]], actor: str = "system",
          reason: str | None = None) -> list[dict[str, Any]]:
    """Book relocation tasks for a plan. Nothing moves until they are confirmed.

    Applying the same plan twice does not book the same move twice: an existing open task for
    the same source and target is reported back instead of duplicated.
    """
    created = []
    for move in moves:
        if move.get("to_location_id") is None:
            created.append({"from_location_id": move["from_location_id"],
                            "skipped": "no_legal_target"})
            continue
        existing = _open_task_for(session, move)
        if existing is not None:
            created.append({"task_id": existing.id, "task_no": existing.task_no,
                            "skipped": "already_booked"})
            continue
        task = _relocation_task(session, warehouse_id=warehouse_id,
                                owner_id=owner_id, move=move, actor=actor,
                                reason=reason)
        created.append({"task_id": task.id, "task_no": task.task_no,
                        "from_location_id": move["from_location_id"],
                        "to_location_id": move["to_location_id"]})
    run = StrategyRun(code=RUN_CODE, warehouse_id=warehouse_id, owner_id=owner_id,
                      params={"moves": len(moves)},
                      result={"tasks": len([c for c in created if "task_no" in c])},
                      source="apply", actor=actor)
    session.add(run)
    session.flush()
    return created


def _open_task_for(session: Session, move: dict[str, Any]) -> WarehouseTask | None:
    """An open relocation task already booked for the same source, target and product."""
    rows = session.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "relocation",
        WarehouseTask.state.in_(("created", "assigned", "in_progress")),
        WarehouseTask.source_type == "layout_optimization")).all()
    for row in rows:
        params = row.params or {}
        if (params.get("from_location_id") == move["from_location_id"]
                and params.get("to_location_id") == move["to_location_id"]
                and params.get("product_id") == move["product_id"]
                and params.get("owner_id") == move.get("owner_id")
                and params.get("identity_id") == move.get("identity_id")):
            return row
    return None


def _relocation_task(session: Session, *, warehouse_id: int, owner_id: int,
                     move: dict[str, Any], actor: str, reason: str | None) -> WarehouseTask:
    source_id = move["from_location_id"]
    target_id = move["to_location_id"]
    product_id = move["product_id"]
    qty = D(str(move["qty"]))
    row = session.execute(
        select(StockBalance, InventoryIdentity)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == source_id,
               InventoryIdentity.product_id == product_id,
               InventoryIdentity.owner_id == owner_id,
               StockBalance.on_hand > 0)).first()
    if row is None:
        raise ConflictError("the stock to relocate is gone; re-run the analysis")
    balance, identity = row
    free = D(balance.on_hand) - D(balance.reserved) - D(balance.held)
    if free < qty:
        raise ConflictError(
            "reserved or frozen stock is protected; the move cannot take it"
        )
    if (identity.quality_status or "AVAILABLE") != "AVAILABLE":
        raise ConflictError(
            f"stock is {identity.quality_status}; it cannot be relocated as available stock"
        )
    task = WarehouseTask(
        task_no=_task_no(session, "OPT"), kind="relocation", state="created",
        warehouse_id=warehouse_id, source_type="layout_optimization",
        source_id=str(product_id), note=reason or move.get("reason"),
        params={"product_id": product_id, "owner_id": owner_id,
                "from_location_id": source_id, "to_location_id": target_id,
                "qty": str(qty), "uom": balance.uom, "identity_id": identity.id,
                "hu_id": identity.hu_id},
    )
    session.add(task)
    session.flush()
    session.add(TaskLine(
        task_id=task.id, line_no=1, product_id=product_id, identity_id=identity.id,
        hu_id=identity.hu_id, qty=qty, uom=balance.uom,
        from_location_id=source_id, suggested_location_id=target_id, state="pending",
        confirmed_qty=D(0), posted_qty=D(0),
    ))
    session.flush()
    return task


def confirm_task(session: Session, *, task_id: int,
                 actor: str = "system") -> dict[str, Any]:
    """Execute a relocation: whole pallet as a pallet, partial as a real split."""
    from factoryflow.services import hu_service, stack_service, task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "relocation":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task")
    if task.state in ("posted", "confirmed", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    params = task.params or {}
    line = session.scalar(select(TaskLine).where(TaskLine.task_id == task.id))
    if line is None:
        raise ValidationError(f"task {task.task_no} has no line")
    identity = session.get(InventoryIdentity, line.identity_id)
    target = session.get(Location, int(params["to_location_id"]))
    if identity is None or target is None:
        raise ConflictError("the planned stock or target no longer exists")
    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == line.from_location_id))
    qty = D(line.qty)
    if balance is None or D(balance.on_hand) - D(balance.reserved) - D(balance.held) < qty:
        raise ConflictError("the planned stock is reserved or gone; re-run the analysis")
    if (identity.quality_status or "AVAILABLE") != "AVAILABLE":
        raise ConflictError(
            f"stock is {identity.quality_status}; it cannot be moved as available stock"
        )

    hu = None
    if identity.hu_id is not None:
        hu = session.get(__import__("factoryflow.domain.hu",
                                    fromlist=["HandlingUnit"]).HandlingUnit,
                         identity.hu_id)
        if hu is not None and hu.location_id is not None:
            stack_service.assert_reachable(session, hu)
    resource_service.assert_location_accepts(
        session, location=target, hu=hu, product_id=identity.product_id, qty=qty,
        uom=line.uom, owner_id=identity.owner_id)

    task_service.start_task(session, task_id=task.id, actor=actor)
    if hu is not None:
        if hu_service.content_total(session, hu, include_nested=True) == qty:
            hu_service.move(session, hu=hu, to_location_id=target.id,
                            command_ref=f"relocation:{task.task_no}", actor=actor,
                            reason=f"relocation {task.task_no}")
        else:
            # Split at the source, then move for real: split alone is same-location.
            new_hu = hu_service.create_hu(
                session, code=f"{hu.code}-{task.task_no}", owner_id=hu.owner_id,
                hu_type=hu.hu_type, warehouse_id=hu.warehouse_id)
            new_hu.location_id = hu.location_id
            new_hu.hu_type_code = hu.hu_type_code
            session.flush()
            hu_service.split(session, hu=hu, identity_id=identity.id, qty=qty,
                             new_hu=new_hu,
                             command_ref=f"relocation:{task.task_no}", actor=actor,
                             reason=f"relocation {task.task_no}")
            session.flush()
            hu_service.move(session, hu=new_hu, to_location_id=target.id,
                            command_ref=f"relocation:{task.task_no}:move", actor=actor,
                            reason=f"relocation {task.task_no}")
    else:
        from factoryflow.domain.posting import move as posting_move

        posting_move(
            session, command_ref=f"relocation:{task.task_no}",
            from_location_id=line.from_location_id, to_location_id=target.id,
            product_id=identity.product_id, qty=qty, uom=line.uom,
            identity_id=identity.id, owner_id=identity.owner_id,
            quality_status=identity.quality_status, actor=actor,
            note=f"relocation {task.task_no}", hu_id=None,
        )
    task.confirmed_at = task.confirmed_at or _now()
    line.state = "posted"
    line.confirmed_qty = line.posted_qty = qty
    task.state = "posted"
    task.posted_at = _now()
    session.flush()
    return {"task_id": task.id, "task_no": task.task_no, "state": task.state,
            "moved": str(qty)}


def list_tasks(session: Session, *, warehouse_id: int,
               owner_id: int | None = None) -> list[dict[str, Any]]:
    """Relocation tasks with their plan facts, filtered by the caller's owner scope."""
    rows = session.scalars(select(WarehouseTask).where(
        WarehouseTask.kind == "relocation",
        WarehouseTask.warehouse_id == warehouse_id).order_by(
            WarehouseTask.id.desc())).all()
    if owner_id is not None:
        rows = [row for row in rows
                if (row.params or {}).get("owner_id") == owner_id]
    return [{"task_id": row.id, "task_no": row.task_no, "state": row.state,
             "params": row.params} for row in rows]


def cancel_task(session: Session, *, task_id: int, reason: str | None = None,
                actor: str = "system") -> WarehouseTask:
    from factoryflow.services import task_service

    task = session.get(WarehouseTask, task_id)
    if task is None:
        raise ValidationError(f"unknown task {task_id}")
    if task.kind != "relocation":
        raise ValidationError(f"task {task.task_no} is a {task.kind} task")
    if task.state in ("posted", "cancelled"):
        raise ConflictError(f"task {task.task_no} is already {task.state}")
    task_service.cancel_task(session, task_id=task.id, reason=reason or "cancelled",
                             actor=actor)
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
