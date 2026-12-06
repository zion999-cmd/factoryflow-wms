"""Serial-number control (P0005.5 §3.6).

A serial is an identity dimension, so serialised stock must stay "one piece per identity".
The rules live in the authoritative posting path:

* a serial-controlled product refuses a quantity that is not a whole number of pieces;
* the same serial may not exist twice as *live* stock for one owner and product - live meaning
  on hand or in transit. Historical rows (already shipped and drained) are not duplicates, so a
  legitimate return of a shipped unit is allowed while a second unbacked receipt is not.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.masterdata import Serial

D = Decimal
POLICIES = ("single_piece", "quantity")


def set_policy(session: Session, *, product_id: int, policy: str | None) -> Product:
    product = session.get(Product, product_id)
    if product is None:
        raise ValidationError(f"unknown product {product_id}")
    if policy is not None and policy not in POLICIES:
        raise ValidationError(f"unknown serial policy {policy!r}",
                              details={"allowed": list(POLICIES)})
    if policy is not None and not product.serial_controlled:
        raise ValidationError(
            f"product {product.sku} is not serial controlled; set that flag first")
    product.serial_policy = policy
    session.flush()
    return product


def assert_serial_quantity(session: Session, *, product: Product,
                           serial_no: str | None, qty: Decimal) -> None:
    """A serialised product moves whole pieces, and only with its serial named."""
    if not product.serial_controlled:
        return
    policy = product.serial_policy or "single_piece"
    if policy != "single_piece":
        return
    if serial_no is None:
        raise ConflictError(
            f"product {product.sku} is serial controlled; the serial number is required")
    if qty != qty.to_integral_value():
        raise ConflictError(
            f"product {product.sku} is serial controlled; {qty} is not a whole piece")


def assert_serial_unique(session: Session, *, owner_id: int, product_id: int,
                         serial_id: int | None, exclude_identity_id: int | None = None) -> None:
    """Refuse a second *live* identity for the same serial, owner and product."""
    if serial_id is None:
        return
    rows = session.execute(
        select(InventoryIdentity.id, func.coalesce(func.sum(StockBalance.on_hand), 0))
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .where(InventoryIdentity.owner_id == owner_id,
               InventoryIdentity.product_id == product_id,
               InventoryIdentity.serial_id == serial_id,
               StockBalance.on_hand > 0)
        .group_by(InventoryIdentity.id)
    ).all()
    live = [identity_id for identity_id, qty in rows
            if D(qty) > 0 and identity_id != exclude_identity_id]
    if live:
        raise ConflictError(
            f"serial {serial_id} already exists as live stock (identities {live}); "
            "a duplicate receipt needs a legitimate business source"
        )


def trace(session: Session, *, warehouse_id: int, serial_no: str,
          owner_id: int | None = None) -> dict[str, Any]:
    """Full history of one serial: master row, live stock and ledger movements."""
    from factoryflow.domain.models import StockLedger

    serial = session.scalar(select(Serial).where(Serial.serial_no == serial_no))
    if serial is None:
        raise ValidationError(f"unknown serial {serial_no!r}")
    stmt = select(InventoryIdentity).where(InventoryIdentity.serial_id == serial.id)
    if owner_id is not None:
        stmt = stmt.where(InventoryIdentity.owner_id == owner_id)
    identities = session.scalars(stmt).all()
    live = []
    for identity in identities:
        rows = session.execute(
            select(StockBalance.location_id, StockBalance.on_hand)
            .where(StockBalance.identity_id == identity.id,
                   StockBalance.on_hand > 0)).all()
        for location_id, on_hand in rows:
            location = session.get(Location, location_id)
            if location is None or location.warehouse_id != warehouse_id:
                continue
            live.append({"identity_id": identity.id,
                         "location_id": location_id, "code": location.code,
                         "qty": str(on_hand),
                         "quality_status": identity.quality_status,
                         "hu_id": identity.hu_id})
    movements = session.execute(
        select(StockLedger.movement_type, StockLedger.qty_change,
               StockLedger.location_id, StockLedger.at, StockLedger.command_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(InventoryIdentity.serial_id == serial.id)
        .order_by(StockLedger.id)).all()
    return {
        "serial_no": serial.serial_no, "product_id": serial.product_id,
        "live": live,
        "identities": [{"id": identity.id, "owner_id": identity.owner_id,
                        "quality_status": identity.quality_status,
                        "hu_id": identity.hu_id} for identity in identities],
        "movements": [{"movement_type": kind, "qty_change": str(change),
                       "location_id": location_id,
                       "at": at.isoformat() if at else None,
                       "command_id": command_id}
                      for kind, change, location_id, at, command_id in movements],
    }
