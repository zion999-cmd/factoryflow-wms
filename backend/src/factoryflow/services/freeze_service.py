"""Stock freeze / unfreeze over the existing hold records (P0005.5 §3.4).

A freeze is a *lifecycle* built on `StockHold`, the same record the rest of the system already
respects. Each freeze keeps its own reason code, responsible party, source document and
remaining quantity, so releasing one freeze cannot release a count freeze, a quality
quarantine or any other business protection. No code path writes `held` outside the hold
lifecycle.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance
from factoryflow.domain.reservation import StockHold, StockHoldAllocation
from factoryflow.services import reservation_service
from factoryflow.services.locks import acquire_scope_lock

D = Decimal


def freeze_scope(session: Session, *, scope: str, ref_id: int,
                 qty: Decimal | str | None = None, reason_code: str,
                 responsible: str, expires_at=None, authorize=None) -> list[dict[str, Any]]:
    """Freeze a whole HU or a whole location as precise allocations.

    The unit of a range freeze is the **balance row**, not the identity: an identity can sit in
    two locations, and freezing one location must not touch the other. Every balance in range
    is selected with its own (identity, location, uom) and its own free quantity, and the whole
    range is refused as a unit if any row's scope cannot be proven (`authorize`) - a partially
    authorised range never silently freezes the subset it is allowed to see.

    A range freeze takes what is free there; an explicit quantity must match that total, and
    quantities in different units are never added together.
    """
    quantity = None if qty is None else D(str(qty))

    rows, expected_location = _range_facts(session, scope=scope, ref_id=ref_id, fresh=False)
    if not rows:
        raise ConflictError("nothing to freeze in that range")

    # Take the warehouse scope locks first, then re-read the *whole* range from the database:
    # the HU family, the balance set and the position facts are all re-established under the
    # lock, so quantity, authorisation and the frozen set are decided on facts that cannot move
    # underneath the transaction.
    locked: set[int] = set()
    for _ in range(_MAX_RANGE_REFRESH):
        pending = {row.warehouse_id for row in rows} - locked
        if not pending:
            break
        for warehouse_id in sorted(pending):
            acquire_scope_lock(session, warehouse_id)
        locked |= pending
        rows, expected_location = _range_facts(session, scope=scope, ref_id=ref_id, fresh=True)
    else:
        raise ConflictError("the freeze range kept changing; retry the request")

    if not rows:
        raise ConflictError("nothing to freeze in that range")
    if scope == "hu":
        # Nested content physically sits where the outer HU is; if the HU has no position, or
        # if some of its stock is booked elsewhere, the range cannot be proven and is refused
        # rather than frozen at a guessed location.
        if expected_location is None:
            raise ConflictError(
                "the HU has no position; place it before freezing its stock")
        stray = [row for row in rows if row.location_id != expected_location]
        if stray:
            raise ConflictError(
                "the range contains stock booked at another location; reconcile the "
                "positions before freezing"
            )

    # Prove authorisation of *every* row before freezing anything: a partially visible range
    # is a refusal, never a partial freeze.
    for row in rows:
        identity = session.get(InventoryIdentity, row.identity_id)
        if identity is None:
            raise ConflictError(f"balance {row.identity_id} has no identity")
        if authorize is not None:
            authorize(identity, session.get(Location, row.location_id))

    total_by_uom: dict[str, Decimal] = {}
    free_rows = []
    for row in rows:
        free = max(D(0), D(row.on_hand) - D(row.reserved) - D(row.held))
        if free <= 0:
            continue
        free_rows.append((row, free))
        total_by_uom[row.uom] = total_by_uom.get(row.uom, D(0)) + free
    if not free_rows:
        raise ConflictError("nothing free to freeze in that range")
    if quantity is not None:
        if len(total_by_uom) != 1:
            raise ValidationError(
                "the range holds several units of measure; say which quantity you mean",
                details={"units": sorted(total_by_uom)},
            )
        total = next(iter(total_by_uom.values()))
        if quantity != total:
            raise ConflictError(
                f"a range freeze takes all free stock in the range ({total} available)"
            )

    holds = []
    for row, free in free_rows:
        holds.append(create_freeze(session, identity_id=row.identity_id,
                                   location_id=row.location_id, qty=free,
                                   reason_code=reason_code, responsible=responsible,
                                   expires_at=expires_at))
    return holds


_MAX_RANGE_REFRESH = 3


def _range_facts(session: Session, *, scope: str, ref_id: int, fresh: bool):
    """(balance rows in range, expected location) read from current facts.

    With `fresh` the HU/location objects are refreshed and the balance rows are re-read
    `populate_existing` + `FOR UPDATE`, so a range computed before the lock is never used to
    decide what to freeze afterwards.
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.services import hu_service

    def _query(*args, **kwargs):
        stmt = _balance_stmt(*args, **kwargs)
        if fresh:
            stmt = stmt.execution_options(populate_existing=True).with_for_update()
        return _balance_rows(session, stmt)

    if scope == "hu":
        hu = session.get(HandlingUnit, ref_id)
        if hu is None:
            raise ValidationError(f"unknown HU {ref_id}")
        if fresh:
            session.refresh(hu)
        hu_ids = [hu.id] + [child.id for child in hu_service.descendants(session, hu)]
        return _query(hu_ids=hu_ids), hu.location_id
    if scope == "location":
        location = session.get(Location, ref_id)
        if location is None:
            raise ValidationError(f"unknown location {ref_id}")
        if fresh:
            session.refresh(location)
        return _query(location_id=location.id), location.id
    raise ValidationError(f"unknown freeze scope {scope!r}")


class _Row:
    """A balance row in range, read together with the location that gives it a warehouse."""

    __slots__ = ("balance", "location")

    def __init__(self, balance, location):
        self.balance = balance
        self.location = location

    @property
    def balance_id(self) -> int:
        return self.balance.id

    @property
    def identity_id(self) -> int:
        return self.balance.identity_id

    @property
    def location_id(self) -> int:
        return self.balance.location_id

    @property
    def uom(self) -> str:
        return self.balance.uom

    @property
    def warehouse_id(self) -> int:
        return self.location.warehouse_id

    @property
    def on_hand(self) -> Decimal:
        return self.balance.on_hand

    @property
    def reserved(self) -> Decimal:
        return self.balance.reserved

    @property
    def held(self) -> Decimal:
        return self.balance.held


def _balance_stmt(*, hu_ids=None, location_id=None):
    from factoryflow.domain.models import InventoryIdentity as _I

    stmt = (select(StockBalance, Location)
            .join(Location, Location.id == StockBalance.location_id)
            .join(_I, _I.id == StockBalance.identity_id)
            .where(StockBalance.on_hand > 0))
    if hu_ids is not None:
        stmt = stmt.where(_I.hu_id.in_(hu_ids))
    if location_id is not None:
        stmt = stmt.where(StockBalance.location_id == location_id)
    return stmt.order_by(StockBalance.id)


def _balance_rows(session: Session, stmt) -> list[Any]:
    """Execute the range query and keep each row tied to its own identity/location/unit."""
    return [_Row(balance, location) for balance, location in session.execute(stmt).all()]


def create_freeze(session: Session, *, identity_id: int, location_id: int,
                  qty: Decimal | str, reason_code: str, responsible: str,
                  scope_ref: str | None = None, expires_at=None,
                  actor: str = "system") -> dict[str, Any]:
    """Freeze part or all of an identity's stock at a location."""
    quantity = D(str(qty))
    if not quantity.is_finite() or quantity <= 0 or quantity.as_tuple().exponent < -4:
        raise ValidationError("a freeze needs a positive quantity")
    if not reason_code or not responsible:
        raise ValidationError("a freeze needs a reason code and a responsible party")
    identity = session.get(InventoryIdentity, identity_id)
    if identity is None:
        raise ValidationError(f"unknown identity {identity_id}")
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == identity.id,
        StockBalance.location_id == location.id))
    if balance is None:
        raise ConflictError(
            f"identity {identity_id} has no stock at location {location.code}")
    from factoryflow.services.inventory_service import protected_free_of, scope_gate

    acquire_scope_lock(session, location.warehouse_id)
    session.refresh(balance)
    if identity.serial_id and quantity != 1:
        raise ValidationError("请按物料基本单位核对数量，序列件只能整件冻结。")
    protected = protected_free_of(session, location_id=location_id, identity_id=identity_id)
    if (scope_gate(session, location_id=location_id, identity_id=identity_id).blocked
            or protected > 0 and quantity > balance.on_hand - balance.held - balance.reserved - protected):
        raise ConflictError("实物已有在途或范围保护，请核对库存。")
    hold = reservation_service.create_hold(
        session, scope="identity", scope_ref=scope_ref or f"{identity.id}@{location.id}",
        qty=quantity, uom=balance.uom, reason_code=reason_code,
        responsible=responsible, identity_id=identity.id, location_id=location.id,
        expires_at=expires_at,
    )
    return _view(session, hold)


def is_manual(hold):
    """还须排除有关联异常的冻结，不能以可输入的原因码判断。"""
    return hold.scope == "identity" and hold.count_scope_id is None


def release_freeze(session: Session, *, hold_id: int, qty: Decimal | str | None = None,
                   release_note: str | None = None, expected=None, authorize=None) -> dict[str, Any]:
    """先仓锁，再锁定冻结和切片。只允许释放原人工冻结。"""
    from factoryflow.domain.incident import StockIncident

    probe = session.get(StockHold, hold_id)
    if probe is None:
        raise ValidationError(f"unknown freeze {hold_id}")
    if not is_manual(probe) or not probe.location_id or not probe.identity_id:
        raise ConflictError("请通过原业务处理此项保护。")
    key = (probe.location_id, probe.identity_id)
    warehouse = session.get(Location, key[0]).warehouse_id
    acquire_scope_lock(session, warehouse)
    session.expire_all()
    hold = session.scalar(select(StockHold).where(StockHold.id == hold_id).with_for_update())
    if not hold or not is_manual(hold) or (hold.location_id, hold.identity_id) != key:
        raise ConflictError("冻结位置已变化，请刷新后核对。")
    identity, location = session.get(InventoryIdentity, key[1]), session.get(Location, key[0])
    if not location or location.warehouse_id != warehouse or not identity or identity.uom != hold.uom:
        raise ConflictError("冻结实物与原位置不一致，请核查。")
    if authorize:
        authorize(identity, location)
    if session.scalar(select(StockIncident.id).where(StockIncident.hold_id == hold_id)):
        raise ConflictError("异常保护须从库存异常原案处理。")
    if hold.state != "open":
        raise ConflictError(f"freeze {hold_id} is {hold.state}")
    pieces = list(session.scalars(select(StockHoldAllocation).where(
        StockHoldAllocation.hold_id == hold_id).with_for_update()))
    if (len(pieces) != 1 or (pieces[0].location_id, pieces[0].identity_id) != key
            or pieces[0].uom != hold.uom or pieces[0].qty != hold.allocated_qty or hold.allocated_qty > hold.qty):
        raise ConflictError("冻结分配不一致，请核对原始冻结。")
    allocation = pieces[0]
    remaining = allocation.qty
    if expected and (key != (expected["location_id"], expected["identity_id"])
                     or D(expected["remaining"]) != remaining):
        raise ConflictError("剩余数量或实物位置已变化，请刷新后核对。")
    quantity = remaining if qty is None else D(str(qty))
    if not quantity.is_finite() or quantity <= 0 or quantity.as_tuple().exponent < -4:
        raise ValidationError("请核对解冻数量和小数精度。")
    if quantity > remaining:
        raise ConflictError(f"freeze {hold_id} has {remaining} frozen; cannot release {quantity}")
    if quantity == remaining:
        reservation_service.release_hold(session, hold_id=hold.id)
        return _view(session, hold)
    if identity.serial_id:
        raise ValidationError("请按基本单位核对解冻数量，序列件只能整件解冻。")
    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == key[1], StockBalance.location_id == key[0]).with_for_update())
    if balance is None or D(balance.held) < remaining:
        raise ConflictError("实际冻结不足，请核对库存明细。")
    balance.held -= quantity
    hold.allocated_qty -= quantity
    allocation.qty -= quantity
    session.flush()
    return _view(session, hold)


def list_freezes(session: Session, *, warehouse_id: int, owner_id: int | None = None,
                 identity_id: int | None = None, location_id: int | None = None,
                 include_released: bool = False,
                 limit: int = 200) -> list[dict[str, Any]]:
    stmt = (select(StockHold).join(Location, Location.id == StockHold.location_id)
            .join(InventoryIdentity, InventoryIdentity.id == StockHold.identity_id)
            .where(Location.warehouse_id == warehouse_id))
    if owner_id is not None:
        stmt = stmt.where(InventoryIdentity.owner_id == owner_id)
    if identity_id is not None:
        stmt = stmt.where(StockHold.identity_id == identity_id)
    if location_id is not None:
        stmt = stmt.where(StockHold.location_id == location_id)
    if not include_released:
        stmt = stmt.where(select(StockHoldAllocation.id).where(
            StockHoldAllocation.hold_id == StockHold.id, StockHoldAllocation.qty > 0).exists())
    rows = session.scalars(stmt.order_by(StockHold.id.desc()).limit(limit))
    return [_view(session, row) for row in rows]


def _remaining(session: Session, hold: StockHold) -> Decimal:
    """Remaining frozen quantity, read from the materialised allocation rows."""
    rows = session.execute(select(StockHoldAllocation.qty).where(
        StockHoldAllocation.hold_id == hold.id)).all()
    return sum((D(qty) for (qty,) in rows), D(0))


def _view(session: Session, hold: StockHold) -> dict[str, Any]:
    location = session.get(Location, hold.location_id) if hold.location_id else None
    identity = session.get(InventoryIdentity, hold.identity_id) if hold.identity_id else None
    return {"hold_id": hold.id, "scope": hold.scope, "scope_ref": hold.scope_ref,
            "identity_id": hold.identity_id, "location_id": hold.location_id,
            "warehouse_id": None if location is None else location.warehouse_id,
            "owner_id": None if identity is None else identity.owner_id,
            "uom": hold.uom, "reason_code": hold.reason_code,
            "responsible": hold.responsible, "state": hold.state,
            "qty": str(hold.qty), "remaining": str(_remaining(session, hold)),
            "expires_at": hold.expires_at.isoformat() if hold.expires_at else None}
