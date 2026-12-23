"""Cycle counting: freeze, count, variance, approve, adjust, release (E).

Five facts, five rows (P0004.2-E §四):

  freeze    a `StockHold` on the counted area — nothing else may move it
  result    what the counter saw, with the book snapshot it saw it against
  variance  counted − book, computed once, never edited afterwards
  decision  review evidence, then a verified approval grant
  ledger    what `post()` actually changed

Rules the code enforces rather than documents:

  * a count result never writes a balance; only the approved adjustment does
  * the same `command_ref` never counts twice (a re-scan is a replay)
  * a recount is a *new* result (round 2) and supersedes the previous one
  * an adjustment needs a real `ApprovalGrant` covering the variance; a payload
    field claiming to be an approver is not authority
  * a plan that ends without posting still releases every freeze it took
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.audit.service import record_audit
from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.counting import (
    CountAdjustment,
    CountItem,
    CountPlan,
    CountResult,
    CountScope,
    CountVariance,
    PLAN_METHODS,
    PLAN_POLICIES,
    PLAN_SCOPES,
)
from factoryflow.domain.errors import ConflictError, DomainError, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    StockLedger,
    Warehouse,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import StockHold
from factoryflow.domain.task import TaskExecution, TaskLine, WarehouseTask
from factoryflow.services import equipment_service, hu_service, inventory_service, reservation_service
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock
from factoryflow.services.task_service import TaskStateError, _now, _task

ADJUST_CAPABILITY = "CAP-CNT-005"
APPROVE_CAPABILITY = "CAP-CNT-009"


class CountError(DomainError):
    """A counting rule refused the operation."""

    code = "COUNT_RULE_VIOLATION"


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ---------------------------------------------------------------------------
# plan + freeze
# ---------------------------------------------------------------------------


_METHOD_BY_SCOPE = {"warehouse": "full", "zone": "zone", "locations": "location",
                     "product": "product"}


def _ordered_locations(session: Session, location_ids: Iterable[int]) -> list[int]:
    ids = list(dict.fromkeys(int(x) for x in location_ids))
    if not ids:
        return []
    rows = {row.id: row for row in session.scalars(
        select(Location).where(Location.id.in_(ids))).all()}
    def _key(location_id):
        row = rows.get(location_id)
        seq = row.pick_sequence if row is not None and row.pick_sequence is not None else 10**9
        return (seq, row.code if row is not None else "", location_id)
    return sorted(ids, key=_key)


def _resolve_scope_locations(
    session: Session, *, warehouse_id: int, scope_kind: str,
    locations: Iterable[int] | None, zone_id: int | None, product_id: int | None,
) -> list[int]:
    """Turn the requested range into the real location list, or refuse (never trim)."""
    if scope_kind == "locations":
        ids = list(dict.fromkeys(int(x) for x in (locations or [])))
        if not ids:
            raise ValidationError("指定库位范围至少需要一个库位")
        # Warehouse membership is judged by `authorize_count_range` (ScopeViolation for a
        # trusted caller) or by `add_count_scope` when no scope is supplied.
        return ids
    if scope_kind == "zone":
        zone = session.get(Zone, zone_id) if zone_id is not None else None
        if zone is None or zone.warehouse_id != warehouse_id:
            raise ValidationError("库区不属于该仓库")
        rows = session.scalars(select(Location).where(
            Location.zone_id == zone.id, Location.active.is_(True)).order_by(
            Location.pick_sequence.asc().nulls_last(), Location.code.asc(), Location.id.asc())).all()
        if not rows:
            raise ValidationError(f"库区 {zone.code} 内没有可盘库位")
        return [row.id for row in rows]
    if scope_kind == "warehouse":
        rows = session.scalars(select(Location).where(
            Location.warehouse_id == warehouse_id, Location.active.is_(True)).order_by(
            Location.pick_sequence.asc().nulls_last(), Location.code.asc(), Location.id.asc())).all()
        if not rows:
            raise ValidationError("仓库内没有可盘库位")
        return [row.id for row in rows]
    if scope_kind == "product":
        product = session.get(Product, product_id) if product_id is not None else None
        if product is None:
            raise ValidationError("指定物料不存在")
        rows = session.scalars(
            select(StockBalance.location_id)
            .join(Location, Location.id == StockBalance.location_id)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                Location.warehouse_id == warehouse_id,
                Location.active.is_(True),
                InventoryIdentity.product_id == product.id,
                or_(func.coalesce(StockBalance.on_hand, 0) != 0,
                    func.coalesce(StockBalance.held, 0) != 0,
                    func.coalesce(StockBalance.reserved, 0) != 0),
            )
            .distinct()).all()
        ids = _ordered_locations(session, rows)
        if not ids:
            raise ValidationError(f"物料 {product.sku} 在该仓库内没有实物")
        return ids
    raise ValidationError(f"unknown count scope {scope_kind!r}")


def _occupied_locations(session: Session, location_ids: Iterable[int],
                        product_id: int | None = None) -> set[int]:
    ids = list(location_ids)
    if not ids:
        return set()
    stmt = (select(StockBalance.location_id)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                StockBalance.location_id.in_(ids),
                or_(func.coalesce(StockBalance.on_hand, 0) > 0,
                    func.coalesce(StockBalance.held, 0) > 0,
                    func.coalesce(StockBalance.reserved, 0) > 0),
            ))
    if product_id is not None:
        stmt = stmt.where(InventoryIdentity.product_id == product_id)
    return set(session.scalars(stmt.distinct()).all())


def _apply_policy(session: Session, *, location_ids: list[int], policy: str,
                  sample_size: int | None, product_id: int | None) -> list[int]:
    """Narrow the resolved range by the counting policy (the freeze stays whole-location)."""
    if policy == "full":
        return list(location_ids)
    occupied = _occupied_locations(session, location_ids, product_id=product_id)
    chosen = [location_id for location_id in location_ids if location_id in occupied]
    if not chosen:
        raise ValidationError("该策略下范围内没有有货库位可盘")
    if policy == "cycle":
        return chosen
    if not sample_size:
        raise ValidationError("抽盘须指定抽样库位数量")
    last = dict(session.execute(
        select(CountScope.location_id, func.max(CountScope.created_at))
        .where(CountScope.location_id.in_(chosen))
        .group_by(CountScope.location_id)).all())
    rows = {row.id: row for row in session.scalars(
        select(Location).where(Location.id.in_(chosen))).all()}

    def _key(location_id: int):
        row = rows.get(location_id)
        stamp = last.get(location_id)
        seq = row.pick_sequence if row is not None and row.pick_sequence is not None else 10**9
        return (stamp is not None, stamp.timestamp() if stamp is not None else 0.0, seq,
                row.code if row is not None else "", location_id)

    return sorted(chosen, key=_key)[: int(sample_size)]


def _build_expected_items(session: Session, *, plan: CountPlan, scopes: dict[int, CountScope],
                          scope_kind: str, product_id: int | None) -> int:
    """Snapshot what the plan expects: every booked identity per location, or one explicit
    empty-location check item when the location has no booked stock."""
    created = 0
    for location_id, scope_row in scopes.items():
        balances = session.scalars(
            select(StockBalance).where(
                StockBalance.location_id == location_id,
                or_(func.coalesce(StockBalance.on_hand, 0) != 0,
                    func.coalesce(StockBalance.held, 0) != 0,
                    func.coalesce(StockBalance.reserved, 0) != 0),
            ).order_by(StockBalance.identity_id)).all()
        prepared: list[tuple[InventoryIdentity, str]] = []
        for balance in balances:
            identity = session.get(InventoryIdentity, balance.identity_id)
            if identity is None:
                raise CountError(f"location {location_id} has a balance without an identity")
            if scope_kind == "product" and identity.product_id != product_id:
                continue
            prepared.append((identity, balance.uom))
        if prepared:
            for identity, uom in prepared:
                session.add(CountItem(
                    plan_id=plan.id, scope_id=scope_row.id, location_id=location_id,
                    identity_id=identity.id, product_id=identity.product_id, uom=uom,
                    state="pending"))
                created += 1
        elif scope_kind != "product":
            session.add(CountItem(
                plan_id=plan.id, scope_id=scope_row.id, location_id=location_id,
                identity_id=None, product_id=None, uom=None, state="pending"))
            created += 1
    session.flush()
    return created


def create_count_plan(
    session: Session,
    *,
    plan_no: str,
    warehouse_id: int,
    locations: Iterable[int] | None = None,
    method: str | None = None,
    zone_id: int | None = None,
    product_id: int | None = None,
    scope_kind: str | None = None,
    policy: str = "full",
    sample_size: int | None = None,
    review_threshold: Decimal | str = Decimal(0),
    note: str | None = None,
    actor: str = "system",
    scope=None,
) -> CountPlan:
    """Open a plan: resolve its range server-side, freeze it and store the expected items.

    RP-01 W4-4 §2: when a trusted `scope` is supplied the whole resolved range is authorised
    **inside the existing warehouse lock, before** the plan, its scopes and the `stock_hold`
    rows are created. There is no partial plan, no partial freeze and no silent trimming.
    """
    if not plan_no or len(plan_no) > 64:
        raise ValidationError("plan_no is required")
    if session.scalar(select(CountPlan).where(CountPlan.plan_no == plan_no)):
        raise ConflictError(f"count plan {plan_no!r} already exists")
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    requested = list(dict.fromkeys(int(x) for x in (locations or [])))
    if scope_kind is None:
        if requested:
            scope_kind = "locations"
        elif zone_id is not None:
            scope_kind = "zone"
        elif product_id is not None:
            scope_kind = "product"
        else:
            raise ValidationError("盘点计划必须给出范围：全仓、库区、指定库位或指定物料")
    if scope_kind not in PLAN_SCOPES:
        raise ValidationError(f"unknown count scope {scope_kind!r}",
                              details={"allowed": list(PLAN_SCOPES)})
    if scope_kind == "locations" and not requested:
        raise ValidationError("指定库位范围至少需要一个库位")
    if scope_kind == "zone" and zone_id is None:
        raise ValidationError("库区范围必须指定库区")
    if scope_kind == "product" and product_id is None:
        raise ValidationError("物料范围必须指定物料")
    if policy not in PLAN_POLICIES:
        raise ValidationError(f"unknown count policy {policy!r}",
                              details={"allowed": list(PLAN_POLICIES)})
    if sample_size is not None:
        if int(sample_size) < 1:
            raise ValidationError("抽样库位数必须为正整数")
        sample_size = int(sample_size)
    if policy == "spot" and sample_size is None:
        raise ValidationError("抽盘须指定抽样库位数量")
    plan_method = method or _METHOD_BY_SCOPE[scope_kind]
    if plan_method not in PLAN_METHODS:
        raise ValidationError(f"unknown count method {plan_method!r}")

    acquire_scope_lock(session, warehouse_id)
    session.expire_all()
    resolved = _resolve_scope_locations(
        session, warehouse_id=warehouse_id, scope_kind=scope_kind, locations=requested,
        zone_id=zone_id if scope_kind == "zone" else None,
        product_id=product_id if scope_kind == "product" else None)
    resolved = _apply_policy(
        session, location_ids=resolved, policy=policy, sample_size=sample_size,
        product_id=product_id if scope_kind == "product" else None)
    if scope is not None:
        from factoryflow.security.authorization import authorize_count_range

        # The freeze is location-wide, and other writers can add stock to those locations
        # outside this transaction; the warehouse exclusive lock is the same one every
        # stock-occupancy path takes, so the authorised set cannot grow behind the plan.
        authorize_count_range(session, scope, warehouse_id=warehouse_id,
                              location_ids=resolved)

    plan = CountPlan(
        plan_no=plan_no,
        warehouse_id=warehouse_id,
        zone_id=zone_id if scope_kind == "zone" else None,
        product_id=product_id if scope_kind == "product" else None,
        scope_kind=scope_kind,
        policy=policy,
        sample_size=sample_size,
        method=plan_method,
        state="open",
        review_threshold=_dec(review_threshold),
        note=note,
    )
    session.add(plan)
    session.flush()
    scopes: dict[int, CountScope] = {}
    for location_id in resolved:
        scopes[location_id] = add_count_scope(session, plan=plan, location_id=location_id,
                                              actor=actor)
    items = _build_expected_items(session, plan=plan, scopes=scopes, scope_kind=scope_kind,
                                  product_id=plan.product_id)
    plan.state = "counting"
    session.flush()
    record_audit(
        session,
        action="count.plan_created",
        entity_type="count_plan",
        entity_id=plan.id,
        actor_id=actor,
        metadata={"plan_no": plan_no, "scopes": len(plan.scopes), "scope_kind": scope_kind,
                  "policy": policy, "items": items, "sample_size": sample_size},
    )
    return plan


def add_count_scope(
    session: Session, *, plan: CountPlan, location_id: int, actor: str = "system"
) -> CountScope:
    """Add one location to the plan's scope and freeze it.

    The unique partial index on `count_scope(location_id) WHERE state='active'`
    is the real guard (S-19): a second plan for the same location fails at INSERT
    time in PostgreSQL, not in a check-then-insert window.
    """
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != plan.warehouse_id:
        raise CountError(f"location {location.code} is in another warehouse")

    scope = CountScope(plan_id=plan.id, location_id=location_id, state="active")
    session.add(scope)
    try:
        session.flush()
    except Exception as exc:  # unique violation on the active-location index
        session.rollback()
        raise ConflictError(
            f"location {location.code} already has an active count plan; "
            "overlapping counts of one location are refused by the database"
        ) from exc

    # Freeze what we are about to count, using the existing hold mechanism.
    frozen = Decimal(0)
    rows = session.scalars(
        select(StockBalance).where(
            StockBalance.location_id == location_id, StockBalance.on_hand > 0
        )
    ).all()
    hold_ids: list[int] = []
    for balance in rows:
        if _dec(balance.held) > 0:
            continue  # already frozen by another process
        qty = _dec(balance.on_hand) - _dec(balance.reserved)
        if qty <= 0:
            continue
        hold = reservation_service.create_hold(
            session,
            scope="location",
            qty=qty,
            uom=balance.uom,
            reason_code="count_freeze",
            responsible=actor,
            location_id=location_id,
            identity_id=balance.identity_id,
            count_scope_id=scope.id,
        )
        hold_ids.append(hold.id)
        frozen += qty
    # The scope records the first freeze; the audit lists every hold so a plan
    # covering several identities can be fully traced back.
    scope.hold_id = hold_ids[0] if hold_ids else None
    session.flush()
    record_audit(
        session,
        action="count.scope_frozen",
        entity_type="count_scope",
        entity_id=scope.id,
        actor_id=actor,
        metadata={"location_id": location_id, "frozen": str(frozen), "holds": hold_ids},
    )
    return scope


# ---------------------------------------------------------------------------
# counting
# ---------------------------------------------------------------------------


def _active_results(session: Session, *, plan_id: int, location_id: int,
                    identity_id: int | None) -> list[CountResult]:
    stmt = select(CountResult).where(
        CountResult.plan_id == plan_id, CountResult.location_id == location_id,
        CountResult.state == "counted")
    stmt = stmt.where(CountResult.identity_id.is_(None)) if identity_id is None else stmt.where(
        CountResult.identity_id == identity_id)
    return list(session.scalars(stmt.order_by(CountResult.id)).all())


def _expected_item(session: Session, *, plan_id: int, location_id: int,
                   identity_id: int | None) -> CountItem | None:
    stmt = select(CountItem).where(
        CountItem.plan_id == plan_id, CountItem.location_id == location_id)
    stmt = stmt.where(CountItem.identity_id.is_(None)) if identity_id is None else stmt.where(
        CountItem.identity_id == identity_id)
    return session.scalar(stmt)


def record_count(
    session: Session,
    *,
    plan_id: int,
    location_id: int,
    identity_id: int | None,
    counted_qty: Decimal | str,
    command_ref: str,
    uom: str | None = None,
    counted_by: str = "operator",
    evidence_ref: str | None = None,
    recount: bool = False,
    data_scope=None,
) -> CountResult:
    """Record one observation. Never touches a balance.

    Order (RP-01 W4-4.1 final): locate → preliminary warehouse check → take the existing
    warehouse exclusive lock → expire and re-read → full authorisation → decide the state
    and the idempotency condition → write. Nothing is decided from a pre-lock read.

    Blind counting lives on the server: the recorded fact never requires the counter to
    know the book quantity, and the execution read (`count_worklist`) never returns it.
    A recount is a new round for **this item only**; the previous round is kept and its
    variance (and any approved-but-unposted adjustment) is superseded.
    """
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")

    # The lock and the refresh always happen; only the authorisation depends on a
    # trusted scope being supplied (internal callers keep working, but they still get
    # the same transaction coordination).
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    plan = session.get(CountPlan, plan_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_recording

        authorize_count_recording(
            session, data_scope, plan_id=plan_id, location_id=location_id,
            identity_id=identity_id,
        )

    if plan.state in ("posted", "closed", "cancelled"):
        raise TaskStateError(f"plan {plan.plan_no} is {plan.state}")

    if plan.recovery_issue:
        raise CountError("旧计划范围待核实，不能继续实盘。")
    if scope_kind_of(plan) == "product":
        selected = session.get(InventoryIdentity, identity_id) if identity_id is not None else None
        if selected is None or selected.product_id != plan.product_id:
            raise CountError("库存身份不属于计划指定物料，请核对后重新录入。")

    previous = session.scalar(
        select(CountResult).where(CountResult.command_ref == command_ref)
    )
    if previous is not None:
        if (
            previous.counted_by != counted_by
            or previous.plan_id != plan.id
            or previous.location_id != location_id
            or previous.identity_id != identity_id
            or _dec(previous.counted_qty) != _dec(counted_qty)
            or (uom is not None and previous.uom != uom)
        ):
            raise ConflictError(
                f"command_ref {command_ref!r} was already used for a different count"
            )
        return previous

    # Only the assigned counter may record for a plan that has been handed out.
    if plan.assigned_to is not None and plan.assigned_to != counted_by:
        raise ConflictError(
            f"盘点任务已分派给 {plan.assigned_to}，只有被分派人可以实盘。")

    scope = session.scalar(
        select(CountScope).where(
            CountScope.plan_id == plan.id,
            CountScope.location_id == location_id,
            CountScope.state == "active",
        )
    )
    if scope is None:
        raise CountError(f"location {location_id} is not in scope for plan {plan.plan_no}")

    counted = _dec(counted_qty)
    if counted < 0:
        raise ValidationError("counted quantity cannot be negative")

    item = _expected_item(session, plan_id=plan.id, location_id=location_id,
                          identity_id=identity_id)

    # ---- empty-location verification item: no identity, only 0 can be verified ----------
    if identity_id is None:
        if counted != 0:
            raise CountError(
                "空库位核实只能记录 0；发现实物请逐项指明库存身份后录入实盘。")
        if scope_kind_of(plan) == "product":
            raise CountError("按物料盘点的计划不含空库位核实项。")
        if item is None or item.identity_id is not None:
            raise CountError(f"location {location_id} is not an expected empty location check")
        active = _active_results(session, plan_id=plan.id, location_id=location_id,
                                 identity_id=None)
        if active and not recount:
            raise ConflictError("该空库位已核实；如需复核请使用复盘。")
        for old in active:
            old.state = "superseded"
        session.flush()
        round_no = _next_round(session, plan_id=plan.id, location_id=location_id,
                               identity_id=None, recount=recount)
        result = CountResult(
            plan_id=plan.id, scope_id=scope.id, location_id=location_id,
            identity_id=None, book_qty=Decimal(0), counted_qty=Decimal(0), uom=None,
            round=round_no, counted_by=counted_by, evidence_ref=evidence_ref,
            state="counted", command_ref=command_ref)
        session.add(result)
        session.flush()
        item.state = "counted"
        session.flush()
        record_audit(
            session,
            action="count.recorded",
            entity_type="count_result",
            entity_id=result.id,
            actor_id=counted_by,
            metadata={"plan_no": plan.plan_no, "location_id": location_id,
                      "empty_location_check": True, "round": round_no},
        )
        return result

    # ---- identity-bearing observation ---------------------------------------------------
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ValidationError(f"unknown inventory identity {identity_id}")
    product = session.get(Product, identity.product_id)
    validate_stock_quantity(product, counted, uom)
    if identity.serial_id is not None and counted > 1 and product.serial_policy != "quantity":
        raise ValidationError("一个序列号只能核实一件实物。")
    if item is None:
        # An unplanned finding (stock the plan did not expect here). It must name a real,
        # fully specified identity that is physically at this location: no guessed batch,
        # serial or HU position becomes "available" stock through counting.
        if identity.hu_id is not None:
            container = session.get(HandlingUnit, identity.hu_id)
            if container is None or container.location_id != location_id:
                raise CountError("实物所在容器与盘点库位不一致，不能记为本地点的实盘事实。")
        if product is not None and product.batch_tracked and identity.lot_id is None:
            raise CountError("批次管理物料必须有明确的批次身份，不能由盘点推断。")
        if product is not None and product.serial_controlled and identity.serial_id is None:
            raise CountError("序列管理物料必须有明确的序列身份，不能由盘点推断。")

    active = _active_results(session, plan_id=plan.id, location_id=location_id,
                             identity_id=identity_id)
    if active and not recount:
        raise ConflictError("该应盘项目已录入实盘；更正请使用复盘（原记录保留）。")
    if recount:
        for old in active:
            old_variance = session.scalar(
                select(CountVariance).where(CountVariance.count_result_id == old.id))
            if old_variance is not None:
                adjustment = session.scalar(
                    select(CountAdjustment).where(
                        CountAdjustment.variance_id == old_variance.id))
                if adjustment is not None and adjustment.state == "posted":
                    raise CountError("该项目差异已过账，不能再复盘。")
                if old_variance.state == "closed":
                    raise CountError("该项目差异已处理完毕，不能再复盘。")
                if adjustment is not None and adjustment.state == "approved":
                    adjustment.state = "cancelled"
                old_variance.state = "superseded"
            old.state = "superseded"
        session.flush()

    balance = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
    )
    book = _dec(balance.on_hand) if balance else Decimal(0)
    round_no = _next_round(session, plan_id=plan.id, location_id=location_id,
                           identity_id=identity_id, recount=recount)
    result = CountResult(
        plan_id=plan.id,
        scope_id=scope.id,
        location_id=location_id,
        identity_id=identity_id,
        book_qty=book,
        counted_qty=counted,
        uom=uom or (product.uom if product else identity.uom),
        round=round_no,
        counted_by=counted_by,
        evidence_ref=evidence_ref,
        state="counted",
        command_ref=command_ref,
    )
    session.add(result)
    session.flush()

    delta = counted - book
    variance = CountVariance(
        plan_id=plan.id,
        count_result_id=result.id,
        location_id=location_id,
        identity_id=identity_id,
        book_qty=book,
        counted_qty=counted,
        delta=delta,
        uom=result.uom,
        state="open",
    )
    session.add(variance)
    session.flush()
    if item is not None:
        item.state = "counted"
        session.flush()
    record_audit(
        session,
        action="count.recorded",
        entity_type="count_result",
        entity_id=result.id,
        actor_id=counted_by,
        metadata={
            "plan_no": plan.plan_no,
            "book": str(book),
            "counted": str(counted),
            "delta": str(delta),
            "round": round_no,
            "variance_id": variance.id,
            "expected_item": item is not None,
        },
    )
    return result


def scope_kind_of(plan: CountPlan) -> str:
    return plan.scope_kind or "locations"


def _next_round(session: Session, *, plan_id: int, location_id: int,
                identity_id: int | None, recount: bool) -> int:
    stmt = select(func.coalesce(func.max(CountResult.round), 0)).where(
        CountResult.plan_id == plan_id, CountResult.location_id == location_id)
    stmt = stmt.where(CountResult.identity_id.is_(None)) if identity_id is None else stmt.where(
        CountResult.identity_id == identity_id)
    highest = int(session.scalar(stmt) or 0)
    return highest + 1 if (recount or highest > 0) else 1


def _require_live_variance(session, plan, variance):
    if plan.state in ("closed", "cancelled"):
        raise CountError(f"plan {plan.plan_no} is {plan.state}")
    if plan.recovery_issue:
        raise CountError("旧计划范围待核实，不能继续处置差异。")
    if plan.scope_kind == "product":
        identity = session.get(InventoryIdentity, variance.identity_id)
        if not identity or identity.product_id != plan.product_id:
            raise CountError("历史差异超出指定物料范围，请核实原计划。")


def review_variance(
    session: Session,
    variance_id: int,
    *,
    reviewed_by: str,
    reason_code: str | None = None,
    evidence_ref: str | None = None,
    accept: bool = True,
    data_scope=None,
) -> CountVariance:
    """Record the reviewer's conclusion. Still no stock movement."""
    variance = session.get(CountVariance, variance_id)
    if variance is None:
        raise ValidationError(f"unknown variance {variance_id}")

    plan = session.get(CountPlan, variance.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for variance {variance_id}")
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    variance = session.get(CountVariance, variance_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_variance

        authorize_count_variance(session, data_scope, variance_id)

    _require_live_variance(session, plan, variance)
    if variance.state != "open":
        raise CountError(f"variance {variance_id} is already {variance.state}")
    result = session.get(CountResult, variance.count_result_id)
    if result is None or result.state != "counted":
        raise CountError("该差异对应的实盘记录已被复盘替代，不能继续复核。")
    if reviewed_by and result.counted_by and reviewed_by == result.counted_by:
        raise CountError("复核人不能是实盘记录人（职责分离）。")
    reason = (reason_code or "").strip()
    if _dec(variance.delta) != 0 and not reason:
        raise ValidationError("复核须记录差异原因。")
    if accept and _dec(variance.delta) == 0:
        # A matching count needs no adjustment: the variance is settled by the review.
        variance.state = "closed"
    else:
        variance.state = "reviewed" if accept else "rejected"
    variance.reviewed_by = reviewed_by
    variance.reviewed_at = _now()
    variance.reason_code = reason or reason_code
    variance.review_evidence = evidence_ref
    session.flush()
    record_audit(
        session,
        action="count.variance_reviewed",
        entity_type="count_variance",
        entity_id=variance.id,
        actor_id=reviewed_by,
        reason_code=reason_code,
        metadata={"delta": str(variance.delta), "accepted": accept},
    )
    return variance


# ---------------------------------------------------------------------------
# approval + adjustment
# ---------------------------------------------------------------------------


def approve_adjustment(
    session: Session,
    variance_id: int,
    *,
    grant: ApprovalGrant | None,
    command_ref: str,
    actor: str = "system",
    reason: str | None = None,
    data_scope=None,
) -> CountAdjustment:
    """Turn a reviewed variance into an approved adjustment instruction.

    Two separate facts: approval (this call) and posting (the next one). A grant
    must be a verified object covering this variance — a payload field claiming
    an approver is not authority.
    """
    variance = session.get(CountVariance, variance_id)
    if variance is None:
        raise ValidationError(f"unknown variance {variance_id}")

    plan = session.get(CountPlan, variance.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for variance {variance_id}")
    if data_scope is not None:
        data_scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    variance = session.get(CountVariance, variance_id)
    if data_scope is not None:
        from factoryflow.security.authorization import authorize_count_variance

        # Object authorisation first; the approval scope below is a separate check and
        # never substitutes for it (the grant scope keeps its own variable name).
        authorize_count_variance(session, data_scope, variance_id)

    _require_live_variance(session, plan, variance)
    if variance.state != "reviewed":
        raise CountError(
            f"variance {variance_id} is {variance.state}; it must be reviewed first"
        )
    if _dec(variance.delta) == 0:
        raise CountError(f"variance {variance_id} has no difference; nothing to adjust")
    if grant is None:
        raise CountError("a stock adjustment needs a verified approval grant")
    result = session.get(CountResult, variance.count_result_id)
    if result is None or result.state != "counted":
        raise CountError("该差异对应的实盘记录已被复盘替代，不能审批调整。")
    if grant.approver and grant.approver in (result.counted_by, variance.reviewed_by):
        raise CountError("审批人必须是独立于实盘记录人与复核人的另一人（职责分离）。")
    scope = {
        "variance_id": variance.id,
        "delta": str(variance.delta),
        "action": "adjust",
    }
    # The grant may be presented through either entry point: the adjustment capability
    # itself or the approval capability that wraps it (CAP-CNT-009). Both bind the same
    # subject, so accepting either is not a loosening of the approval scope.
    covers_business_subject = (
        grant.scope.get("variance_id") == variance.id
        and grant.scope.get("delta") == str(variance.delta)
        and grant.scope.get("action") == "adjust"
    )
    if not covers_business_subject:
        # A grant bound only to the variance id would authorise *some* adjustment:
        # the quantity and the action must be bound explicitly (W4-4.1 final).
        raise CountError(
            f"approval grant {grant.grant_id} does not bind variance {variance.id}, "
            f"quantity {variance.delta} and action 'adjust'"
        )
    if not (
        grant.covers(ADJUST_CAPABILITY, scope)
        or grant.covers(APPROVE_CAPABILITY, scope)
    ):
        raise CountError(
            f"approval grant {grant.grant_id} does not cover adjusting variance "
            f"{variance.id} by {variance.delta}"
        )

    existing = session.scalar(
        select(CountAdjustment).where(CountAdjustment.variance_id == variance.id)
    )
    if existing is not None:
        return existing

    adjustment = CountAdjustment(
        plan_id=variance.plan_id,
        variance_id=variance.id,
        location_id=variance.location_id,
        identity_id=variance.identity_id,
        qty_delta=_dec(variance.delta),
        uom=variance.uom,
        state="approved",
        approval_grant_id=grant.grant_id,
        approved_by=grant.approver,
        command_ref=command_ref,
    )
    session.add(adjustment)
    variance.state = "approved"
    variance.approval_grant_id = grant.grant_id
    session.flush()
    record_audit(
        session,
        action="count.adjustment_approved",
        entity_type="count_adjustment",
        entity_id=adjustment.id,
        actor_id=actor,
        metadata={
            "variance_id": variance.id,
            "delta": str(adjustment.qty_delta),
            "grant": grant.grant_id,
            "approver": grant.approver,
            "reason": reason,
        },
    )
    return adjustment


def post_adjustment(
    session: Session, adjustment_id: int, *, actor: str = "system", scope=None
) -> dict[str, Any]:
    """Apply the approved adjustment through the single posting engine.

    Order (RP-01 W4-4.1 batch 4): locate → preliminary range check → take the existing
    warehouse exclusive lock → refresh → full object authorisation → re-decide the state
    and the idempotency condition → release this adjustment's freeze → post. No success
    return and no side effect happens before the authorisation, and nothing is decided
    from a pre-lock read.
    """
    adjustment = session.get(CountAdjustment, adjustment_id)
    if adjustment is None:
        raise ValidationError(f"unknown count adjustment {adjustment_id}")
    plan = session.get(CountPlan, adjustment.plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan for adjustment {adjustment_id}")

    # Preliminary range check only: cheap, and never the authority for the write.
    if scope is not None:
        scope.assert_warehouse(plan.warehouse_id)

    acquire_scope_lock(session, plan.warehouse_id)

    if scope is not None:
        from factoryflow.security.authorization import authorize_count_adjustment

        session.expire_all()
        adjustment = session.get(CountAdjustment, adjustment_id)
        plan = session.get(CountPlan, adjustment.plan_id)
        # Full authorisation of the adjustment → variance → plan → freeze chain, inside
        # the lock and before the idempotent return, so a foreign principal cannot get a
        # success response from an already posted adjustment.
        authorize_count_adjustment(session, scope, adjustment_id)
    else:
        session.expire_all()
        adjustment = session.get(CountAdjustment, adjustment_id)

    # Re-decided under the lock.
    if adjustment.state == "posted":
        return {"adjustment_id": adjustment.id, "state": "posted", "replayed": True}
    if plan.state in ("closed", "cancelled"):
        raise CountError(f"plan {plan.plan_no} is {plan.state}; its adjustments cannot post")
    _require_live_variance(session, plan, session.get(CountVariance, adjustment.variance_id))
    if adjustment.state != "approved":
        raise CountError(f"adjustment {adjustment_id} is {adjustment.state}")

    # The freeze exists to stop movement while the area is being counted. Once
    # *this identity's* difference is approved and about to be booked, its own
    # freeze no longer has a purpose — keeping it would leave `held > on_hand`
    # after a negative adjustment.
    #
    # Two different things must not be confused here (P0004.3-C C-F1):
    #   * `CountScope` is the *location-level* occupancy claim — it stays active
    #     until the plan closes or is cancelled, so no second plan can take the
    #     location while other identities are still being counted;
    #   * `StockHold` is the *identity-level* freeze — only the hold belonging to
    #     the identity of this adjustment is released.
    # Releasing the hold and posting happen in the caller's transaction, so a
    # posting failure restores the freeze as well.
    for scope_row in session.scalars(
        select(CountScope).where(
            CountScope.plan_id == plan.id,
            CountScope.location_id == adjustment.location_id,
            CountScope.state == "active",
        )
    ).all():
        for hold in session.scalars(
            select(StockHold).where(
                StockHold.count_scope_id == scope_row.id,
                StockHold.identity_id == adjustment.identity_id,
                StockHold.state == "open",
            )
        ).all():
            reservation_service.release_hold(session, hold_id=hold.id)
    session.flush()

    identity = session.get(InventoryIdentity, adjustment.identity_id)
    delta = _dec(adjustment.qty_delta)
    container = session.get(HandlingUnit, identity.hu_id) if identity.hu_id else None
    if identity.hu_id is not None and (
            container is None or container.location_id != adjustment.location_id):
        raise ConflictError("实物所在容器不在盘点库位，不能过账库存调整。")
    balance_row = session.scalar(
        select(StockBalance).where(
            StockBalance.location_id == adjustment.location_id,
            StockBalance.identity_id == identity.id).with_for_update())
    # Counting must never become a way around another protection: incident/quality holds
    # and other orders' reservations stay in force, and only this plan's own count holds
    # were released above.
    plan_scope_ids = set(session.scalars(select(CountScope.id).where(
        CountScope.plan_id == plan.id)).all())
    other_holds = [
        hold for hold in hu_service._open_holds_for(
            session, [container.id] if container is not None else [],
            [balance_row] if balance_row is not None else [])
        if hold.count_scope_id not in plan_scope_ids
    ]
    if other_holds or inventory_service.scope_gate(
            session, location_id=adjustment.location_id, identity_id=identity.id).blocked:
        raise ConflictError("该实物或库位存在其他冻结（异常或质量保护），不能以盘点调整过账。")
    on_hand = _dec(balance_row.on_hand) if balance_row is not None else Decimal(0)
    reserved = _dec(balance_row.reserved) if balance_row is not None else Decimal(0)
    if delta < 0 and on_hand + delta < reserved:
        raise ConflictError("实盘调减会使在手低于已预占数量，请先处理占用。")
    lines = [
        PostingLine(
            location_id=adjustment.location_id,
            product_id=identity.product_id,
            qty_change=delta,
            uom=adjustment.uom,
            movement_type="count_adjustment",
            actor=actor,
            identity_id=identity.id,
            hu_id=identity.hu_id,
            note=f"count adjustment {adjustment.id}",
        )
    ]
    post(
        session,
        command_ref=f"count-adjust:{adjustment.command_ref}",
        payload_hash=compute_payload_hash(lines),
        lines=lines,
    )
    if container is not None:
        if delta > 0 and container.status == "empty":
            container.status = "loading"
        equipment_service.check_loaded_hu(session, container, allow_relief=delta < 0)
        if not hu_service.contents(session, container):
            container.status = "empty"
        session.flush()
    adjustment.state = "posted"
    adjustment.posted_at = _now()
    variance = session.get(CountVariance, adjustment.variance_id)
    variance.state = "closed"
    session.flush()
    record_audit(
        session,
        action="count.adjustment_posted",
        entity_type="count_adjustment",
        entity_id=adjustment.id,
        actor_id=actor,
        metadata={
            "variance_id": adjustment.variance_id,
            "delta": str(adjustment.qty_delta),
            "plan_no": plan.plan_no,
        },
    )
    return {
        "adjustment_id": adjustment.id,
        "state": "posted",
        "replayed": False,
        "delta": str(adjustment.qty_delta),
    }


# ---------------------------------------------------------------------------
# close: release every freeze, verify the book value
# ---------------------------------------------------------------------------


def close_plan(
    session: Session,
    plan_id: int,
    *,
    actor: str = "system",
    reason: str | None = None,
    scope=None,
) -> dict[str, Any]:
    return _finish_plan(session, plan_id, actor, reason, scope, cancel=False)


def cancel_plan(
    session: Session, plan_id: int, *, reason: str, actor: str = "system", scope=None
) -> dict[str, Any]:
    if not reason or not reason.strip():
        raise ValidationError("a cancellation reason is required")
    return _finish_plan(session, plan_id, actor, reason, scope, cancel=True)


def _finish_plan(session, plan_id, actor, reason, scope, *, cancel):
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    if scope is not None:
        scope.assert_warehouse(plan.warehouse_id)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    plan = session.get(CountPlan, plan_id)
    if scope is not None:
        from factoryflow.security.authorization import authorize_count_freezes, authorize_count_plan
        authorize_count_plan(session, scope, plan_id)
        authorize_count_freezes(session, scope, plan_id)

    target = "cancelled" if cancel else "closed"
    if plan.state == target:
        return {"plan_id": plan.id, "state": target, "released": []}
    if plan.state in ("closed", "cancelled"):
        raise CountError(f"plan {plan.plan_no} is already {plan.state}")

    unposted = session.scalar(
        select(func.count())
        .select_from(CountAdjustment)
        .where(CountAdjustment.plan_id == plan.id, CountAdjustment.state == "approved")
    )
    if unposted and not cancel:
        raise CountError(
            f"plan {plan.plan_no} has {unposted} approved adjustment(s) not yet posted"
        )
    if cancel:
        # Cancelling abandons the plan: an approved-but-unposted instruction must not stay
        # postable afterwards. The row and its approval stay as history, marked cancelled.
        for adjustment in session.scalars(select(CountAdjustment).where(
                CountAdjustment.plan_id == plan.id,
                CountAdjustment.state == "approved")).all():
            adjustment.state = "cancelled"
        session.flush()
    if not cancel:
        # A normal close means every expected item was really counted (an empty balance is
        # not evidence that a location was checked) and every active variance was settled.
        if plan.recovery_issue:
            raise CountError(f"历史盘点范围待核实，不能关闭：{plan.recovery_issue}")
        missing = session.scalar(select(CountScope.id).where(
            CountScope.plan_id == plan.id,
            ~select(CountItem.id).where(CountItem.scope_id == CountScope.id,
                                        CountItem.plan_id == plan.id,
                                        CountItem.location_id == CountScope.location_id).exists()))
        if missing is not None or not plan.scopes:
            raise CountError("盘点范围缺失应盘项目，不能关闭。")
        pending_items = session.scalar(
            select(func.count()).select_from(CountItem).where(
                CountItem.plan_id == plan.id, CountItem.state == "pending")
        )
        if pending_items:
            raise CountError(
                f"plan {plan.plan_no} still has {pending_items} pending item(s) to count; "
                "verify them or cancel the plan explicitly"
            )
        unsupported = session.scalar(select(CountItem.id).where(
            CountItem.plan_id == plan.id,
            ~select(CountResult.id).where(
                CountResult.plan_id == plan.id,
                CountResult.scope_id == CountItem.scope_id,
                CountResult.location_id == CountItem.location_id,
                CountResult.identity_id.is_not_distinct_from(CountItem.identity_id),
                CountResult.state == "counted",
            ).exists()))
        if unsupported is not None:
            raise CountError("应盘项目缺少有效实盘凭证，不能关闭。")
        # E-1: undecided or rejected (recount-required) variances are not silently dropped.
        pending = session.scalar(
            select(func.count())
            .select_from(CountVariance)
            .where(
                CountVariance.plan_id == plan.id,
                CountVariance.state.in_(("open", "reviewed", "approved", "rejected")),
            )
        )
        if pending:
            raise CountError(
                f"plan {plan.plan_no} still has {pending} unfinished variance(es); "
                "resolve them or cancel the plan explicitly"
            )

    released: list[dict[str, Any]] = []
    for scope_row in session.scalars(
        select(CountScope).where(
            CountScope.plan_id == plan.id, CountScope.state == "active"
        )
    ).all():
        for hold in session.scalars(
            select(StockHold).where(
                StockHold.count_scope_id == scope_row.id,
                StockHold.state == "open",
            )
        ).all():
            reservation_service.release_hold(session, hold_id=hold.id)
            released.append({"hold_id": hold.id, "location_id": scope_row.location_id})
        scope_row.state = "released"
        scope_row.released_at = _now()

    plan.state = target
    plan.closed_at = _now()
    session.flush()
    record_audit(
        session, action="count.plan_" + target, entity_type="count_plan",
        entity_id=plan.id, actor_id=actor,
        reason_code="count_cancelled" if cancel else None,
        metadata={"plan_no": plan.plan_no, "released": len(released), "reason": reason},
    )
    return {"plan_id": plan.id, "state": target, "released": released}


def _active_counter(session: Session, code: str, plan_id: int):
    from factoryflow.identity import AppPrincipal, principal_permissions, principal_scopes
    from factoryflow.security.authorization import DataScope, authorize_count_plan
    from factoryflow.security import ScopeViolation

    person = session.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    if person is None or person.kind != "user" or person.status != "active":
        raise ValidationError("盘点任务须分派给有效的在职人员账号。")
    permissions = principal_permissions(session, person)
    if "count.execute" not in permissions:
        raise ValidationError("被分派人没有实盘执行权限。")
    warehouses, owners = principal_scopes(session, person)
    target = DataScope(frozenset(warehouses), frozenset(owners), "*.global" in permissions)
    try:
        authorize_count_plan(session, target, plan_id)
    except ScopeViolation as exc:
        raise ValidationError("被分派人不具备本计划完整仓库及货主范围。") from exc
    return person


def assign_count_task(session: Session, plan_id: int, *, assignee: str,
                      actor: str = "system", scope=None) -> CountPlan:
    """Hand the counting work to a real principal (who then records under their own login)."""
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    acquire_admin_lock(session)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    plan = session.get(CountPlan, plan_id)
    if scope is not None:
        from factoryflow.security.authorization import authorize_count_plan

        authorize_count_plan(session, scope, plan_id)
    if plan.state != "counting":
        raise CountError(f"plan {plan.plan_no} is {plan.state}; it cannot be assigned")
    if not assignee or not assignee.strip():
        raise ValidationError("盘点任务须指定被分派人。")
    person = _active_counter(session, assignee.strip(), plan.id)
    plan.assigned_to = person.code
    plan.assigned_by = actor
    plan.assigned_at = _now()
    plan.claimed_at = None
    session.flush()
    record_audit(
        session, action="count.task_assigned", entity_type="count_plan", entity_id=plan.id,
        actor_id=actor, metadata={"plan_no": plan.plan_no, "assignee": person.code})
    return plan


def claim_count_task(session: Session, plan_id: int, *, actor: str,
                     scope=None) -> CountPlan:
    """The assigned (or any authorised) counter takes the task over; identity is the caller."""
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    acquire_admin_lock(session)
    acquire_scope_lock(session, plan.warehouse_id)
    session.expire_all()
    plan = session.get(CountPlan, plan_id)
    if scope is not None:
        from factoryflow.security.authorization import authorize_count_plan

        authorize_count_plan(session, scope, plan_id)
    if plan.state != "counting":
        raise CountError(f"plan {plan.plan_no} is {plan.state}; it cannot be claimed")
    _active_counter(session, actor, plan.id)
    if plan.assigned_to is None:
        plan.assigned_to = actor
        plan.assigned_by = actor
        plan.assigned_at = _now()
    elif plan.assigned_to != actor:
        raise ConflictError(f"盘点任务已分派给 {plan.assigned_to}，不能由他人认领。")
    if plan.claimed_at is None:
        plan.claimed_at = _now()
        record_audit(
            session, action="count.task_claimed", entity_type="count_plan",
            entity_id=plan.id, actor_id=actor, metadata={"plan_no": plan.plan_no})
    session.flush()
    return plan


# ---------------------------------------------------------------------------
# blind execution worklist and progress / accuracy
# ---------------------------------------------------------------------------


def _mask_identity(session: Session, identity_id: int | None) -> dict[str, Any]:
    from factoryflow.domain.masterdata import Lot, Serial

    if identity_id is None:
        return {"identity_id": None, "product_id": None, "sku": None, "product_name": None,
                "lot_code": None, "serial_no": None, "quality_status": None, "hu_code": None}
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        return {"identity_id": identity_id, "product_id": None, "sku": None,
                "product_name": None, "lot_code": None, "serial_no": None,
                "quality_status": None, "hu_code": None}
    product = session.get(Product, identity.product_id)
    lot = session.get(Lot, identity.lot_id) if identity.lot_id else None
    serial = session.get(Serial, identity.serial_id) if identity.serial_id else None
    container = session.get(HandlingUnit, identity.hu_id) if identity.hu_id else None
    return {
        "identity_id": identity.id,
        "product_id": identity.product_id,
        "sku": product.sku if product else None,
        "product_name": product.name if product else None,
        "lot_code": lot.code if lot is not None else None,
        "serial_no": serial.serial_no if serial is not None else None,
        "quality_status": identity.quality_status,
        "hu_code": container.code if container is not None else None,
    }


def finding_identities(session, *, scope, actor, plan_id, location_id, sku, offset):
    """实物发现只查身份档案。不能从候选项或排序推断账面数量、差异或在库位置。"""
    from factoryflow.domain.masterdata import Lot, Owner, Serial
    from factoryflow.security.authorization import authorize_count_plan

    if not plan_id or not location_id or not sku.strip():
        raise ValidationError("请选择计划内库位并填写现场物料编码。")
    plan = authorize_count_plan(session, scope, plan_id)
    if (plan.state != "counting" or plan.recovery_issue or not actor
            or (plan.assigned_to and plan.assigned_to != actor)):
        raise CountError("当前计划不可由您录入，请核对状态和分派。")
    if not session.scalar(select(CountScope.id).where(
            CountScope.plan_id == plan.id, CountScope.location_id == location_id,
            CountScope.state == "active")):
        raise CountError("请选择本计划内有效库位。")
    i = InventoryIdentity
    stmt = (select(i.id.label("identity_id"), Product.sku, Owner.code.label("owner"),
                   Lot.code.label("lot"), Serial.serial_no.label("serial"),
                   HandlingUnit.code.label("hu"), i.quality_status.label("quality"), i.uom)
            .join(Product, Product.id == i.product_id).join(Owner, Owner.id == i.owner_id)
            .outerjoin(Lot, Lot.id == i.lot_id).outerjoin(Serial, Serial.id == i.serial_id)
            .outerjoin(HandlingUnit, HandlingUnit.id == i.hu_id)
            .where(Product.sku == sku.strip(), or_(i.hu_id.is_(None),
                   (HandlingUnit.location_id == location_id) & (HandlingUnit.warehouse_id == plan.warehouse_id))))
    if not scope.is_global:
        stmt = stmt.where(i.owner_id.in_(scope.owner_ids))
    if plan.scope_kind == "product":
        stmt = stmt.where(i.product_id == plan.product_id)
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = session.execute(stmt.order_by(i.id).offset(offset).limit(25)).mappings()
    return {"identities": [dict(r) for r in rows], "total": total}


def count_worklist(session: Session, *, plan_id: int | None, scope,
                   location_id: int | None = None, only_pending: bool = False,
                   actor: str | None = None) -> dict[str, Any]:
    """The counter's execution view. Blind by construction: no book quantity, no delta.

    The execution interface and the contracts behind it must not reveal the book figure or
    anything a difference could be derived from before the observation is recorded. Without
    `plan_id` it lists the counting plans the caller may work on (not yet finished).
    """
    if scope is None:
        raise ValidationError("count worklist needs a verified data scope")
    from factoryflow.security.authorization import authorize_count_plan
    from factoryflow.security import ScopeViolation

    if plan_id is None:
        candidates = session.scalars(select(CountPlan).where(
            CountPlan.state == "counting").order_by(CountPlan.id.desc())).all()
        plans = []
        for candidate in candidates:
            try:
                authorize_count_plan(session, scope, candidate.id)
            except ScopeViolation:
                continue
            items = session.scalars(select(CountItem).where(
                CountItem.plan_id == candidate.id)).all()
            plans.append({
                "id": candidate.id, "plan_no": candidate.plan_no,
                "state": candidate.state, "assigned_to": candidate.assigned_to,
                "claimed_at": str(candidate.claimed_at) if candidate.claimed_at else None,
                "expected_items": len(items),
                "counted_items": sum(1 for row in items if row.state == "counted"),
                "pending_items": sum(1 for row in items if row.state == "pending"),
                "mine": bool(actor and candidate.assigned_to == actor),
            })
        return {"plans": plans}

    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    authorize_count_plan(session, scope, plan_id)

    items_stmt = select(CountItem).where(CountItem.plan_id == plan.id)
    if location_id is not None:
        items_stmt = items_stmt.where(CountItem.location_id == location_id)
    if only_pending:
        items_stmt = items_stmt.where(CountItem.state == "pending")
    items = session.scalars(items_stmt.order_by(CountItem.location_id, CountItem.id)).all()
    all_items = session.scalars(
        select(CountItem).where(CountItem.plan_id == plan.id)).all()
    locations = {row.id: row for row in session.scalars(
        select(Location).where(Location.id.in_(
            {item.location_id for item in all_items} | ({location_id} if location_id else set()))))}
    if not actor:
        raise ValidationError("盲盘明细必须使用登录账号。")
    active_results = session.scalars(
        select(CountResult).where(CountResult.plan_id == plan.id,
                                  CountResult.counted_by == actor,
                                  CountResult.state == "counted")).all()
    by_key = {(row.location_id, row.identity_id): row for row in active_results}

    def _result_view(result: CountResult | None) -> dict[str, Any] | None:
        if result is None:
            return None
        return {"result_id": result.id, "counted_qty": str(result.counted_qty),
                "uom": result.uom, "round": result.round,
                "evidence_ref": result.evidence_ref, "counted_by": result.counted_by,
                "created_at": str(result.created_at) if result.created_at else None}

    rows = []
    for item in items:
        location = locations.get(item.location_id)
        row = {"item_id": item.id, "location_id": item.location_id,
               "location_code": location.code if location else None,
               "state": item.state,
               "uom": item.uom,
               "result": _result_view(by_key.get((item.location_id, item.identity_id)))}
        row.update(_mask_identity(session, item.identity_id))
        rows.append(row)
    expected_keys = {(item.location_id, item.identity_id) for item in all_items}
    found = []
    for result in active_results:
        key = (result.location_id, result.identity_id)
        if key in expected_keys or result.identity_id is None:
            continue
        if location_id is not None and result.location_id != location_id:
            continue
        location = locations.get(result.location_id)
        row = {"item_id": None, "location_id": result.location_id,
               "location_code": location.code if location else None,
               "state": "counted", "uom": result.uom, "result": _result_view(result)}
        row.update(_mask_identity(session, result.identity_id))
        found.append(row)

    return {
        "plan": {
            "id": plan.id, "plan_no": plan.plan_no, "state": plan.state,
            "warehouse_id": plan.warehouse_id, "scope_kind": scope_kind_of(plan),
            "policy": plan.policy or "full", "assigned_to": plan.assigned_to,
            "claimed_at": str(plan.claimed_at) if plan.claimed_at else None,
        },
        "progress": {"expected_items": len(all_items),
                     "counted_items": sum(1 for item in all_items if item.state == "counted"),
                     "pending_items": sum(1 for item in all_items if item.state == "pending")},
        "items": rows,
        "found": found,
    }


def count_progress(session: Session, *, plan_id: int, scope) -> dict[str, Any]:
    """Plan progress, waiting queues and accuracy from final effective results only.

    Accuracy counts each counted item once (its final round), never one row per recount,
    and is reported per unit of measure - quantities in different units are never mixed.
    """
    if scope is None:
        raise ValidationError("count progress needs a verified data scope")
    from factoryflow.security.authorization import authorize_count_plan

    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    authorize_count_plan(session, scope, plan_id)
    items = session.scalars(select(CountItem).where(CountItem.plan_id == plan.id)).all()
    active = session.scalars(select(CountResult).where(
        CountResult.plan_id == plan.id, CountResult.state == "counted")).all()
    active_ids = [row.id for row in active]
    variances = session.scalars(select(CountVariance).where(
        CountVariance.plan_id == plan.id)).all()
    active_variances = {row.count_result_id: row for row in variances
                        if row.count_result_id in set(active_ids)}
    adjustments = session.scalars(select(CountAdjustment).where(
        CountAdjustment.plan_id == plan.id)).all()
    active_variance_ids = {row.id for row in active_variances.values()}
    waiting = {
        "recount": sum(1 for row in active_variances.values() if row.state == "rejected"),
        "review": sum(1 for row in active_variances.values() if row.state == "open"),
        "approval": sum(1 for row in active_variances.values() if row.state == "reviewed"),
        "posting": sum(1 for row in adjustments
                       if row.variance_id in active_variance_ids and row.state == "approved"),
    }
    rounds = session.execute(
        select(CountResult.location_id, CountResult.identity_id, func.max(CountResult.round))
        .where(CountResult.plan_id == plan.id).group_by(
            CountResult.location_id, CountResult.identity_id)).all()
    revised = sum(1 for _, _, highest in rounds if int(highest or 0) > 1)
    by_uom: dict[str, list[int]] = {}
    for result in active:
        if result.identity_id is None:
            continue
        variance = active_variances.get(result.id)
        if variance is None:
            continue
        bucket = by_uom.setdefault(variance.uom, [0, 0])
        bucket[0] += 1
        if _dec(variance.delta) == 0:
            bucket[1] += 1
    accuracy = [
        {"uom": uom, "counted_items": total, "accurate_items": accurate,
         "accuracy_percent": f"{(accurate * 100 / total):.2f}" if total else None}
        for uom, (total, accurate) in sorted(by_uom.items())
    ]
    overall = (accuracy[0]["accuracy_percent"]
               if len(accuracy) == 1 else None)
    if plan.state == "cancelled":
        waiting = dict.fromkeys(waiting, 0)
    return {
        "plan_id": plan.id,
        "plan_no": plan.plan_no,
        "state": plan.state,
        "recovery_issue": plan.recovery_issue,
        "progress": {
            "expected_items": len(items),
            "counted_items": sum(1 for item in items if item.state == "counted"),
            "pending_items": sum(1 for item in items if item.state == "pending"),
            "found_items": sum(1 for row in active if row.identity_id is not None
                               and (row.location_id, row.identity_id) not in
                               {(item.location_id, item.identity_id) for item in items}),
            "revised_items": revised,
        },
        "waiting": waiting,
        "accuracy": accuracy,
        "accuracy_percent": overall,
    }


def plan_view(session: Session, plan_id: int) -> dict[str, Any]:
    """Complete evidence view of one plan (for reviewers / managers with count.read)."""
    plan = session.get(CountPlan, plan_id)
    if plan is None:
        raise ValidationError(f"unknown count plan {plan_id}")
    results = session.scalars(
        select(CountResult).where(CountResult.plan_id == plan.id).order_by(CountResult.id)
    ).all()
    variances = session.scalars(
        select(CountVariance).where(CountVariance.plan_id == plan.id).order_by(CountVariance.id)
    ).all()
    adjustments = session.scalars(
        select(CountAdjustment).where(CountAdjustment.plan_id == plan.id).order_by(CountAdjustment.id)
    ).all()
    items = session.scalars(
        select(CountItem).where(CountItem.plan_id == plan.id).order_by(CountItem.id)).all()

    def _stamp(value):
        return str(value) if value is not None else None

    return {
        "id": plan.id,
        "plan_no": plan.plan_no,
        "warehouse_id": plan.warehouse_id,
        "state": plan.state,
        "method": plan.method,
        "scope_kind": scope_kind_of(plan),
        "policy": plan.policy or "full",
        "zone_id": plan.zone_id,
        "product_id": plan.product_id,
        "sample_size": plan.sample_size,
        "assigned_to": plan.assigned_to,
        "assigned_by": plan.assigned_by,
        "assigned_at": _stamp(plan.assigned_at),
        "claimed_at": _stamp(plan.claimed_at),
        "review_threshold": str(plan.review_threshold),
        "note": plan.note,
        "created_at": _stamp(plan.created_at),
        "closed_at": _stamp(plan.closed_at),
        "items": [
            {
                "id": item.id,
                "scope_id": item.scope_id,
                "location_id": item.location_id,
                "identity_id": item.identity_id,
                "product_id": item.product_id,
                "uom": item.uom,
                "state": item.state,
                "empty_location_check": item.identity_id is None,
            }
            for item in items
        ],
        "scopes": [
            {
                "id": s.id,
                "location_id": s.location_id,
                "identity_id": s.identity_id,
                "state": s.state,
                "hold_id": s.hold_id,
                "created_at": _stamp(s.created_at),
                "released_at": _stamp(s.released_at),
            }
            for s in plan.scopes
        ],
        "results": [
            {
                "id": r.id,
                "scope_id": r.scope_id,
                "location_id": r.location_id,
                "identity_id": r.identity_id,
                "book_qty": str(r.book_qty),
                "counted_qty": str(r.counted_qty),
                "uom": r.uom,
                "round": r.round,
                "state": r.state,
                "counted_by": r.counted_by,
                "evidence_ref": r.evidence_ref,
                "command_ref": r.command_ref,
                "created_at": _stamp(r.created_at),
            }
            for r in results
        ],
        "variances": [
            {
                "id": v.id,
                "count_result_id": v.count_result_id,
                "location_id": v.location_id,
                "identity_id": v.identity_id,
                "book_qty": str(v.book_qty),
                "counted_qty": str(v.counted_qty),
                "delta": str(v.delta),
                "uom": v.uom,
                "state": v.state,
                "reason_code": v.reason_code,
                "review_evidence": v.review_evidence,
                "reviewed_by": v.reviewed_by,
                "reviewed_at": _stamp(v.reviewed_at),
                "approval_grant_id": v.approval_grant_id,
                "created_at": _stamp(v.created_at),
            }
            for v in variances
        ],
        "adjustments": [
            {
                "id": a.id,
                "variance_id": a.variance_id,
                "location_id": a.location_id,
                "identity_id": a.identity_id,
                "qty_delta": str(a.qty_delta),
                "uom": a.uom,
                "state": a.state,
                "approval_grant_id": a.approval_grant_id,
                "approved_by": a.approved_by,
                "command_ref": a.command_ref,
                "created_at": _stamp(a.created_at),
                "posted_at": _stamp(a.posted_at) if a.posted_at else None,
            }
            for a in adjustments
        ],
    }


def count_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """E invariants (I-E1..I-E5). Empty list = healthy."""
    problems: list[dict[str, Any]] = []

    # I-E1: a variance's delta is exactly counted − book, and it is derived from
    # the result it points at.
    for variance in session.scalars(select(CountVariance)).all():
        if _dec(variance.delta) != _dec(variance.counted_qty) - _dec(variance.book_qty):
            problems.append(
                {"invariant": "I-E1-delta-mismatch", "count_variance_id": variance.id}
            )
        result = session.get(CountResult, variance.count_result_id)
        if result is not None and (
            _dec(result.book_qty) != _dec(variance.book_qty)
            or _dec(result.counted_qty) != _dec(variance.counted_qty)
        ):
            problems.append(
                {
                    "invariant": "I-E1-variance-detached-from-result",
                    "count_variance_id": variance.id,
                    "count_result_id": result.id,
                }
            )

    # I-E2: one active scope per location, ever.
    duplicates = session.execute(
        select(CountScope.location_id, func.count())
        .where(CountScope.state == "active")
        .group_by(CountScope.location_id)
        .having(func.count() > 1)
    ).all()
    for location_id, count in duplicates:
        problems.append(
            {
                "invariant": "I-E2-overlapping-active-scope",
                "location_id": location_id,
                "count": count,
            }
        )

    # I-E3: a posted adjustment moved exactly its approved delta.
    for adjustment in session.scalars(
        select(CountAdjustment).where(CountAdjustment.state == "posted")
    ).all():
        # Scoped to this adjustment's own posting command: the same identity may
        # be adjusted by several counts over time, and a location-wide sum would
        # report a false mismatch (E-3).
        from factoryflow.domain.models import PostingCommand

        moved = session.scalar(
            select(func.coalesce(func.sum(StockLedger.qty_change), 0))
            .join(PostingCommand, PostingCommand.id == StockLedger.command_id)
            .where(
                PostingCommand.command_ref == f"count-adjust:{adjustment.command_ref}",
                StockLedger.movement_type == "count_adjustment",
            )
        )
        if _dec(moved) != _dec(adjustment.qty_delta):
            problems.append(
                {
                    "invariant": "I-E3-adjustment-ledger-mismatch",
                    "count_adjustment_id": adjustment.id,
                    "approved": str(adjustment.qty_delta),
                    "ledger": str(moved),
                }
            )

    # I-E4: a variance whose adjustment is posted was approved with a grant.
    for adjustment in session.scalars(select(CountAdjustment)).all():
        if not adjustment.approval_grant_id:
            problems.append(
                {
                    "invariant": "I-E4-adjustment-without-grant",
                    "count_adjustment_id": adjustment.id,
                }
            )

    # I-E5: a closed plan leaves no active scope (no orphan freeze).
    for plan in session.scalars(
        select(CountPlan).where(CountPlan.state.in_(("closed", "cancelled")))
    ).all():
        active = session.scalar(
            select(func.count())
            .select_from(CountScope)
            .where(CountScope.plan_id == plan.id, CountScope.state == "active")
        )
        if active:
            problems.append(
                {
                    "invariant": "I-E5-closed-plan-still-frozen",
                    "count_plan_id": plan.id,
                    "active_scopes": active,
                }
            )
    return problems
