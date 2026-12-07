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
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.domain.masterdata import Serial

D = Decimal
#: `quantity` survives for **historical** rows only: stock that was recorded under the old
#: "many pieces under one serial" rule must still be readable and movable. It is not an
#: operational choice any more - one serial means one physical piece, always.
POLICIES = ("single_piece", "quantity")
LEGACY_POLICIES = ("quantity",)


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
    if policy in LEGACY_POLICIES:
        raise ValidationError(
            f"{policy!r} is a legacy policy for historical stock only; one serial now "
            "identifies exactly one piece",
            details={"allowed": ["single_piece"]},
        )
    product.serial_policy = policy
    session.flush()
    return product


def list_policies(session: Session, *, owner_id: int | None = None,
                  product_id: int | None = None) -> list[dict[str, Any]]:
    """Serial-controlled products with their current policy, inside a real owner scope."""
    stmt = select(Product).where(Product.serial_controlled.is_(True))
    if owner_id is not None:
        stmt = stmt.where(Product.owner_id == owner_id)
    if product_id is not None:
        stmt = stmt.where(Product.id == product_id)
    rows = session.scalars(stmt.order_by(Product.id)).all()
    return [{"product_id": row.id, "sku": row.sku, "uom": row.uom,
             "owner_id": row.owner_id,
             "serial_policy": row.serial_policy or "single_piece"}
            for row in rows]


def assert_serial_quantity(session: Session, *, product: Product,
                           serial_no: str | None, qty: Decimal,
                           policy: str | None = None) -> None:
    """A serialised product moves whole pieces, and only with its serial named.

    Under the `single_piece` policy (the default) a serial names exactly *one* piece, so a
    receipt of three pieces under one serial is refused - the serial would no longer
    identify anything. `quantity` keeps the looser legacy behaviour: the serial is still
    required, but the line may carry several pieces.
    """
    if not product.serial_controlled:
        return
    effective = policy or product.serial_policy or "single_piece"
    if serial_no is None:
        raise ConflictError(
            f"product {product.sku} is serial controlled; the serial number is required")
    if qty != qty.to_integral_value():
        raise ConflictError(
            f"product {product.sku} is serial controlled; {qty} is not a whole piece")
    if qty != 1:
        # Holds for the legacy `quantity` policy too: switching a policy must never become
        # the way to put several pieces under one serial.
        raise ConflictError(
            f"product {product.sku} is serial controlled; "
            f"{qty} pieces cannot share one serial {serial_no!r}",
            details={"serial_no": serial_no, "policy": effective},
        )


def assert_serial_not_already_live(session: Session, *, identity_id: int | None,
                                  serial_no: str | None) -> None:
    """Under `single_piece`, the identity a serial is booked into must be empty.

    Refilling a serial that is still on hand is the common duplicate (the same pallet
    received twice): it would put two pieces under one serial, which is precisely what the
    serial number is supposed to make impossible.
    """
    if identity_id is None:
        return
    live = session.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0)).where(
            StockBalance.identity_id == identity_id)) or 0
    if D(live) > 0:
        raise ConflictError(
            f"serial {serial_no!r} is still live ({live} on hand); "
            "receiving it again would put two pieces under one serial")


def assert_serial_unique(session: Session, *, owner_id: int, product_id: int,
                         serial_id: int | None, exclude_identity_id: int | None = None,
                         also_exclude: Iterable[int] = ()) -> None:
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
    skip = set(also_exclude)
    if exclude_identity_id is not None:
        skip.add(exclude_identity_id)
    live = [identity_id for identity_id, qty in rows
            if D(qty) > 0 and identity_id not in skip]
    if live:
        raise ConflictError(
            f"serial {serial_id} already exists as live stock (identities {live}); "
            "a duplicate receipt needs a legitimate business source"
        )


def trace(session: Session, *, warehouse_id: int, serial_no: str,
          owner_id: int | None = None, product_id: int | None = None,
          allowed_owners: Iterable[int] | None = None,
          limit: int = 200) -> dict[str, Any]:
    """Full history of one serial, resolved *inside* the caller's authority.

    The order of operations is the security property: the candidates are filtered to the
    warehouse and to the owners the caller may see **before** the code is checked for
    ambiguity. A serial that only exists for somebody else's product therefore looks
    unknown - it never becomes an "ambiguous code" that leaks the other product.

    History is read from the ledger, not from live stock: a piece that has been shipped in
    full still has a history, and an empty balance is not "no data".
    """
    from factoryflow.domain.masterdata import Serial
    from factoryflow.domain.models import StockLedger
    from factoryflow.services import trace_service

    owners = None
    if allowed_owners is not None:
        owners = set(allowed_owners)
    if owner_id is not None:
        owners = {owner_id} if owners is None else (owners & {owner_id})

    rows = session.scalars(select(Serial).where(
        Serial.serial_no == serial_no)).all()
    # Keep only serials whose product is owned by an allowed owner...
    scoped = []
    for row in rows:
        product = session.get(Product, row.product_id)
        if product is None:
            continue
        if owners is not None and product.owner_id not in owners:
            continue
        scoped.append(row)
    # ...and that actually have stock history inside this warehouse.
    in_warehouse = []
    for row in scoped:
        seen = session.scalar(select(StockLedger.id).where(
            StockLedger.warehouse_id == warehouse_id,
            StockLedger.identity_id.in_(select(InventoryIdentity.id).where(
                InventoryIdentity.serial_id == row.id))).limit(1))
        if seen is not None or owner_id is None:
            in_warehouse.append(row)
    # No fallback to non-warehouse candidates: a serial that never touched this warehouse
    # is unknown here, not "found somewhere else". Falling back would hand out another
    # warehouse's product and identity.
    candidates = in_warehouse

    if not candidates:
        raise ValidationError(
            f"unknown serial {serial_no!r} in this warehouse and owner scope")

    if product_id is not None:
        candidates = [row for row in candidates if row.product_id == product_id]
        if not candidates:
            raise ValidationError(
                f"serial {serial_no!r} does not belong to product {product_id}")
    if len(candidates) > 1:
        raise ValidationError(
            f"serial {serial_no!r} exists for several products; name product_id too",
            details={"product_ids": sorted(row.product_id for row in candidates)})
    serial = candidates[0]

    identity_stmt = select(InventoryIdentity).where(
        InventoryIdentity.serial_id == serial.id)
    if owners is not None:
        identity_stmt = identity_stmt.where(InventoryIdentity.owner_id.in_(owners))
    identities = session.scalars(identity_stmt).all()

    live: list[dict[str, Any]] = []
    scope_owners: set[int] = {identity.owner_id for identity in identities}
    for identity in identities:
        rows_ = session.execute(
            select(StockBalance.location_id, StockBalance.on_hand)
            .where(StockBalance.identity_id == identity.id,
                   StockBalance.on_hand > 0)).all()
        for location_id, on_hand in rows_:
            location = session.get(Location, location_id)
            if location is None or location.warehouse_id != warehouse_id:
                continue
            live.append({"identity_id": identity.id,
                         "owner_id": identity.owner_id,
                         "location_id": location_id, "code": location.code,
                         "qty": str(on_hand),
                         "quality_status": identity.quality_status,
                         "hu_id": identity.hu_id})

    movements: list[dict[str, Any]] = []
    for owner in sorted(scope_owners):
        page = trace_service.ledger(
            session, warehouse_id=warehouse_id, owner_id=owner,
            serial_id=serial.id, limit=limit)
        movements.extend(page["rows"])

    product = session.get(Product, serial.product_id)
    return {
        "serial_no": serial.serial_no,
        "product_id": serial.product_id,
        "sku": None if product is None else product.sku,
        "policy": (None if product is None
                   else product.serial_policy or "single_piece"),
        "live": live,
        "live_count": len(live),
        "identities": [{"id": identity.id, "owner_id": identity.owner_id,
                        "quality_status": identity.quality_status,
                        "hu_id": identity.hu_id} for identity in identities],
        "movements": movements,
        "link": "stock_ledger" if movements else "unknown",
    }
