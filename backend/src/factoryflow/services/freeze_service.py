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
from factoryflow.services import locks

D = Decimal


def freeze_scope(session: Session, *, scope: str, ref_id: int,
                 qty: Decimal | str | None = None, reason_code: str,
                 responsible: str, expires_at=None) -> list[dict[str, Any]]:
    """Freeze a whole HU or a whole location as precise allocations.

    A range freeze is expressed with the *existing* hold model - one allocation per balance -
    instead of a new freeze ledger, so every consumer that already honours `held` keeps
    working. Partial quantities across the range are refused: a range freeze takes what is
    free there, or it names an explicit identity.
    """
    from factoryflow.domain.hu import HandlingUnit
    from factoryflow.domain.models import InventoryIdentity as _I

    quantity = None if qty is None else D(str(qty))
    if scope == "hu":
        hu = session.get(HandlingUnit, ref_id)
        if hu is None:
            raise ValidationError(f"unknown HU {ref_id}")
        identities = session.scalars(select(_I).where(_I.hu_id == hu.id)).all()
        if not identities:
            raise ConflictError(f"HU {hu.code} carries no stock to freeze")
        total_free = sum((_free_at_identity(session, identity) for identity in identities),
                         D(0))
        if quantity is not None and quantity != total_free:
            raise ConflictError(
                f"a range freeze takes all free stock of the HU ({total_free} available)")
    elif scope == "location":
        location = session.get(Location, ref_id)
        if location is None:
            raise ValidationError(f"unknown location {ref_id}")
        rows = session.execute(
            select(_I).join(StockBalance, StockBalance.identity_id == _I.id).where(
            StockBalance.location_id == location.id, StockBalance.on_hand > 0)).scalars().all()
        identities = list(dict.fromkeys(rows))
        if not identities:
            raise ConflictError(f"location {location.code} holds no stock to freeze")
        total_free = sum((_free_at_identity(session, identity) for identity in identities),
                         D(0))
        if quantity is not None and quantity != total_free:
            raise ConflictError(
                f"a range freeze takes all free stock at {location.code} "
                f"({total_free} available)")
    else:
        raise ValidationError(f"unknown freeze scope {scope!r}")

    holds = []
    for identity in identities:
        free = _free_at_identity(session, identity)
        if free <= 0:
            continue
        location_id = session.scalar(select(StockBalance.location_id).where(
            StockBalance.identity_id == identity.id, StockBalance.on_hand > 0))
        holds.append(create_freeze(session, identity_id=identity.id,
                                   location_id=location_id, qty=free,
                                   reason_code=reason_code, responsible=responsible,
                                   expires_at=expires_at))
    if not holds:
        raise ConflictError("nothing free to freeze in that range")
    return holds


def _free_at_identity(session: Session, identity) -> Decimal:
    rows = session.execute(select(StockBalance.on_hand, StockBalance.reserved,
                                  StockBalance.held).where(
        StockBalance.identity_id == identity.id)).all()
    return sum((max(D(0), D(on) - D(res) - D(held)) for on, res, held in rows), D(0))


def create_freeze(session: Session, *, identity_id: int, location_id: int,
                  qty: Decimal | str, reason_code: str, responsible: str,
                  scope_ref: str | None = None, expires_at=None,
                  actor: str = "system") -> dict[str, Any]:
    """Freeze part or all of an identity's stock at a location."""
    quantity = D(str(qty))
    if quantity <= 0:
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
    hold = reservation_service.create_hold(
        session, scope="identity", scope_ref=scope_ref or f"{identity.id}@{location.id}",
        qty=quantity, uom=balance.uom, reason_code=reason_code,
        responsible=responsible, identity_id=identity.id, location_id=location.id,
        expires_at=expires_at,
    )
    return _view(session, hold)


def release_freeze(session: Session, *, hold_id: int, qty: Decimal | str | None = None,
                   release_note: str | None = None) -> dict[str, Any]:
    """Release a freeze fully, or only part of its remaining quantity."""
    # Lock the hold before reading its allocations: two concurrent partial releases would
    # otherwise both see the same remaining quantity and over-release.
    hold = session.execute(select(StockHold).where(
        StockHold.id == hold_id).with_for_update()).scalar_one_or_none()
    if hold is None:
        raise ValidationError(f"unknown freeze {hold_id}")
    if hold.state != "open":
        raise ConflictError(f"freeze {hold_id} is {hold.state}")
    if hold.scope != "identity" or hold.count_scope_id is not None:
        # Count freezes, quality holds and other controlled protections have their own
        # lifecycle; the generic unfreeze must not be able to release them.
        raise ConflictError(
            f"hold {hold_id} is a {hold.scope} protection, not a manual freeze; "
            "release it through the business that created it"
        )
    if qty is None:
        reservation_service.release_hold(session, hold_id=hold.id)
        return _view(session, hold)
    quantity = D(str(qty))
    if quantity <= 0:
        raise ValidationError("a partial release needs a positive quantity")
    remaining = _remaining(session, hold)
    if quantity > remaining:
        raise ConflictError(
            f"freeze {hold_id} has {remaining} frozen; cannot release {quantity}")
    allocation = session.scalar(select(StockHoldAllocation).where(
        StockHoldAllocation.hold_id == hold.id).order_by(StockHoldAllocation.id))
    if allocation is None:
        raise ConflictError(f"freeze {hold_id} has no allocation row")
    warehouse_id = session.get(Location, allocation.location_id).warehouse_id
    locks.acquire_scope_lock(session, warehouse_id)
    balance = session.scalar(select(StockBalance).where(
        StockBalance.identity_id == allocation.identity_id,
        StockBalance.location_id == allocation.location_id).with_for_update())
    if balance is None or D(balance.held) < quantity:
        raise ConflictError("the frozen quantity is not on that balance; refusing to guess")
    balance.held = D(balance.held) - quantity
    remainder = D(allocation.qty) - quantity
    hold.allocated_qty = D(hold.allocated_qty) - quantity
    if remainder <= 0:
        session.delete(allocation)
    else:
        allocation.qty = remainder
    if _remaining(session, hold) <= 0:
        hold.state = "released"
        from datetime import datetime, timezone

        hold.released_at = datetime.now(timezone.utc)
    session.flush()
    return _view(session, hold)


def list_freezes(session: Session, *, warehouse_id: int, owner_id: int | None = None,
                 identity_id: int | None = None, location_id: int | None = None,
                 include_released: bool = False,
                 limit: int = 200) -> list[dict[str, Any]]:
    stmt = select(StockHold)
    if identity_id is not None:
        stmt = stmt.where(StockHold.identity_id == identity_id)
    if location_id is not None:
        stmt = stmt.where(StockHold.location_id == location_id)
    rows = session.scalars(stmt.order_by(StockHold.id.desc()).limit(limit)).all()
    out = []
    for row in rows:
        view = _view(session, row)
        if view["warehouse_id"] != warehouse_id:
            continue
        if owner_id is not None and view["owner_id"] != owner_id:
            continue
        if not include_released and D(view["remaining"]) <= 0:
            continue
        out.append(view)
    return out


def _remaining(session: Session, hold: StockHold) -> Decimal:
    """Remaining frozen quantity, read from the materialised allocation rows."""
    session.expire(hold, ["allocated_qty"]) if hold in session else None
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
