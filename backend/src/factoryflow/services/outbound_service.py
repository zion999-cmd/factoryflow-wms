"""Outbound service: demand → allocation → reservation → pick → staging → ship.

The rule this file exists to enforce is that **the five steps are five facts**,
not one status: a plan (allocation), a claim (reservation), a movement (pick), an
ownership record (staging binding) and a consumption (shipment). Each has its own
table, its own state and its own failure mode, so "allocated but not reserved" or
"picked but not attributable" is always observable.

Guarantees the code is written against (P0004.2-D §三/§五):

  * Allocation never changes a balance; only the reservation does (`reserved ↑`).
  * A pick is a conserving BIN → STAGE posting, and the reservation slice moves
    with it, so `reserved` never stays on a location that no longer holds stock.
  * A pick and its `StagingBinding` are written in **one transaction**: stock in
    STAGE without an owner is the defect (`outbound_invariant_violations` I-D6).
  * A shipment may only take stock from STAGE, never more than the binding's
    remaining quantity, and it fulfils the reservation as it goes.
  * Cancelling before a pick releases the claim; cancelling after a pick moves the
    stock back STAGE → BIN as a **movement**, and shipped quantity is never
    treated as returnable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.audit.service import record_audit
from factoryflow.domain.errors import ConflictError, DomainError, IdempotencyConflict, ValidationError
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.masterdata import Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.outbound import (
    OutboundAllocation,
    OutboundAllocationCommand,
    OutboundLine,
    OutboundOrder,
    Shipment,
    ShipmentLine,
    StagingBinding,
)
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import ReservationAllocation, ReservationGroup
from factoryflow.domain.task import SHORT_REASONS, TASK_OPEN, TaskLine, WarehouseTask
from factoryflow.services import hu_service, inventory_service, reservation_service, shelf_life
from factoryflow.services.staging_pack_service import transfer_claim, valid_binding
from factoryflow.services.locks import acquire_scope_lock
from factoryflow.services.task_service import TaskStateError, _now, _task


class OutboundError(DomainError):
    """An outbound rule refused the operation."""

    code = "OUTBOUND_RULE_VIOLATION"


def _allocation_digest(order_id: int, line_nos: list[int] | None,
                       pins: Iterable[tuple[int, str]] = ()) -> str:
    """Canonical payload of one allocation command (lines + named serials)."""
    import hashlib

    payload = (f"{order_id}|{'ALL' if line_nos is None else ','.join(map(str, line_nos))}"
               f"|{','.join(f'{line}:{serial}' for line, serial in sorted(pins))}")
    return hashlib.sha256(payload.encode()).hexdigest()


def product_is_serial(session: Session, product_id: int) -> bool:
    product = session.get(Product, product_id)
    return bool(product is not None and product.serial_controlled)


def _pinned_candidate(session: Session, *, order, line, serial_no: str):
    """The one identity a named serial really is - or a refusal, never a substitution.

    A pin is a promise to the customer: this piece, not "something equivalent". So every
    reason the piece cannot be taken is an error the caller can act on.
    """
    from factoryflow.domain.masterdata import Serial

    serial = session.scalar(select(Serial).where(
        Serial.serial_no == serial_no, Serial.product_id == line.product_id))
    if serial is None:
        other = session.scalar(select(Serial.product_id).where(
            Serial.serial_no == serial_no))
        if other is not None:
            raise ValidationError(
                f"serial {serial_no!r} belongs to another product; it cannot serve "
                f"line {line.line_no} of {order.order_no}")
        raise ValidationError(f"unknown serial {serial_no!r}")

    identities = session.scalars(select(InventoryIdentity).where(
        InventoryIdentity.serial_id == serial.id,
        InventoryIdentity.owner_id == order.owner_id)).all()
    if not identities:
        raise ConflictError(
            f"serial {serial_no!r} is not stock of owner {order.owner_id}; "
            "a named serial cannot be replaced by another piece")

    for identity in identities:
        rows = session.execute(select(StockBalance).where(
            StockBalance.identity_id == identity.id,
            StockBalance.on_hand > 0)).scalars().all()
        for balance in rows:
            location = session.get(Location, balance.location_id)
            if location is None or location.warehouse_id != order.warehouse_id:
                continue
            if identity.quality_status != "AVAILABLE":
                raise ConflictError(
                    f"serial {serial_no!r} is {identity.quality_status}; it is not "
                    "available for allocation")
            from factoryflow.services import masterdata_service as _md

            if not _md.location_is_allocatable(session, location):
                raise ConflictError(
                    f"serial {serial_no!r} sits in {location.code}, which cannot be picked")
            shelf_life.require_identity(session, identity.id, order.warehouse_id, demand=line)
            item = inventory_service.available(
                session, location_id=balance.location_id, identity_id=identity.id)
            if item.allocatable < 1:
                raise ConflictError(
                    f"serial {serial_no!r} has no allocatable quantity left "
                    f"({item.allocatable}); it is reserved or held")
            # Only a *live* claim blocks a new allocation. An order that already shipped
            # (or was cancelled) is history: after a returned piece is released back to
            # AVAILABLE it must be allocatable again.
            from factoryflow.domain.outbound import OutboundOrder

            already = session.scalar(
                select(func.coalesce(func.sum(OutboundAllocation.qty), 0))
                .join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id)
                .join(OutboundOrder, OutboundOrder.id == OutboundLine.order_id)
                .where(OutboundAllocation.identity_id == identity.id,
                       OutboundAllocation.state.in_(("allocated", "reserved", "picked")),
                       OutboundOrder.state.not_in(("shipped", "closed", "cancelled"))))
            if _dec(already) > 0:
                raise ConflictError(
                    f"serial {serial_no!r} is already allocated to another live line")
            return item
    raise ConflictError(
        f"serial {serial_no!r} has no live stock in warehouse {order.warehouse_id}")


def _dec(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


# ---------------------------------------------------------------------------
# ① demand
# ---------------------------------------------------------------------------


def create_outbound_order(
    session: Session,
    *,
    order_no: str,
    warehouse_id: int,
    owner_id: int,
    lines: Iterable[dict[str, Any]],
    partner_id: int | None = None,
    partner_snapshot: dict | None = None,
    customer_ref: str | None = None,
    promised_at: datetime | None = None,
    priority: str = "normal",
    dispatch_mode: str = "direct",
    staging_location_id: int | None = None,
    note: str | None = None,
    actor: str = "system",
    responsible: str | None = None,
) -> OutboundOrder:
    if not order_no or len(order_no) > 64:
        raise ValidationError("order_no is required and must be ≤ 64 characters")
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if session.scalar(select(OutboundOrder).where(OutboundOrder.order_no == order_no)):
        raise ConflictError(f"outbound order {order_no!r} already exists")
    if staging_location_id is not None:
        _assert_staging_location(session, staging_location_id, warehouse_id)

    if promised_at is not None and promised_at.utcoffset() is None:
        raise ValidationError("承诺发运时间需要明确时区。")
    if priority not in ("normal", "urgent"):
        raise ValidationError("请选择普通或紧急优先级。")
    if dispatch_mode not in ("direct", "checked"):
        raise ValidationError("请选择直接发运或现场复核装车。")
    order = OutboundOrder(
        dispatch_mode=dispatch_mode,
        promised_at=promised_at, priority=priority,
        created_by=actor, responsible=responsible or actor,
        order_no=order_no,
        warehouse_id=warehouse_id,
        owner_id=owner_id,
        partner_id=partner_id, partner_snapshot=partner_snapshot,
        customer_ref=customer_ref,
        staging_location_id=staging_location_id,
        state="open",
        note=note,
    )
    session.add(order)
    session.flush()
    seq = 0
    for item in lines:
        seq += 1
        line_no = item.get("line_no") or seq
        product = session.get(Product, item["product_id"])
        if product is None:
            raise ValidationError(f"unknown product {item['product_id']}")
        qty = _dec(item["qty"])
        validate_stock_quantity(product, qty, item.get("uom"))
        if qty <= 0:
            raise ValidationError(f"qty must be positive, got {qty}")
        session.add(
            OutboundLine(
                order_id=order.id,
                line_no=line_no,
                product_id=item["product_id"],
                qty=qty, short_qty=qty,
                uom=item.get("uom") or product.uom,
                lot_code=item.get("lot_code"),
                min_remaining_days=shelf_life.minimum_for(product, item.get("min_remaining_days", 0)),
                state="open",
            )
        )
    session.flush()
    record_audit(
        session,
        action="outbound.created",
        entity_type="outbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order_no, "lines": seq},
    )
    return order


def _assert_staging_location(session: Session, location_id: int, warehouse_id: int) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != warehouse_id:
        raise OutboundError(f"staging location {location.code} is in another warehouse")
    kind = (location.kind or "").lower()
    if kind not in ("staging", "dock"):
        raise OutboundError(
            f"location {location.code} is a {kind!r} location; picked stock waits in "
            "a staging location"
        )
    zone = session.get(Zone, location.zone_id) if location.zone_id else None
    if zone is not None and zone.promisable:
        raise OutboundError(
            f"staging location {location.code} belongs to a promisable zone; staged "
            "stock must never be allocatable to another order (CAP-OUT-010)"
        )
    return location


# ---------------------------------------------------------------------------
# ② allocation — a plan, no stock change
# ---------------------------------------------------------------------------


def _lock_order(session, order, scope):
    """同一仓库串行核实订单、资源与当前阶段。"""
    warehouse, owner = order.warehouse_id, order.owner_id
    if scope is not None:
        scope.assert_warehouse(warehouse)
        scope.assert_owner(owner)
    session.flush()
    acquire_scope_lock(session, warehouse)
    session.expire_all()
    if (order.warehouse_id, order.owner_id) != (warehouse, owner):
        raise ConflictError("单据归属已变化，请重新核实。")
    if scope is not None:
        from factoryflow.security.authorization import authorize_outbound_resources

        authorize_outbound_resources(session, scope, order_id=order.id)


def _unreserved_plans(session, order):
    # 同单重复物料行共享候选池。本表仅是计划，其他单据的承诺由库存可分配量处理。
    return {(location, identity): _dec(qty) for location, identity, qty in session.execute(
        select(OutboundAllocation.location_id, OutboundAllocation.identity_id,
               func.sum(OutboundAllocation.qty)).join(OutboundLine)
        .where(OutboundLine.order_id == order.id, OutboundAllocation.state == "allocated")
        .group_by(OutboundAllocation.location_id, OutboundAllocation.identity_id))}


def allocate_order(
    session: Session,
    *,
    order_id: int,
    command_ref: str,
    lines: Iterable[int] | None = None,
    serial_pins: Iterable[tuple[int, str]] | None = None,
    wave_zones=(),
    dock=None,
    actor: str = "system",
    scope=None,
) -> dict[str, Any]:
    """Decide which stock this demand will use. Never touches a balance.

    A repeated command returns its original allocations. New commands may
    cover only unmet demand, excluding unreserved plans on the same order.
    """
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    if order.state in ("shipped", "closed", "cancelled"):
        raise TaskStateError(f"outbound order {order.order_no} is {order.state}")

    _lock_order(session, order, scope)
    # Idempotency is a property of the *command*: one command may create several
    # allocations (60 from one bin, 40 from another), so it cannot live on a row.
    line_filter = sorted(set(lines)) if lines is not None else None
    pins = [(int(line_no), str(serial)) for line_no, serial in (serial_pins or ())]
    digest = _allocation_digest(order.id, line_filter, pins)
    if dock is not None:
        import hashlib
        source, amount = dock
        if not scope or not line_filter or len(line_filter) != 1 or pins or wave_zones:
            raise ValidationError("越库须明确一行出库需求及实收来源。")
        digest = hashlib.sha256(f"{digest}|dock:{source.id}:{amount}".encode()).hexdigest()
    command = session.scalar(
        select(OutboundAllocationCommand).where(
            OutboundAllocationCommand.command_ref == command_ref
        )
    )
    if command is not None:
        if command.payload_hash.startswith("legacy:"):
            raise IdempotencyConflict(
                command_ref,
                "this command predates payload tracking; issue a new command_ref "
                "instead of replaying it",
            )
        if command.payload_hash != digest:
            raise IdempotencyConflict(
                command_ref,
                "the same command_ref was already used with a different payload",
            )
        return {
            "order_id": order.id,
            "replayed": True,
            "allocations": [
                {
                    "id": a.id,
                    "order_line_id": a.order_line_id,
                    "identity_id": a.identity_id,
                    "location_id": a.location_id,
                    "qty": str(a.qty),
                    "state": a.state,
                }
                for a in session.scalars(
                    select(OutboundAllocation).where(
                        OutboundAllocation.command_ref == command_ref
                    )
                ).all()
            ],
            "short": str(
                sum((_dec(ln.short_qty) for ln in order.lines), Decimal(0))
            ),
        }

    known_lines = {line.line_no for line in order.lines}
    if line_filter is not None and (not line_filter or not set(line_filter) <= known_lines):
        raise ValidationError("请选择本单的有效需求行。")
    if line_filter is not None and any(n not in line_filter for n, _ in pins):
        raise ValidationError("指定序列的需求行不在本次分配范围内。")
    unknown = sorted({line_no for line_no, _serial in pins} - known_lines)
    if unknown:
        raise ValidationError(
            f"serial pins name lines {unknown} that this order does not have")

    from factoryflow.services.document_review_service import guard_release

    guard_release(session, "outbound", order, actor, scope)
    session.add(
        OutboundAllocationCommand(
            command_ref=command_ref,
            outbound_order_id=order.id,
            payload_hash=digest,
            allocations=0,
        )
    )
    wanted_lines = set(line_filter) if line_filter is not None else None
    planned = _unreserved_plans(session, order)
    created: list[OutboundAllocation] = []

    for line in order.lines:
        if wanted_lines is not None and line.line_no not in wanted_lines:
            continue
        already = session.scalar(
            select(func.coalesce(func.sum(OutboundAllocation.qty), 0)).where(
                OutboundAllocation.order_line_id == line.id,
                OutboundAllocation.state != "released",
            )
        )
        if _dec(already) != _dec(line.allocated_qty):
            raise ConflictError("当前需求与有效分配不符，请先核对单据。")
        need = _dec(line.qty) - _dec(line.allocated_qty)
        if need <= 0:
            continue

        pinned = [(line_no, serial) for line_no, serial in pins if line_no == line.line_no]
        if pinned and not product_is_serial(session, line.product_id):
            raise ValidationError(
                f"line {line.line_no} names serials but its product is not serial controlled")
        if len(pinned) > need:
            raise ValidationError(
                f"line {line.line_no} names {len(pinned)} serials but only needs {need}")
        for _line_no, serial_no in pinned:
            item = _pinned_candidate(session, order=order, line=line, serial_no=serial_no)
            session.add(
                OutboundAllocation(
                    order_line_id=line.id,
                    identity_id=item.identity_id,
                    location_id=item.location_id,
                    hu_id=(session.get(InventoryIdentity, item.identity_id).hu_id
                           if item.identity_id else None),
                    qty=Decimal(1),
                    uom=line.uom,
                    state="allocated",
                    command_ref=command_ref,
                )
            )
            session.flush()
            planned[(item.location_id, item.identity_id)] = Decimal(1)
            need -= Decimal(1)
            line.allocated_qty = _dec(line.allocated_qty) + Decimal(1)

        route_basis = {}
        if dock is not None:
            from factoryflow.services.crossdock import candidate
            candidates = [candidate(session, scope, order, line, source, amount)]
        else:
            candidates = inventory_service.candidates(
                session,
                warehouse_id=order.warehouse_id,
                product_id=line.product_id,
                qty=need + sum(planned.values(), Decimal(0)),
                owner_id=order.owner_id,
                lot_code=line.lot_code, demand=line, wave_zones=wave_zones, route_basis=route_basis,
            )
        for candidate in candidates:
            if need <= 0:
                break
            key = (candidate.location_id, candidate.identity_id)
            left = candidate.allocatable - planned.get(key, Decimal(0))
            take = min(left, need)
            if dock is not None:
                if take < amount:
                    raise ConflictError("可分配量或订单余量不足，请重新核实。")
                take = amount
            if take <= 0:
                continue
            identity = session.get(InventoryIdentity, candidate.identity_id)
            session.add(
                OutboundAllocation(
                    order_line_id=line.id,
                    identity_id=candidate.identity_id,
                    location_id=candidate.location_id,
                    dock_demand_id=source.id if dock is not None else None,
                    hu_id=identity.hu_id if identity else None,
                    qty=take,
                    uom=line.uom,
                    state="allocated",
                    command_ref=command_ref,
                )
            )
            created.append(candidate)  # type: ignore[arg-type]
            planned[key] = planned.get(key, Decimal(0)) + take
            need -= take
        allocated_now = _dec(line.qty) - _dec(line.allocated_qty) - need
        if allocated_now > 0 and route_basis:
            from factoryflow.services import strategy_evidence
            strategy_evidence.record(
                session, "allocation_references",
                dict(warehouse_id=order.warehouse_id, owner_id=order.owner_id), actor,
                {"route": route_basis},
                dict(order=order.id, number=order.order_no, line=line.line_no,
                     qty=str(allocated_now), uom=line.uom), product_id=line.product_id)
        line.allocated_qty = _dec(line.allocated_qty) + allocated_now
        line.short_qty = need
        if not line.picked_qty and line.state != "picking":
            line.state = "allocated" if need == 0 else "partially_allocated"

    session.flush()
    for line in order.lines:
        line.short_qty = _dec(line.qty) - _dec(line.allocated_qty)
    short_total = sum((_dec(line.short_qty) for line in order.lines), Decimal(0))
    covered = any(_dec(ln.allocated_qty) > 0 for ln in order.lines)
    fully = all(_dec(ln.short_qty) == 0 for ln in order.lines)
    if order.state in ("open", "partially_allocated", "allocated"):
        order.state = "allocated" if fully else ("partially_allocated" if covered else "open")

    allocations = session.scalars(
        select(OutboundAllocation).where(OutboundAllocation.command_ref == command_ref)
    ).all()
    command = session.scalar(
        select(OutboundAllocationCommand).where(
            OutboundAllocationCommand.command_ref == command_ref
        )
    )
    if command is not None:
        command.allocations = len(allocations)
    record_audit(
        session,
        action="outbound.allocated",
        entity_type="outbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={
            "order_no": order.order_no,
            "allocations": len(allocations),
            "short": str(short_total),
        },
    )
    return {
        "order_id": order.id,
        "state": order.state,
        "short": str(short_total),
        "replayed": False,
        "allocations": [
            {
                "id": a.id,
                "order_line_id": a.order_line_id,
                "identity_id": a.identity_id,
                "location_id": a.location_id,
                "qty": str(a.qty),
                "state": a.state,
            }
            for a in allocations
        ],
    }


# ---------------------------------------------------------------------------
# ③ reservation — the claim (reuses the existing engine, pinned to the plan)
# ---------------------------------------------------------------------------


def reserve_order(
    session: Session,
    *,
    order_id: int,
    command_ref: str,
    scope=None,
    actor: str = "system",
) -> dict[str, Any]:
    """Turn allocations into reservations, pinned to the allocated balance keys.

    Pinning matters: `create_reservation` would otherwise pick stock by FEFO and
    the business allocation would describe a different pallet than the one the
    system reserved. One group per order, one allocation slice per plan row.
    """
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")

    pending = session.scalars(
        select(OutboundAllocation).where(
            OutboundAllocation.state == "allocated",
            OutboundAllocation.order_line_id.in_(
                select(OutboundLine.id).where(OutboundLine.order_id == order.id)
            ),
        )
    ).all()
    if scope is not None:
        # Authorise even when there is nothing to pin: a caller outside the order's
        # scope must not learn or "succeed" (W4-3.2 F03).
        from factoryflow.security.authorization import authorize_outbound_resources

        authorize_outbound_resources(session, scope, order_id=order.id)

    if not pending and scope is None:
        return {"order_id": order.id, "reserved": "0", "replayed": True, "groups": []}

    acquire_scope_lock(session, order.warehouse_id)

    # W4-3.2 F03: authorise the *actual* objects under the lock, after this transaction
    # re-read the pending allocations (row-locked), so a set that grew while we waited is
    # authorised too. Nothing is written before this point.
    pending = session.scalars(
        select(OutboundAllocation)
        .where(
            OutboundAllocation.state == "allocated",
            OutboundAllocation.order_line_id.in_(
                select(OutboundLine.id).where(OutboundLine.order_id == order.id)
            ),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if scope is not None:
        from factoryflow.security.authorization import authorize_outbound_resources

        # Everything this transaction is about to touch is re-read from the database
        # (populate_existing) and then authorised; stale ORM identity-map entries cannot
        # stand in for the current rows.
        session.expire_all()
        order = session.get(OutboundOrder, order_id)
        authorize_outbound_resources(session, scope, order_id=order.id)
        # Re-decided under the lock, not from the pre-lock list.
        pending = [
            row for row in session.scalars(
                select(OutboundAllocation).where(
                    OutboundAllocation.state == "allocated",
                    OutboundAllocation.order_line_id.in_(
                        select(OutboundLine.id).where(OutboundLine.order_id == order.id)
                    ),
                ).with_for_update().execution_options(populate_existing=True)
            ).all()
        ]
        if not pending:
            return {"order_id": order.id, "reserved": "0", "replayed": True, "groups": []}

    groups: list[int] = []
    reserved_total = Decimal(0)
    for allocation in pending:
        line = session.get(OutboundLine, allocation.order_line_id)
        shelf_life.require_identity(session, allocation.identity_id, order.warehouse_id, demand=line)
        group = reservation_service.create_reservation(
            session,
            source_type="outbound_allocation",
            source_id=str(allocation.id),
            source_line=str(line.line_no),
            product_id=line.product_id,
            qty=_dec(allocation.qty),
            uom=allocation.uom,
            command_ref=f"{command_ref}:alloc{allocation.id}",
            owner_id=order.owner_id,
            warehouse_id=order.warehouse_id,
            pins=[
                (allocation.location_id, allocation.identity_id, _dec(allocation.qty))
            ],
        )
        if _dec(group.allocated_qty) != _dec(allocation.qty):
            raise OutboundError(
                f"allocation {allocation.id} asked to reserve {allocation.qty} but only "
                f"{group.allocated_qty} could be pinned; the planned stock is no longer "
                "available"
            )
        allocation.reservation_group_id = group.id
        allocation.state = "reserved"
        reserved_total += _dec(allocation.qty)
        groups.append(group.id)
        record_audit(
            session,
            action="outbound.reserved",
            entity_type="outbound_allocation",
            entity_id=allocation.id,
            actor_id=actor,
            metadata={"group_id": group.id, "qty": str(allocation.qty)},
        )

    for line in order.lines:
        if line.state in ("open", "partially_allocated", "allocated"):
            if _dec(line.short_qty) > 0:
                line.state = "partially_allocated"
            else:
                line.state = "allocated"
    session.flush()
    record_audit(
        session,
        action="outbound.reserved_all",
        entity_type="outbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order.order_no, "qty": str(reserved_total), "groups": groups},
    )
    return {
        "order_id": order.id,
        "reserved": str(reserved_total),
        "replayed": False,
        "groups": groups,
    }



def _move_reservation_slice(
    session: Session,
    *,
    from_location_id: int,
    identity_id: int,
    to_location_id: int,
    qty: Decimal,
    group_id: int | None = None,
    to_identity_id: int | None = None,
) -> int:
    """Move exactly `qty` of reserved stock between two locations.

    `hu_service.relocate_reserved_with_stock` moves whole allocations, which is
    right for a pallet move but wrong for picking: a short pick leaves part of
    the claim behind. Here the affected allocation is **split** — the moved
    quantity becomes a new row at the destination and the source row shrinks by
    the same amount, so the group total (and therefore `allocated_qty`) is
    unchanged while `reserved` follows the stock exactly.

    `group_id` is **required in practice**: two orders may reserve the same
    identity at the same location, and moving "whichever allocation comes first"
    would let order B's pick consume order A's claim (F01).
    """
    if qty <= 0:
        return 0
    moved = 0
    remaining = qty
    stmt = (
        select(ReservationAllocation)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(
            ReservationAllocation.location_id == from_location_id,
            ReservationAllocation.identity_id == identity_id,
            ReservationGroup.state.in_(("open", "partially_fulfilled")),
        )
        .order_by(ReservationAllocation.id)
        .with_for_update()
    )
    if group_id is not None:
        stmt = stmt.where(ReservationAllocation.group_id == group_id)
    rows = session.scalars(stmt).all()
    for alloc in rows:
        if remaining <= 0:
            break
        take = min(_dec(alloc.remaining), remaining)
        if take <= 0:
            continue
        source_balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == from_location_id,
                StockBalance.identity_id == identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        target_identity_id = identity_id if to_identity_id is None else to_identity_id
        target_balance = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == to_location_id,
                StockBalance.identity_id == target_identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if source_balance is None or _dec(source_balance.reserved) < take:
            raise OutboundError(
                f"cannot move {take} of reserved stock from location {from_location_id}: "
                "the balance does not carry that reservation"
            )
        if target_balance is None:
            raise OutboundError(
                f"destination {to_location_id} has no balance row for identity "
                f"{target_identity_id}"
            )
        transfer_claim(session, source=source_balance, target=target_balance,
                       qty=take, piece=alloc)
        moved += take
        remaining -= take
    session.flush()
    if remaining > 0:
        raise OutboundError(
            f"cannot move {qty} of reserved stock from location {from_location_id}: "
            f"the order's own reservation only covers {qty - remaining}"
        )
    return moved


def _picks_the_whole_container(
    session: Session, *, hu_id: int | None, identity_id: int, from_location_id: int,
    qty: Decimal,
) -> bool:
    """True when this pick empties the container: all of its content, all from one place.

    A container is one physical thing (I-B6). Picking all of its content moves the container
    itself and keeps the HU identity; anything less is a split fact - the picked pieces leave
    the container and become loose stock at the staging location.
    """
    if hu_id is None:
        return False
    rows = session.execute(
        select(StockBalance.location_id, StockBalance.identity_id, StockBalance.on_hand)
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.hu_id == hu_id, StockBalance.on_hand > 0)
    ).all()
    if not rows:
        return False
    if {row.location_id for row in rows} != {from_location_id}:
        return False
    total = sum((_dec(row.on_hand) for row in rows), Decimal(0))
    own = sum((_dec(row.on_hand) for row in rows if row.identity_id == identity_id), Decimal(0))
    return total == qty and own == qty


def _staged_identity(session: Session, identity: InventoryIdentity) -> InventoryIdentity:
    """The loose identity that carries the same goods as `identity` (脱托, D0007).

    Picking part of a container takes those pieces out of it: the same owner, product, unit,
    lot, serial and quality, but no container. Resolution reuses the identity rules, so an
    existing loose identity at the staging location is found instead of creating a duplicate.
    """
    from factoryflow.domain.posting import resolve_identity

    labels = inventory_service.identity_labels(session, identity)
    return resolve_identity(
        session,
        product_id=identity.product_id,
        owner_id=identity.owner_id,
        uom=identity.uom,
        lot_code=labels["lot"],
        serial_no=labels["serial"],
        quality_status=identity.quality_status,
        hu_id=None,
    )


# ---------------------------------------------------------------------------
# ④ pick — a conserving BIN → STAGE movement, with the binding in the same tx
# ---------------------------------------------------------------------------


def create_pick_task(
    session: Session,
    *,
    order_id: int,
    staging_location_id: int,
    task_no: str | None = None,
    actor: str = "system",
    scope=None,
) -> WarehouseTask:
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    _lock_order(session, order, scope)
    if order.state in ("cancelled", "closed", "shipped"):
        raise TaskStateError("已结束的出库单不能新建拣货任务。")
    _assert_staging_location(session, staging_location_id, order.warehouse_id)
    if order.staging_location_id is not None and order.staging_location_id != staging_location_id:
        raise ConflictError("请选择单据指定的暂存位。")
    active = select(TaskLine.outbound_allocation_id).join(WarehouseTask).where(
        WarehouseTask.kind == "pick", WarehouseTask.state.in_(TASK_OPEN),
        TaskLine.outbound_allocation_id.is_not(None), TaskLine.state.not_in(("posted", "cancelled")))
    allocations = session.scalars(
        select(OutboundAllocation)
        .join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id)
        .where(
            OutboundLine.order_id == order.id,
            OutboundAllocation.state.in_(("reserved", "allocated")),
            OutboundAllocation.picked_qty < OutboundAllocation.qty,
            OutboundAllocation.id.not_in(active),
        )
        .order_by(OutboundAllocation.id)
    ).all()
    if not allocations:
        raise TaskStateError(f"order {order.order_no} has nothing to pick")
    if scope is not None and any(alloc.state == "allocated" for alloc in allocations):
        raise ConflictError("请先确认预占，再分派拣货。")
    for alloc in allocations:
        shelf_life.require_identity(session, alloc.identity_id, order.warehouse_id,
                                    demand=session.get(OutboundLine, alloc.order_line_id))
    if order.staging_location_id is None:
        order.staging_location_id = staging_location_id

    if task_no is None:
        prior = session.scalar(select(func.count()).select_from(WarehouseTask).where(
            WarehouseTask.kind == "pick", WarehouseTask.source_type == "outbound_order",
            WarehouseTask.source_id == str(order.id)))
        suffix = f"-{order.id}-{prior + 1}" if prior or len(order.order_no) > 59 else ""
        task_no = "PICK-" + order.order_no[:59 - len(suffix)] + suffix
    if session.scalar(select(WarehouseTask.id).where(WarehouseTask.task_no == task_no)):
        raise ConflictError("任务号已使用，请核对现有任务。")
    task = WarehouseTask(
        task_no=task_no,
        kind="pick",
        warehouse_id=order.warehouse_id,
        state="created",
        source_type="outbound_order",
        source_id=str(order.id),
        note=f"pick for {order.order_no}",
    )
    session.add(task)
    session.flush()
    for line_no, allocation in enumerate(allocations, start=1):
        session.add(
            TaskLine(
                task_id=task.id,
                line_no=line_no,
                product_id=session.get(InventoryIdentity, allocation.identity_id).product_id,
                identity_id=allocation.identity_id,
                hu_id=allocation.hu_id,
                qty=_dec(allocation.qty) - _dec(allocation.picked_qty),
                uom=allocation.uom,
                from_location_id=allocation.location_id,
                suggested_location_id=staging_location_id,
                actual_to_location_id=staging_location_id,
                state="pending",
                confirmed_qty=Decimal(0),
                posted_qty=Decimal(0),
                outbound_allocation_id=allocation.id,
            )
        )
        line = session.get(OutboundLine, allocation.order_line_id)
        if not line.shipped_qty:
            line.state = "picking"
    if not any(line.shipped_qty for line in order.lines):
        order.state = "picking"
    session.flush()
    record_audit(
        session,
        action="task.created",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        metadata={"task_no": task.task_no, "kind": "pick", "lines": len(allocations)},
    )
    return task


def _task_line(session: Session, task_id: int, line_no: int):
    from factoryflow.domain.task import TaskLine

    line = session.scalar(select(TaskLine).where(
        TaskLine.task_id == task_id, TaskLine.line_no == line_no))
    if line is None:
        raise ValidationError(f"task {task_id} has no line {line_no}")
    return line


def _assert_pick_reachable(session: Session, line) -> None:
    """A blocked load cannot be picked: the blocker must be moved first (removal task)."""
    if line.hu_id is None:
        return
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.services import stack_service

    hu = session.get(HandlingUnit, line.hu_id)
    if hu is None:
        return
    verdict = stack_service.reachability(session, hu)
    if verdict["state"] == "SHUTTLE_REQUIRED":
        raise OutboundError(
            f"HU {hu.code} sits in device-based storage; picking is not proven"
        )
    if verdict["state"] != "DIRECT":
        raise OutboundError(
            f"HU {hu.code} is blocked ({verdict['state']}) by "
            f"{', '.join(verdict.get('blocker_codes') or ['the load above'])}; "
            "unblock it with a removal task first"
        )


def _assert_serial_scan(session, *, line, evidence, qty: Decimal) -> None:
    """A serialised pick must scan the serial of the piece that is being taken.

    The identity of the task line names one piece, so the scan is not decoration: picking
    "the same SKU" is not the same as picking *that* unit. A missing scan or a scan of a
    different serial is refused before any stock moves (P0005.5 §3.6).
    """
    from factoryflow.domain.masterdata import Serial

    identity = session.get(InventoryIdentity, line.identity_id)
    if identity is None or identity.serial_id is None:
        return
    product = session.get(Product, identity.product_id)
    if product is None or not product.serial_controlled:
        return
    expected = session.scalar(select(Serial.serial_no).where(Serial.id == identity.serial_id))
    scanned = [str(value).strip() for kind, value in evidence if kind == "scan"]
    if not scanned:
        raise OutboundError(
            f"a serialised pick needs a scan of {expected!r}; none was recorded")
    if scanned != [expected]:
        raise OutboundError(
            f"scanned {scanned} but the allocated piece is {expected!r}")


def confirm_pick_line(
    session: Session,
    *,
    task_id: int,
    line_no: int,
    qty: Decimal | str | None = None,
    evidence: Iterable[tuple[str, str]] = (),
    actor: str = "system",
    device: str | None = None,
    note: str | None = None,
    short_reason: str | None = None,
    actor_type: str = "service",
    scope=None,
) -> dict[str, Any]:
    """Record the physical pick. Still no stock movement (CAP-TASK-003 rule)."""
    from factoryflow.domain.task import TaskEvidence, TaskExecution

    task = _task(session, task_id)
    if task.kind != "pick":
        raise TaskStateError(f"task {task.task_no} is a {task.kind} task")
    if task.state in ("posted", "closed", "cancelled", "abandoned"):
        raise TaskStateError(f"task {task.task_no} is {task.state}; cannot confirm")
    _line = _task_line(session, task_id, line_no)
    _assert_pick_reachable(session, _line)
    if scope is not None:
        from factoryflow.security.authorization import (
            authorize_task,
            authorize_task_outbound_resources,
        )

        acquire_scope_lock(session, task.warehouse_id)
        session.expire_all()
        task = _task(session, task_id)
        if task.state in ("posted", "closed", "cancelled", "abandoned"):
            raise TaskStateError(f"task {task.task_no} is {task.state}; cannot confirm")
        # Whole-task authorisation (lines, identities, HUs, source and both targets)
        # plus the outbound resource chain (W4-3-ADMIT A).
        authorize_task(session, scope, task)
        line = session.scalar(
            select(TaskLine).where(TaskLine.task_id == task_id, TaskLine.line_no == line_no)
        )
        if line is None:
            raise ValidationError(f"task {task.task_no} has no line {line_no}")
        authorize_task_outbound_resources(session, scope, task)
    if task.kind != "pick" or task.state not in ("created", "assigned", "in_progress", "partially_posted", "confirmed"):
        raise TaskStateError("请先恢复拣货任务，再确认现场数量。")
    line = session.scalar(
        select(TaskLine).where(TaskLine.task_id == task_id, TaskLine.line_no == line_no)
    )
    if line is None:
        raise ValidationError(f"task {task_id} has no line {line_no}")
    if line.state in ("confirmed", "posted", "cancelled"):
        raise TaskStateError(f"line {line_no} is {line.state}")

    picked = _dec(qty) if qty is not None else _dec(line.qty)
    if picked <= 0:
        raise ValidationError("picked quantity must be positive")
    if picked > _dec(line.qty):
        raise OutboundError(
            f"line {line_no} may pick at most {line.qty}; short picking is allowed, "
            "over-picking needs a new allocation"
        )

    _assert_pick_reachable(session, line)
    allocation = None
    if line.outbound_allocation_id is not None:
        allocation = session.get(OutboundAllocation, line.outbound_allocation_id)
        if (allocation is None or allocation.state == "released" or
                session.get(OutboundLine, allocation.order_line_id).order.state in ("shipped", "closed", "cancelled")):
            raise TaskStateError("原单或分配已结束，请核实任务来源。")
    shelf_life.require_identity(session, line.identity_id, task.warehouse_id,
                                demand=session.get(OutboundLine, allocation.order_line_id) if allocation else None)
    if short_reason is not None and (short_reason not in SHORT_REASONS or picked == line.qty):
        raise ValidationError("只有短拣时可以填写短拣原因。")
    if picked < line.qty and short_reason is None:
        short_reason = "unknown"
    evidence = list(evidence)
    _assert_serial_scan(session, line=line, evidence=evidence, qty=picked)
    line.confirmed_qty = picked
    line.confirmed_at = _now()
    line.state = "confirmed"
    execution = TaskExecution(
        short_reason=short_reason,
        task_line_id=line.id,
        kind="confirm",
        actor=actor,
        device=device,
        qty=picked,
        from_location_id=line.from_location_id,
        to_location_id=line.actual_to_location_id,
        note=note,
    )
    session.add(execution)
    session.flush()
    for kind, value in evidence:
        session.add(TaskEvidence(execution_id=execution.id, kind=kind, value=value, actor=actor))
    if all(ln.state in ("confirmed", "posted") for ln in task.lines):
        task.state = "confirmed"
        task.confirmed_at = task.confirmed_at or _now()
    session.flush()
    record_audit(
        session,
        action="task.line_confirmed",
        entity_type="task_line",
        entity_id=line.id,
        actor_id=actor,
        actor_type=actor_type,
        metadata={"task_no": task.task_no, "line_no": line_no, "qty": str(picked), "short_reason": short_reason},
    )
    return {
        "task_id": task.id,
        "task_state": task.state,
        "line_no": line_no,
        "line_state": line.state,
        "confirmed_qty": str(picked),
        "posted": False,
    }


def post_pick_task(
    session: Session, task_id: int, *, actor: str = "system", scope=None, actor_type: str = "service"
) -> dict[str, Any]:
    """Move picked stock BIN → STAGE and bind it to its outbound line.

    One transaction: the conserving posting, the reservation relocation and the
    `StagingBinding`. If any of the three fails, none of them exists.
    """
    task = _task(session, task_id)
    if task.kind != "pick":
        raise TaskStateError(f"task {task.task_no} is not a pick task")
    actionable = [ln for ln in task.lines if ln.state == "confirmed"]
    if not actionable:
        raise TaskStateError(f"task {task.task_no} has no confirmed line")

    acquire_scope_lock(session, task.warehouse_id)

    # W4-3.2 F03: re-read and authorise the real resource set under the lock, before
    # any posting or reservation change.
    if scope is not None:
        from factoryflow.security.authorization import (
            authorize_task,
            authorize_task_outbound_resources,
        )

        session.expire_all()
        task = _task(session, task_id)
        actionable = [ln for ln in task.lines if ln.state == "confirmed"]
        if not actionable:
            raise TaskStateError(f"task {task.task_no} has no confirmed line")
        authorize_task(session, scope, task)
        authorize_task_outbound_resources(session, scope, task)

    if task.kind != "pick" or task.state not in ("confirmed", "partially_posted", "created", "assigned", "in_progress"):
        raise TaskStateError("请先恢复拣货任务，再执行过账。")
    touched = set()
    posted: list[dict[str, Any]] = []
    for line in actionable:
        allocation = (
            session.get(OutboundAllocation, line.outbound_allocation_id)
            if line.outbound_allocation_id is not None
            else None
        )
        qty = _dec(line.confirmed_qty)
        if allocation is not None:
            parent = session.get(OutboundLine, allocation.order_line_id).order
            if parent.state in ("closed", "cancelled", "shipped") or allocation.state == "released":
                raise ConflictError("原出库单或分配已结束，不可过账。")
            if qty > _dec(allocation.qty) - _dec(allocation.picked_qty):
                raise ConflictError("实拣超过本次分配尚未拣出的数量。")
            touched.add(parent)
        identity = session.get(InventoryIdentity, line.identity_id)
        shelf_life.require_identity(session, line.identity_id, task.warehouse_id,
                                    demand=session.get(OutboundLine, allocation.order_line_id) if allocation else None)
        staging_id = line.actual_to_location_id or line.suggested_location_id
        if staging_id is None:
            raise OutboundError(f"task {task.task_no} has no staging destination")
        staging = session.get(Location, staging_id)
        if staging is None:
            raise ValidationError(f"unknown location {staging_id}")

        # What physically arrives at the stage: a whole container travels as itself; a part
        # taken out of a container arrives as loose stock. The split is a real identity, not
        # the same container reported in two places (I-B6).
        if line.hu_id is not None:
            # A nested container cannot be picked in part or moved out of its parent by a pick
            # line: un-nest it with its own operation first.
            source_hu = session.get(HandlingUnit, line.hu_id)
            if source_hu is not None and (
                    source_hu.parent_hu_id is not None
                    or hu_service.descendants(session, source_hu)):
                raise OutboundError(
                    f"容器 {source_hu.code} 处于嵌套关系中，请先解除嵌套后再拣货。")
        whole_container = _picks_the_whole_container(
            session, hu_id=line.hu_id, identity_id=identity.id,
            from_location_id=line.from_location_id, qty=qty)
        staged = identity
        if line.hu_id is not None and not whole_container:
            staged = _staged_identity(session, identity)
        common = dict(
            product_id=identity.product_id,
            uom=line.uom,
            movement_type="pick",
            actor=actor,
            note=f"pick {task.task_no}",
            task_ref=task.task_no,
        )
        posting = [
            PostingLine(location_id=line.from_location_id, qty_change=-qty,
                        identity_id=identity.id, hu_id=line.hu_id, **common),
            PostingLine(location_id=staging_id, qty_change=qty,
                        identity_id=staged.id, hu_id=staged.hu_id, **common),
        ]
        movement = post(
            session,
            command_ref=f"pick:{task.task_no}:{line.line_no}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
            conserving=True,
        )
        if allocation is None or allocation.reservation_group_id is None:
            raise OutboundError(
                f"pick line {line.line_no} has no outbound allocation/reservation; "
                "refusing to fall back to a global reservation search"
            )
        moved_reserved = _move_reservation_slice(
            session,
            from_location_id=line.from_location_id,
            identity_id=identity.id,
            to_location_id=staging_id,
            qty=qty,
            group_id=allocation.reservation_group_id,
            to_identity_id=staged.id,
        )
        if moved_reserved:
            # The claim follows the stock it protects: the picked quantity is
            # reserved at STAGE, the unpicked remainder stays reserved at BIN.
            record_audit(
                session,
                action="reservation.relocate",
                entity_type="task_line",
                entity_id=line.id,
                actor_id=actor,
                actor_type=actor_type,
                metadata={
                    "qty": str(moved_reserved),
                    "from_location_id": line.from_location_id,
                    "to_location_id": staging_id,
                },
            )

        binding = StagingBinding(
            outbound_line_id=allocation.order_line_id,
            allocation_id=allocation.id,
            identity_id=staged.id,
            hu_id=staged.hu_id,
            # the pick posting that produced this staged stock: the exact proof that a part
            # taken off a container became this loose identity (and for the whole container,
            # the movement that put it at the stage)
            pick_command_id=movement.command_id,
            staging_location_id=staging_id,
            qty=qty,
            shipped_qty=Decimal(0),
            uom=line.uom,
            state="bound",
        )
        session.add(binding)
        if allocation is not None:
            allocation.picked_qty = _dec(allocation.picked_qty) + qty
            if allocation.dock_demand_id:
                from factoryflow.services.crossdock import reconcile_demand
                reconcile_demand(session, allocation, actor)
            allocation.state = "picked" if _dec(allocation.picked_qty) >= _dec(allocation.qty) else "reserved"
            out_line = session.get(OutboundLine, allocation.order_line_id)
            out_line.picked_qty = _dec(out_line.picked_qty) + qty
            out_line.state = "partially_shipped" if out_line.shipped_qty else "staged"

        line.posted_qty = qty
        line.posted_at = _now()
        line.state = "posted"
        session.flush()
        posted.append(
            {
                "line_no": line.line_no,
                "qty": str(qty),
                "from_location_id": line.from_location_id,
                "to_location_id": staging_id,
                "binding_id": binding.id,
            }
        )

    if all(ln.state == "posted" for ln in task.lines):
        task.state = "posted"
        task.posted_at = _now()
    else:
        task.state = "partially_posted"
    for order in touched:
        order.state = "partially_shipped" if any(ln.shipped_qty for ln in order.lines) else "staged"
    session.flush()
    record_audit(
        session,
        action="task.posted",
        entity_type="warehouse_task",
        entity_id=task.id,
        actor_id=actor,
        actor_type=actor_type,
        metadata={"task_no": task.task_no, "kind": "pick", "lines": len(posted)},
    )
    # A pallet picked as a whole physically sits at the stage now, so its position follows
    # its content. A partial pick leaves the content in two locations and is reported by
    # I-B6 instead of being silently teleported.
    for hu_id in {line.hu_id for line in task.lines if line.hu_id is not None}:
        hu = session.get(HandlingUnit, hu_id)
        if hu is None:
            continue
        if not hu_service.contents(session, hu):
            # Everything that was on it has been picked off (for instance every identity of a
            # mixed pallet, one line at a time): the container is empty where it stands.
            hu.status = "empty"
            session.flush()
            continue
        if hu_service.sync_position(session, hu) is None:
            # A container cannot stand in two places: refuse rather than leave a state that
            # only a later inventory check would notice.
            raise OutboundError(
                f"容器 {hu.code} 的内容分布在多个库位，请按整托或拆托处理后再过账。")

    return {"task_id": task.id, "task_state": task.state, "posted_lines": posted}


# ---------------------------------------------------------------------------
# ⑤ shipment — only from STAGE, only what is bound
# ---------------------------------------------------------------------------


def create_shipment(
    session: Session,
    *,
    order_id: int,
    shipment_no: str,
    lines: Iterable[dict[str, Any]],
    carrier_ref: str | None = None,
    note: str | None = None,
    actor: str = "system",
    scope=None,
) -> Shipment:
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    warehouse_id = order.warehouse_id
    acquire_scope_lock(session, warehouse_id)
    session.flush()
    session.expire_all()
    if order.warehouse_id != warehouse_id or order.state in ("closed", "cancelled"):
        raise ConflictError("出库单不可发运，请核对仓库和单据状态。")
    if scope is not None:
        from factoryflow.security.authorization import authorize_outbound_resources

        authorize_outbound_resources(session, scope, order_id=order_id)
    if session.scalar(select(Shipment).where(Shipment.shipment_no == shipment_no)):
        raise ConflictError(f"shipment {shipment_no!r} already exists")

    shipment = Shipment(
        shipment_no=shipment_no,
        outbound_order_id=order.id,
        warehouse_id=order.warehouse_id,
        carrier_ref=carrier_ref,
        state="draft",
        note=note,
    )
    session.add(shipment)
    session.flush()
    seq = 0
    seen = set()
    for item in lines:
        seq += 1
        if item["binding_id"] in seen:
            raise ConflictError("同一暂存行不能重复加入发运单。")
        seen.add(item["binding_id"])
        binding = session.get(StagingBinding, item["binding_id"])
        if binding is None:
            raise ValidationError(f"unknown staging binding {item['binding_id']}")
        _assert_binding_belongs(session, binding=binding, order=order)
        try:
            qty = _dec(item["qty"])
        except InvalidOperation:
            raise ValidationError("请核对发运数量。") from None
        if not qty.is_finite() or qty <= 0 or qty.as_tuple().exponent < -4:
            raise ValidationError("shipment qty must be positive with at most four decimals")
        if binding.state == "released":
            raise ConflictError("暂存已释放。")
        if scope is not None and session.scalar(select(ShipmentLine.id).join(Shipment).where(
                ShipmentLine.binding_id == binding.id, Shipment.state == "draft")):
            raise ConflictError("该暂存行已在发运草稿中，请先完成或撤销原草稿。")
        if binding.packing_unit_id is not None:
            from factoryflow.domain.outbound import PackingUnit

            unit = session.get(PackingUnit, binding.packing_unit_id)
            if not unit or unit.state != "sealed" or qty != binding.remaining:
                raise ConflictError("请先封箱，整箱加入发运单。")
            if session.scalar(select(ShipmentLine.id).join(Shipment).where(
                    ShipmentLine.binding_id == binding.id, Shipment.state == "draft")):
                raise ConflictError("该包装已在发运草稿中。")
        if qty > binding.remaining:
            raise OutboundError(
                f"binding {binding.id} has {binding.remaining} left; cannot ship {qty}"
            )
        session.add(
            ShipmentLine(
                shipment_id=shipment.id,
                line_no=seq,
                binding_id=binding.id,
                identity_id=binding.identity_id,
                hu_id=binding.hu_id,
                qty=qty,
                uom=binding.uom,
                state="draft",
            )
        )
    if not seq:
        raise ValidationError("请选择发运货物。")
    session.flush()
    from factoryflow.domain.outbound import PackingUnit
    from factoryflow.services.packing_unit_service import _assert_unit_ships_with

    for packed in session.scalars(select(PackingUnit).join(
            StagingBinding, StagingBinding.packing_unit_id == PackingUnit.id
    ).where(StagingBinding.id.in_(seen))).unique():
        _assert_unit_ships_with(session, unit=packed, shipment=shipment)
    record_audit(
        session,
        action="shipment.created",
        entity_type="shipment",
        entity_id=shipment.id,
        actor_id=actor,
        metadata={"shipment_no": shipment_no, "lines": seq},
    )
    return shipment


def _assert_binding_belongs(
    session: Session,
    *,
    binding: StagingBinding,
    order: OutboundOrder | None,
    line: ShipmentLine | None = None,
) -> None:
    """A shipment may only consume bindings of its own outbound order (F03).

    The binding → outbound line → order chain, the identity and the warehouse are
    all checked: a shipment that names another order's staged pallet would
    otherwise move stock that no document authorises.
    """
    if order is None:
        raise ValidationError("unknown outbound order for this shipment")
    out_line = session.get(OutboundLine, binding.outbound_line_id)
    if out_line is None or out_line.order_id != order.id:
        raise OutboundError(
            f"staging binding {binding.id} belongs to another outbound order; "
            "a shipment cannot consume it"
        )
    if line is not None and line.identity_id != binding.identity_id:
        raise OutboundError(
            f"shipment line {line.line_no} names identity {line.identity_id} but the "
            f"binding holds {binding.identity_id}"
        )
    staging = session.get(Location, binding.staging_location_id)
    if staging is None or staging.warehouse_id != order.warehouse_id:
        raise OutboundError(
            f"binding {binding.id} is staged in another warehouse"
        )


def _prepare_shipment(session: Session, *, shipment: Shipment, order: OutboundOrder) -> list[dict[str, Any]]:
    """Validate the **entire** shipment before any posting (RP-01 W4-1B.1 §B).

    Every line's identity, binding, allocation, reservation group, HU and staging
    location must belong to this one order, and the reservation slices are planned
    once so that two lines cannot count the same remaining quantity twice. Any
    failure raises here - before a single StockLedger row exists.
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity, Location

    if shipment.warehouse_id != order.warehouse_id:
        raise OutboundError(
            f"shipment {shipment.shipment_no} is in warehouse {shipment.warehouse_id}; "
            f"order {order.order_no} is in {order.warehouse_id}"
        )

    # Lock every reservation row this shipment may consume, in id order, once.
    group_ids = sorted(
        {
            allocation.reservation_group_id
            for binding_id in (ln.binding_id for ln in shipment.lines)
            if (binding := session.get(StagingBinding, binding_id)) is not None
            and (
                allocation := session.get(OutboundAllocation, binding.allocation_id)
            )
            is not None
            and allocation.reservation_group_id is not None
        }
    )
    locked: dict[int, Any] = {}
    if group_ids:
        for alloc in session.scalars(
            select(ReservationAllocation)
            .where(ReservationAllocation.group_id.in_(group_ids))
            .order_by(ReservationAllocation.id)
            .with_for_update()
        ).all():
            locked[alloc.id] = alloc

    planned_by_allocation: dict[int, Decimal] = {}
    plan: list[dict[str, Any]] = []

    if not shipment.lines:
        raise ConflictError("空发运单不能过账。")
    for line in shipment.lines:
        binding = session.get(StagingBinding, line.binding_id)
        if binding is None:
            raise ValidationError(f"unknown staging binding {line.binding_id}")
        _assert_binding_belongs(session, binding=binding, order=order, line=line)
        if binding.hu_id is not None:
            hu = session.get(HandlingUnit, binding.hu_id)
            if hu is None or hu.owner_id != order.owner_id or hu.warehouse_id != order.warehouse_id:
                raise OutboundError("the shipment HU does not belong to order")

        identity = session.get(InventoryIdentity, binding.identity_id)
        if identity is None:
            raise OutboundError(
                f"staging binding {binding.id} names identity {binding.identity_id} "
                "that does not exist"
            )
        if identity.owner_id != order.owner_id:
            raise OutboundError(
                f"staging binding {binding.id} holds stock of owner {identity.owner_id}; "
                f"order {order.order_no} belongs to owner {order.owner_id}"
            )

        allocation = session.get(OutboundAllocation, binding.allocation_id)
        if allocation is None:
            raise OutboundError(
                f"staging binding {binding.id} has no outbound allocation"
            )
        out_line = session.get(OutboundLine, binding.outbound_line_id)
        if out_line is None or out_line.order_id != order.id:
            raise OutboundError(
                f"allocation {allocation.id} belongs to another order's line"
            )
        shelf_life.require_identity(session, identity.id, order.warehouse_id, demand=out_line)
        if allocation.order_line_id != out_line.id:
            raise OutboundError(
                f"allocation {allocation.id} is not for outbound line {out_line.line_no}"
            )
        if not valid_binding(session, allocation, binding):
            raise OutboundError(
                f"allocation {allocation.id} holds identity {allocation.identity_id} but "
                f"binding {binding.id} holds {binding.identity_id}"
            )

        group_id = allocation.reservation_group_id
        if group_id is None:
            raise OutboundError(
                f"staging binding {binding.id} has no reservation group; a shipment "
                "must consume its own order's claim"
            )
        group = session.get(ReservationGroup, group_id)
        if (
            group is None
            or group.source_type != "outbound_allocation"
            or str(group.source_id) != str(allocation.id)
        ):
            raise OutboundError(
                f"reservation group {group_id} is not the claim of allocation "
                f"{allocation.id}"
            )
        if group.state not in ("open", "partially_fulfilled"):
            raise OutboundError(
                f"reservation group {group_id} is {group.state}; nothing left to fulfil"
            )

        staging = session.get(Location, binding.staging_location_id)
        if staging is None:
            raise ValidationError(f"unknown location {binding.staging_location_id}")

        qty = _dec(line.qty)
        if qty <= 0:
            raise OutboundError(f"shipment line {line.line_no} has no quantity")
        if qty > _dec(binding.remaining):
            raise OutboundError(
                f"binding {binding.id} has {binding.remaining} unshipped; cannot ship {qty}"
            )

        # Plan this line's slices once; shared allocations are netted across lines.
        slices: list[tuple[int, Decimal]] = []
        remaining = qty
        for alloc in locked.values():
            if alloc.group_id != group_id:
                continue
            if alloc.location_id != binding.staging_location_id:
                continue
            if alloc.identity_id != binding.identity_id:
                continue
            available = _dec(alloc.remaining) - planned_by_allocation.get(alloc.id, Decimal(0))
            take = min(available, remaining)
            if take <= 0:
                continue
            slices.append((alloc.id, take))
            planned_by_allocation[alloc.id] = planned_by_allocation.get(alloc.id, Decimal(0)) + take
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            raise OutboundError(
                f"shipment line {line.line_no} needs {qty} of reserved stock but the "
                f"order's reservation covers only {qty - remaining}"
            )

        if binding.hu_id != line.hu_id or binding.uom != line.uom or binding.state == "released":
            raise ConflictError("发运容器、单位或暂存状态已改变，请重新复核。")
        plan.append(
            {
                "line": line,
                "binding": binding,
                "identity": identity,
                "allocation": allocation,
                "qty": qty,
                "slices": slices,
            }
        )

    if len({item["binding"].id for item in plan}) != len(plan):
        raise ConflictError("发运单重复引用同一暂存行。")
    return plan


def cancel_shipment_draft(session: Session, shipment_id: int, *, reason: str,
                          actor: str, scope, check_revision=None, actor_type="service") -> dict[str, Any]:
    """撤销未过账发运意图。封箱与本单预占均保留。"""
    from factoryflow.domain.outbound import PackingUnit
    from factoryflow.security.authorization import authorize_hu, authorize_outbound_resources

    if not reason.strip():
        raise ValidationError("请填写撤销发运草稿的原因。")
    shipment = session.get(Shipment, shipment_id)
    if not shipment:
        raise ValidationError("未找到发运单。")
    warehouse = shipment.warehouse_id
    scope.assert_warehouse(warehouse)
    acquire_scope_lock(session, warehouse)
    session.flush()
    session.expire_all()
    order = authorize_outbound_resources(
        session, scope, order_id=shipment.outbound_order_id)["order"]
    if warehouse != shipment.warehouse_id or warehouse != order.warehouse_id:
        raise ConflictError("发运仓库不匹配，请刷新。")
    if order.dispatch_mode == "checked" and shipment.state == "draft":
        from factoryflow.services.dispatch_service import require_revision

        event = require_revision(session, shipment, check_revision)
        if event and event.action == "load":
            raise ConflictError("已有装车记录，请先核实卸车并登记原因。")
    if shipment.state == "shipped":
        raise ConflictError("已发运的货物请走退货流程。")
    for line in shipment.lines:
        binding = session.get(StagingBinding, line.binding_id)
        if not binding or line.state == "shipped" or line.hu_id != binding.hu_id:
            raise ConflictError("发运行与暂存状态不一致。")
        _assert_binding_belongs(session, binding=binding, order=order, line=line)
    if shipment.state == "cancelled":
        return {"shipment_id": shipment_id, "state": shipment.state, "replayed": True}
    units = session.scalars(select(PackingUnit).where(PackingUnit.shipment_id == shipment_id)).all()
    for unit in units:
        authorize_hu(session, scope, hu_id=unit.hu_id, expected_owner=order.owner_id,
                     expected_warehouse=warehouse)
        if unit.state != "sealed" or not any(line.hu_id == unit.hu_id for line in shipment.lines):
            raise ConflictError("包装与发运单状态不一致，请先核对。")
    for unit in units:
        unit.shipment_id = None
    for line in shipment.lines:
        line.state = "cancelled"
    shipment.state = "cancelled"
    session.flush()
    record_audit(session, action="shipment.draft_cancelled", entity_type="shipment",
                 entity_id=shipment.id, actor_id=actor, actor_type=actor_type, reason_code="draft_cancelled",
                 metadata={"reason": reason, "order_no": order.order_no,
                           "shipment_no": shipment.shipment_no, "boxes": [u.code for u in units]})
    return {"shipment_id": shipment_id, "state": shipment.state, "replayed": False}


def _authorize_shipment_scope(session, scope, shipment):
    """先核实受影响对象属于调用者可见范围，再判断这些对象是否属于同一订单。"""
    from factoryflow.security import ScopeViolation
    from factoryflow.security.authorization import authorize_hu

    for row in shipment.lines:
        binding = session.get(StagingBinding, row.binding_id)
        if binding is None:
            raise ScopeViolation("invalid shipment binding")
        allocation = session.get(OutboundAllocation, binding.allocation_id)
        if allocation is None:
            raise ScopeViolation("invalid shipment allocation")
        for line_id in {binding.outbound_line_id, allocation.order_line_id}:
            origin = session.get(OutboundLine, line_id).order
            scope.assert_warehouse(origin.warehouse_id)
            scope.assert_owner(origin.owner_id)
        for identity_id in {row.identity_id, binding.identity_id, allocation.identity_id}:
            scope.assert_owner(session.get(InventoryIdentity, identity_id).owner_id)
        for location_id in {binding.staging_location_id, allocation.location_id}:
            scope.assert_warehouse(session.get(Location, location_id).warehouse_id)
        if allocation.reservation_group_id is not None:
            group = session.get(ReservationGroup, allocation.reservation_group_id)
            for piece in group.allocations:
                scope.assert_owner(session.get(InventoryIdentity, piece.identity_id).owner_id)
                scope.assert_warehouse(session.get(Location, piece.location_id).warehouse_id)
        for hu_id in {row.hu_id, binding.hu_id, allocation.hu_id} - {None}:
            authorize_hu(session, scope, hu_id=hu_id)


def ship(session: Session, shipment_id: int, *, actor: str = "system", scope=None,
         check_revision: int | None = None, actor_type: str = "service") -> dict[str, Any]:
    """Consume the staged stock. −q at STAGE only, never from a bin.

    Idempotent: a shipment already `shipped` returns its result without touching
    stock again, and the posting ref is per shipment line.

    W4-1B.1: the whole shipment is validated first (`_prepare_shipment`) and only
    then posted, so one bad line means no line is posted - and a refusal never relies
    on a later rollback.
    """
    shipment = session.get(Shipment, shipment_id)
    if shipment is None:
        raise ValidationError(f"unknown shipment {shipment_id}")
    warehouse = shipment.warehouse_id
    acquire_scope_lock(session, warehouse)
    session.flush()
    session.expire_all()
    if shipment.warehouse_id != warehouse:
        raise ConflictError("发运仓库发生变化，请刷新。")
    if scope is not None:
        from factoryflow.security.authorization import authorize_outbound_resources

        scope.assert_warehouse(warehouse)
        current = session.get(OutboundOrder, shipment.outbound_order_id)
        scope.assert_warehouse(current.warehouse_id)
        scope.assert_owner(current.owner_id)
        if shipment.state != "draft":
            authorize_outbound_resources(session, scope, order_id=current.id)
        else:
            _authorize_shipment_scope(session, scope, shipment)
    # Packaging facts are enforced here too, not only at link time: a sealed box that was
    # never linked, a partial quantity, or mismatched content refuses before any posting.
    from factoryflow.services import packing_unit_service

    if shipment.state == "draft":
        packing_unit_service.assert_shipment_packaging_consistent(
            session, shipment=shipment
        )
    if shipment.state == "shipped":
        return {
            "shipment_id": shipment.id,
            "state": shipment.state,
            "replayed": True,
            "shipped_lines": [],
        }
    if shipment.state == "cancelled":
        raise TaskStateError(f"shipment {shipment.shipment_no} is cancelled")

    order = session.get(OutboundOrder, shipment.outbound_order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {shipment.outbound_order_id}")

    # --- phase 1: validate the whole set (no posting yet) -------------------
    plan = _prepare_shipment(session, shipment=shipment, order=order)
    if scope is not None:
        authorize_outbound_resources(session, scope, order_id=order.id)

    if order.dispatch_mode == "checked":
        from factoryflow.services.dispatch_service import assert_loaded

        assert_loaded(session, shipment, plan, check_revision)

    # --- phase 2: post ------------------------------------------------------
    shipped: list[dict[str, Any]] = []
    for item in plan:
        line = item["line"]
        binding = item["binding"]
        identity = item["identity"]
        qty = item["qty"]
        common = dict(
            product_id=identity.product_id,
            uom=binding.uom,
            movement_type="shipment",
            actor=actor,
            identity_id=identity.id,
            hu_id=binding.hu_id,
            note=f"ship {shipment.shipment_no}",
        )
        posting = [
            PostingLine(location_id=binding.staging_location_id, qty_change=-qty, **common)
        ]
        post(
            session,
            command_ref=f"ship:{shipment.shipment_no}:{line.line_no}",
            payload_hash=compute_payload_hash(posting),
            lines=posting,
        )

        # Fulfil only this binding's own reservation, using the slices planned above.
        for allocation_id, slice_qty in item["slices"]:
            reservation_service.fulfil(
                session, allocation_id=allocation_id, qty=slice_qty,
                warehouse_id=shipment.warehouse_id,
            )

        binding.shipped_qty = _dec(binding.shipped_qty) + qty
        binding.state = (
            "fulfilled"
            if _dec(binding.shipped_qty) >= _dec(binding.qty)
            else "partially_shipped"
        )
        line.state = "shipped"
        allocation = item["allocation"]
        allocation.shipped_qty = _dec(allocation.shipped_qty) + qty
        if _dec(allocation.shipped_qty) >= _dec(allocation.qty):
            allocation.state = "shipped"
            if allocation.dock_demand_id:
                from factoryflow.domain.inbound import PutawayDemand
                from factoryflow.services.flow_receipts import routed
                routed(session, session.get(PutawayDemand, allocation.dock_demand_id), actor, allocation)
        out_line = session.get(OutboundLine, binding.outbound_line_id)
        out_line.shipped_qty = _dec(out_line.shipped_qty) + qty
        out_line.state = (
            "shipped"
            if _dec(out_line.shipped_qty) == _dec(out_line.qty)
            else "partially_shipped"
        )
        shipped.append(
            {
                "line_no": line.line_no,
                "binding_id": binding.id,
                "qty": str(qty),
                "staging_location_id": binding.staging_location_id,
                "binding_state": binding.state,
            }
        )

    shipment.state = "shipped"
    shipment.shipped_at = _now()
    # Box-level traceability: linked packing units follow the shipment state (P0005.2).
    from factoryflow.services import packing_unit_service

    packing_unit_service.mark_shipped(session, shipment=shipment, actor=actor)
    if all(_dec(ln.shipped_qty) == _dec(ln.qty) for ln in order.lines):
        order.state = "shipped"
    else:
        order.state = "partially_shipped"
    session.flush()
    record_audit(
        session,
        action="shipment.shipped",
        entity_type="shipment",
        entity_id=shipment.id,
        actor_id=actor,
        actor_type=actor_type,
        metadata={"shipment_no": shipment.shipment_no, "lines": shipped, "check_revision": check_revision},
    )
    return {
        "shipment_id": shipment.id,
        "state": shipment.state,
        "replayed": False,
        "shipped_lines": shipped,
    }


def close_outbound_order(session: Session, order_id: int, *, actor: str = "system", scope=None) -> OutboundOrder:
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    _lock_order(session, order, scope)
    if order.state != "shipped" or not order.lines or any(
            line.shipped_qty != line.qty or line.picked_qty != line.qty for line in order.lines):
        raise TaskStateError("仍有未履约需求，请补分配、拣货并发运后再关闭。")
    if session.scalar(select(Shipment.id).where(
            Shipment.outbound_order_id == order.id, Shipment.state == "draft")):
        raise ConflictError("请先核对未完成的发运草稿。")
    shipped = dict(session.execute(
        select(StagingBinding.outbound_line_id, func.sum(ShipmentLine.qty))
        .join(ShipmentLine, ShipmentLine.binding_id == StagingBinding.id)
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .where(Shipment.outbound_order_id == order.id, Shipment.state == "shipped",
               ShipmentLine.state == "shipped").group_by(StagingBinding.outbound_line_id)).all())
    if shipped != {line.id: line.qty for line in order.lines}:
        raise ConflictError("发运行与原始需求不一致，请核对后关闭。")
    if session.scalar(select(OutboundAllocation.id).join(OutboundLine).where(
            OutboundLine.order_id == order.id, OutboundAllocation.state.not_in(("shipped", "released")))):
        raise ConflictError("存在未履行的分配，请核对预占。")
    order.state = "closed"
    order.closed_at = _now()
    session.flush()
    record_audit(
        session,
        action="outbound.closed",
        entity_type="outbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order.order_no},
    )
    return order


# ---------------------------------------------------------------------------
# ⑥ cancel / return to bin
# ---------------------------------------------------------------------------


def _cancelled_response(order: OutboundOrder) -> dict[str, Any]:
    """The one idempotent cancellation response, used before and inside the lock."""
    return {
        "order_id": order.id,
        "state": order.state,
        "released_groups": [],
        "returned": [],
        "replayed": True,
    }


def return_split_to_container(
    session: Session, *, binding: StagingBinding, allocation: OutboundAllocation,
    identity: InventoryIdentity, qty: Decimal, actor: str, note: str, command_ref: str,
) -> None:
    """Put pieces that were picked off a container back onto it (conserving, checked).

    A partial pick stages loose stock that came off a pallet. Returning it to the original
    place means returning it to that pallet: the posting is loose -> the container's identity
    at the original location, and the claim follows the stock back onto that identity. The
    container is still checked for sealing, mixing and its load limits.
    """
    from factoryflow.services import equipment_service
    from factoryflow.services.equipment_service import assert_ancestors_allow, assert_mixing_allowed

    from factoryflow.services import stack_service

    hu = session.get(HandlingUnit, allocation.hu_id)
    if hu is None or hu.location_id != allocation.location_id:
        raise ConflictError("原容器已不在原位，请先核对实物或改走退拣。")
    # The container has to be a valid, reachable, unfrozen destination: a sealed unit, a
    # disposable type, a container buried in a stack, or stock that is frozen anywhere on the
    # way cannot silently receive the pieces back.
    hu_service.assert_content_changeable(session, hu)
    equipment_service.assert_hu_type_active(session, hu)
    stack_service.assert_reachable(session, hu)
    assert_mixing_allowed(session, hu=hu, identity_ids=[allocation.identity_id])
    assert_ancestors_allow(session, hu=hu, identity_ids=[allocation.identity_id])
    if hu_service._open_holds_for(session, [hu.id], []):
        raise ConflictError("原容器或其中库存已被冻结，请先处理冻结原因。")
    for location_id, identity_id in (
            (allocation.location_id, allocation.identity_id),
            (binding.staging_location_id, identity.id)):
        row = session.scalar(select(StockBalance).where(
            StockBalance.location_id == location_id, StockBalance.identity_id == identity_id)
            .with_for_update())
        if row is not None and row.held:
            raise ConflictError("实物已冻结，请先处理冻结原因。")
        gate = inventory_service.scope_gate(session, location_id=location_id,
                                            identity_id=identity_id)
        if gate.blocked:
            raise ConflictError("实物或货位已冻结，请先核实冻结原因。")
    common = dict(product_id=identity.product_id, uom=binding.uom,
                  movement_type="pick_reverse", actor=actor, note=note)
    posting = [
        PostingLine(location_id=binding.staging_location_id, qty_change=-qty,
                    identity_id=identity.id, **common),
        PostingLine(location_id=allocation.location_id, qty_change=qty,
                    identity_id=allocation.identity_id, hu_id=allocation.hu_id, **common),
    ]
    post(session, command_ref=command_ref, payload_hash=compute_payload_hash(posting),
         lines=posting, conserving=True)
    _move_reservation_slice(
        session,
        from_location_id=binding.staging_location_id,
        identity_id=identity.id,
        to_location_id=allocation.location_id,
        qty=qty,
        group_id=allocation.reservation_group_id,
        to_identity_id=allocation.identity_id,
    )
    session.flush()
    equipment_service.check_loaded_hu(session, hu)
    hu_service.sync_position(session, hu)


def cancel_outbound_order(
    session: Session,
    order_id: int,
    *,
    reason: str,
    actor: str = "system",
    scope=None,
) -> dict[str, Any]:
    """Give up on the order, honestly separating the three cases.

    * nothing picked → release the claims, no movement
    * picked, not shipped → the stock really is in STAGE, so it goes back to the
      bin with a conserving movement (never by editing history)
    * anything shipped → refuse; that is package F's reversing business
    """
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    if not reason:
        raise ValidationError("a cancellation reason is required")
    if scope is not None:
        # R01: every return path authorises first - an already cancelled order still
        # requires warehouse and owner authority (W4-3.3).
        from factoryflow.security.authorization import authorize_outbound_resources

        authorize_outbound_resources(session, scope, order_id=order.id)

    if order.state == "cancelled":
        # Same shape as the in-lock idempotent return (W4-4 §2.1).
        return _cancelled_response(order)
    if any(_dec(ln.shipped_qty) > 0 for ln in order.lines):
        raise OutboundError(
            f"order {order.order_no} has shipped quantity; a shipment is never "
            "cancelled back into stock — that is a reverse-logistics operation (F)"
        )

    acquire_scope_lock(session, order.warehouse_id)

    # W4-3.2 F03: authorise the resources this cancellation will actually touch, after
    # the lock and with fresh reads; nothing is posted or released before this.
    if scope is not None:
        from factoryflow.security.authorization import authorize_outbound_resources

        session.expire_all()
        order = session.get(OutboundOrder, order_id)
        authorize_outbound_resources(session, scope, order_id=order.id)
        if order.state == "cancelled":
            return _cancelled_response(order)
        if order.state in ("shipped", "closed"):
            raise OutboundError(
                f"order {order.order_no} is {order.state}; cancellation is not an undo"
            )
        # The existing business rule is about quantities, not only the order state:
        # anything already shipped cannot be cancelled (partial shipments included).
        shipped_lines = [
            ln for ln in order.lines if _dec(ln.shipped_qty) > 0
        ]
        if shipped_lines:
            raise OutboundError(
                f"order {order.order_no} has shipped quantity; cancellation cannot undo it"
            )

    if session.scalar(select(StagingBinding.id).join(OutboundLine).where(
            OutboundLine.order_id == order.id, StagingBinding.state == "bound",
            StagingBinding.packing_unit_id.is_not(None))):
        raise ConflictError("仍有已装箱的货物，请先撤装再取消出库单。")

    if scope is not None and session.scalar(select(Shipment.id).where(
            Shipment.outbound_order_id == order.id, Shipment.state == "draft")):
        raise ConflictError("请先撤销发运草稿，再取消出库单。")
    if session.scalar(select(OutboundAllocation.id).join(OutboundLine).where(
            OutboundLine.order_id == order.id,
            OutboundAllocation.dock_demand_id.is_not(None),
            OutboundAllocation.picked_qty > OutboundAllocation.shipped_qty)):
        raise ConflictError("已拣越库实物须先核实并退拣回原月台，才能取消。")
    if session.scalar(select(TaskLine.id).join(WarehouseTask).join(
            OutboundAllocation, OutboundAllocation.id == TaskLine.outbound_allocation_id
        ).join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id).where(
            OutboundLine.order_id == order.id, OutboundAllocation.dock_demand_id.is_not(None),
            WarehouseTask.state.in_(TASK_OPEN), TaskLine.state.not_in(("posted", "cancelled")))):
        raise ConflictError("请先核实并结束在办越库拣货，避免重复上架。")
    released_groups: list[int] = []
    returned: list[dict[str, Any]] = []

    for binding in session.scalars(
        select(StagingBinding)
        .join(OutboundLine, OutboundLine.id == StagingBinding.outbound_line_id)
        .where(OutboundLine.order_id == order.id, StagingBinding.state == "bound")
    ).all():
        allocation = session.get(OutboundAllocation, binding.allocation_id)
        qty = _dec(binding.qty) - _dec(binding.shipped_qty)
        identity = session.get(InventoryIdentity, binding.identity_id)
        source = session.get(Location, binding.staging_location_id)
        if allocation.reservation_group_id is None:
            raise OutboundError(
                f"binding {binding.id} has no reservation group; refusing to return "
                "stock against a global reservation search"
            )
        note = f"cancel {order.order_no}: {reason}"
        if binding.hu_id is None and allocation.hu_id is not None:
            # Pieces taken off a container go back onto it, exactly as in a putback.
            return_split_to_container(
                session, binding=binding, allocation=allocation, identity=identity, qty=qty,
                actor=actor, note=note,
                command_ref=f"pick-reverse:{order.order_no}:{binding.id}")
        else:
            # Put it back where it came from, with a movement, not a bookkeeping edit.
            common = dict(
                product_id=identity.product_id,
                uom=binding.uom,
                movement_type="pick_reverse",
                actor=actor,
                identity_id=identity.id,
                hu_id=binding.hu_id,
                note=note,
            )
            posting = [
                PostingLine(location_id=binding.staging_location_id, qty_change=-qty, **common),
                PostingLine(location_id=allocation.location_id, qty_change=qty, **common),
            ]
            post(
                session,
                command_ref=f"pick-reverse:{order.order_no}:{binding.id}",
                payload_hash=compute_payload_hash(posting),
                lines=posting,
                conserving=True,
            )
            _move_reservation_slice(
                session,
                from_location_id=binding.staging_location_id,
                identity_id=binding.identity_id,
                to_location_id=allocation.location_id,
                qty=qty,
                group_id=allocation.reservation_group_id,
            )
        # A split binding may have siblings. Return them all before releasing the group.
        binding.state = "released"
        returned.append(
            {
                "binding_id": binding.id,
                "qty": str(qty),
                "from_location_id": binding.staging_location_id,
                "to_location_id": allocation.location_id,
                "source_location_code": source.code if source else None,
            }
        )

    for allocation in session.scalars(
        select(OutboundAllocation)
        .join(OutboundLine, OutboundLine.id == OutboundAllocation.order_line_id)
        .where(
            OutboundLine.order_id == order.id,
            OutboundAllocation.state.in_(("allocated", "reserved", "picking", "picked")),
        )
    ).all():
        if allocation.reservation_group_id is not None:
            group = session.get(ReservationGroup, allocation.reservation_group_id)
            if group is not None and group.state in ("open", "partially_fulfilled"):
                reservation_service.release(
                    session,
                    group_id=group.id,
                    command_ref=f"outbound-cancel:{order.order_no}:{allocation.id}",
                )
                released_groups.append(group.id)
        allocation.state = "released"
        if allocation.dock_demand_id:
            from factoryflow.services.crossdock import reconcile_demand
            reconcile_demand(session, allocation, actor)

    for line in order.lines:
        if line.state != "shipped":
            line.state = "cancelled"
    from factoryflow.services.document_review_service import cancel_review

    cancel_review(session, "outbound", order, actor)
    order.state = "cancelled"
    session.flush()
    record_audit(
        session,
        action="outbound.cancelled",
        entity_type="outbound_order",
        entity_id=order.id,
        actor_id=actor,
        reason_code="outbound_cancelled",
        metadata={
            "order_no": order.order_no,
            "reason": reason,
            "returned": returned,
            "released_groups": released_groups,
        },
    )
    return {
        "order_id": order.id,
        "state": order.state,
        "returned": returned,
        "released_groups": released_groups,
    }


# ---------------------------------------------------------------------------
# read side
# ---------------------------------------------------------------------------


def order_view(session: Session, order_id: int) -> dict[str, Any]:
    order = session.get(OutboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown outbound order {order_id}")
    lines = []
    for line in order.lines:
        allocations = session.scalars(
            select(OutboundAllocation).where(OutboundAllocation.order_line_id == line.id)
        ).all()
        bindings = session.scalars(
            select(StagingBinding).where(StagingBinding.outbound_line_id == line.id)
        ).all()
        lines.append(
            {
                "line_no": line.line_no,
                "product_id": line.product_id,
                "qty": str(line.qty),
                "allocated_qty": str(line.allocated_qty),
                "waived_qty": str(line.waived_qty),
                "short_qty": str(line.short_qty),
                "picked_qty": str(line.picked_qty),
                "shipped_qty": str(line.shipped_qty),
                "state": line.state,
                "allocations": [
                    {
                        "id": a.id,
                        "identity_id": a.identity_id,
                        "location_id": a.location_id,
                        "qty": str(a.qty),
                        "state": a.state,
                        "reservation_group_id": a.reservation_group_id,
                    }
                    for a in allocations
                ],
                "bindings": [
                    {
                        "id": b.id,
                        "identity_id": b.identity_id,
                        "staging_location_id": b.staging_location_id,
                        "qty": str(b.qty),
                        "shipped_qty": str(b.shipped_qty),
                        "remaining": str(b.remaining),
                        "state": b.state,
                    }
                    for b in bindings
                ],
            }
        )
    shipments = session.scalars(
        select(Shipment).where(Shipment.outbound_order_id == order.id)
    ).all()
    return {
        "id": order.id,
        "order_no": order.order_no,
        "state": order.state,
        "warehouse_id": order.warehouse_id,
        "staging_location_id": order.staging_location_id,
        "lines": lines,
        "shipments": [
            {
                "id": s.id,
                "shipment_no": s.shipment_no,
                "state": s.state,
                "shipped_at": str(s.shipped_at) if s.shipped_at else None,
            }
            for s in shipments
        ],
    }


def available_for_allocation(
    session: Session, *, warehouse_id: int, product_id: int, owner_id: int | None = None
) -> Decimal:
    """Warehouse-wide allocatable quantity (semantic-oracle helper)."""
    rows = inventory_service.candidates(
        session,
        warehouse_id=warehouse_id,
        product_id=product_id,
        qty=Decimal("1e18"),
        owner_id=owner_id,
    )
    return sum((row.allocatable for row in rows), Decimal(0))


# ---------------------------------------------------------------------------
# invariants
# ---------------------------------------------------------------------------


def outbound_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """Outbound invariants (I-D1..I-D7). Empty list = healthy."""
    problems: list[dict[str, Any]] = []

    # I-D1: allocation never exceeds the demand line, and the stored shortfall
    # matches the arithmetic instead of being an opinion.
    for line in session.scalars(select(OutboundLine)).all():
        if line.waived_qty and (line.state != "cancelled" or line.shipped_qty + line.waived_qty != line.qty
                                or line.order.state != "closed"):
            problems.append({"invariant": "I-D1-waiver-mismatch", "outbound_line_id": line.id})
        if line.state == "cancelled":
            # A cancelled line released its plan on purpose; the arithmetic of
            # "demand = allocated + short" only applies to live demand.
            continue
        allocated = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(OutboundAllocation.qty), 0)).where(
                    OutboundAllocation.order_line_id == line.id,
                    OutboundAllocation.state != "released",
                )
            )
            or 0
        )
        if allocated > _dec(line.qty):
            problems.append(
                {
                    "invariant": "I-D1-allocation-exceeds-demand",
                    "outbound_line_id": line.id,
                    "demand": str(line.qty),
                    "allocated": str(allocated),
                }
            )
        if allocated + _dec(line.short_qty) != _dec(line.qty):
            problems.append(
                {
                    "invariant": "I-D2-shortfall-does-not-add-up",
                    "outbound_line_id": line.id,
                    "demand": str(line.qty),
                    "allocated": str(allocated),
                    "short": str(line.short_qty),
                }
            )

    # I-D3: a plan row must be backed by a reservation once it claims "reserved".
    for allocation in session.scalars(select(OutboundAllocation)).all():
        if allocation.state in ("reserved", "picked", "shipped") and allocation.reservation_group_id is None:
            problems.append(
                {
                    "invariant": "I-D3-allocation-without-reservation",
                    "outbound_allocation_id": allocation.id,
                    "state": allocation.state,
                }
            )
        if _dec(allocation.shipped_qty) > _dec(allocation.qty):
            problems.append(
                {
                    "invariant": "I-D3-shipped-exceeds-allocation",
                    "outbound_allocation_id": allocation.id,
                }
            )

    # I-D4: a binding never ships more than it holds, and its state agrees.
    for binding in session.scalars(select(StagingBinding)).all():
        if _dec(binding.shipped_qty) > _dec(binding.qty):
            problems.append(
                {
                    "invariant": "I-D4-binding-over-shipped",
                    "staging_binding_id": binding.id,
                }
            )
        expected = (
            "fulfilled"
            if _dec(binding.shipped_qty) >= _dec(binding.qty)
            else ("partially_shipped" if _dec(binding.shipped_qty) > 0 else "bound")
        )
        if binding.state not in ("released",) and binding.state != expected:
            problems.append(
                {
                    "invariant": "I-D4-binding-state-mismatch",
                    "staging_binding_id": binding.id,
                    "state": binding.state,
                    "expected": expected,
                }
            )

    # I-D5: outbound line quantities are monotonic and bounded.
    for line in session.scalars(select(OutboundLine)).all():
        if _dec(line.picked_qty) > _dec(line.allocated_qty):
            problems.append(
                {
                    "invariant": "I-D5-picked-exceeds-allocated",
                    "outbound_line_id": line.id,
                }
            )
        if _dec(line.shipped_qty) > _dec(line.picked_qty):
            problems.append(
                {
                    "invariant": "I-D5-shipped-exceeds-picked",
                    "outbound_line_id": line.id,
                }
            )

    # I-D6: no orphan stock in STAGE — every staged unit belongs to a binding.
    binding_by_key: dict[tuple[int, int], Decimal] = {}
    for binding in session.scalars(
        select(StagingBinding).where(StagingBinding.state != "released")
    ).all():
        key = (binding.staging_location_id, binding.identity_id)
        binding_by_key[key] = binding_by_key.get(key, Decimal(0)) + binding.remaining
    for balance in session.scalars(
        select(StockBalance).where(StockBalance.on_hand > 0)
    ).all():
        location = session.get(Location, balance.location_id)
        if location is None or (location.kind or "").lower() not in ("staging", "dock"):
            continue
        if not _stage_is_outbound_only(session, location):
            continue
        bound = binding_by_key.get((balance.location_id, balance.identity_id), Decimal(0))
        if _dec(balance.on_hand) > bound:
            problems.append(
                {
                    "invariant": "I-D6-orphan-staging-stock",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "on_hand": str(balance.on_hand),
                    "bound": str(bound),
                }
            )

    # I-D7: `reserved <= on_hand` on every balance outbound is responsible for.
    # Scoped to identities this package allocated or staged: the global version of
    # this rule is INV-A2 in `inventory_service.invariant_violations()`, and
    # re-asserting it over unrelated modules would report their fixtures as ours.
    outbound_identities = set(
        session.scalars(select(OutboundAllocation.identity_id)).all()
    ) | set(session.scalars(select(StagingBinding.identity_id)).all())
    for balance in session.scalars(
        select(StockBalance).where(
            StockBalance.reserved > 0,
            StockBalance.identity_id.in_(outbound_identities) if outbound_identities else False,
        )
    ).all():
        if _dec(balance.reserved) > _dec(balance.on_hand):
            problems.append(
                {
                    "invariant": "I-D7-reserved-exceeds-on-hand",
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "reserved": str(balance.reserved),
                    "on_hand": str(balance.on_hand),
                }
            )
    return problems


def _stage_is_outbound_only(session: Session, location: Location) -> bool:
    """Staging locations that must not hold unbound stock.

    A receiving dock legitimately holds freshly received stock that has no
    outbound binding yet, so the orphan check is limited to locations that are
    used as an outbound staging point for at least one order.
    """
    return (
        session.scalar(
            select(func.count())
            .select_from(OutboundOrder)
            .where(OutboundOrder.staging_location_id == location.id)
        )
        or 0
    ) > 0
