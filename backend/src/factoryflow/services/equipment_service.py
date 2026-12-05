"""HU types and physical carriers (P0005.2 §3.2 / §3.3).

Two business objects, one rule each:

* an :class:`HuType` decides *what may share a logistics unit* (mixing policy) and what may
  nest inside it;
* a :class:`Carrier` is a physical appliance with a lifecycle, so it can be occupied by one
  HU at a time and reused once released.

Mixing is validated against the persisted stock identities, never against a caller's claim,
and the cross-owner case is refused outright rather than treated as a policy option.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.hu import Carrier, HandlingUnit, HuType
from factoryflow.domain.models import InventoryIdentity
from factoryflow.errors import AppError

POLICIES = ("SINGLE_IDENTITY", "SINGLE_PRODUCT", "MIXED_PRODUCT")
CARRIER_STATUSES = ("available", "occupied", "retired")

#: Default type rows created by migration 0023 - the policies are business decisions, not
#: fallbacks: a drum holds one identity, a carton one product, a pallet may mix products.
DEFAULT_POLICIES = {
    "pallet": "MIXED_PRODUCT",
    "stillage": "MIXED_PRODUCT",
    "ibc": "MIXED_PRODUCT",
    "carton": "SINGLE_PRODUCT",
    "box": "SINGLE_PRODUCT",
    "tote": "SINGLE_PRODUCT",
    "drum": "SINGLE_IDENTITY",
    "UNVERIFIED": "SINGLE_IDENTITY",
}


from factoryflow.errors import EquipmentError  # re-exported for callers


# ------------------------------------------------------------------ HU types
def create_hu_type(
    session: Session,
    *,
    code: str,
    name: str = "",
    mixing_policy: str = "SINGLE_IDENTITY",
    max_weight_kg: Decimal | str | None = None,
    capacity_l: Decimal | str | None = None,
    can_hold: list[str] | None = None,
    allowed_carrier_types: list[str] | None = None,
    actor: str = "system",
) -> HuType:
    if mixing_policy not in POLICIES:
        raise ValidationError(f"unknown mixing policy {mixing_policy!r}",
                              details={"allowed": list(POLICIES)})
    if session.scalar(select(HuType).where(HuType.code == code)):
        raise ConflictError(f"HU type {code!r} already exists")
    row = HuType(
        code=code, name=name or code, mixing_policy=mixing_policy,
        max_weight_kg=None if max_weight_kg is None else Decimal(str(max_weight_kg)),
        capacity_l=None if capacity_l is None else Decimal(str(capacity_l)),
        can_hold=list(can_hold or []), allowed_carrier_types=list(allowed_carrier_types or []),
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def set_hu_type_status(session: Session, *, code: str, status: str) -> HuType:
    if status not in ("active", "disabled"):
        raise ValidationError(f"unknown status {status!r}")
    row = session.scalar(select(HuType).where(HuType.code == code))
    if row is None:
        raise ValidationError(f"unknown HU type {code!r}")
    row.status = status
    session.flush()
    return row


def hu_type_of(session: Session, hu: HandlingUnit) -> HuType:
    """The master row behind an HU; an unmapped legacy value falls back to UNVERIFIED."""
    code = hu.hu_type_code or hu.hu_type
    row = session.scalar(select(HuType).where(HuType.code == code))
    if row is None:
        row = session.scalar(select(HuType).where(HuType.code == "UNVERIFIED"))
    if row is None:  # pragma: no cover - migration always seeds it
        raise ValidationError(f"HU type {code!r} has no master data")
    return row


def mixing_allows(
    session: Session, *, hu: HandlingUnit, identity_ids: list[int]
) -> tuple[bool, str | None]:
    """Does this HU's policy allow these identities in addition to what it already holds?"""
    hu_type = hu_type_of(session, hu)
    existing = set(_current_identities(session, hu))
    incoming = set(int(i) for i in identity_ids) - existing
    if not incoming:
        return True, None

    identities = {
        identity.id: identity
        for identity in session.scalars(
            select(InventoryIdentity).where(
                InventoryIdentity.id.in_(existing | incoming)
            )
        ).all()
    }
    owners = {identity.owner_id for identity in identities.values()}
    if len(owners) > 1:
        # Cross-owner sharing is a data-integrity defect, never a policy.
        return False, "identities of different owners cannot share one HU"

    if hu_type.mixing_policy == "SINGLE_IDENTITY":
        if len(existing | incoming) > 1:
            return False, (
                f"HU type {hu_type.code} allows a single inventory identity "
                f"({len(existing | incoming)} would be present)"
            )
    elif hu_type.mixing_policy == "SINGLE_PRODUCT":
        products = {identity.product_id for identity in identities.values()}
        if len(products) > 1:
            return False, f"HU type {hu_type.code} allows a single product"
    return True, None


def assert_mixing_allowed(
    session: Session, *, hu: HandlingUnit, identity_ids: list[int]
) -> None:
    allowed, reason = mixing_allows(session, hu=hu, identity_ids=identity_ids)
    if not allowed:
        raise EquipmentError(reason or "mixing policy refused", details={"hu": hu.code})


def allowed_children(session: Session, parent: HandlingUnit) -> set[str]:
    """One rule source: the type master row, with the built-in matrix as default.

    A configured `can_hold` list *is* the rule; only when it is empty does the legacy
    `CAN_HOLD` matrix apply, so the two can never disagree (P0005.2 §2).
    """
    from factoryflow.domain.hu import CAN_HOLD

    parent_type = hu_type_of(session, parent)
    configured = set(parent_type.can_hold or [])
    if configured:
        return configured
    return set(CAN_HOLD.get(parent.hu_type, ()))


def assert_nesting_allowed(session: Session, *, child: HandlingUnit, parent: HandlingUnit) -> None:
    parent_type = hu_type_of(session, parent)
    allowed = allowed_children(session, parent)
    child_codes = {child.hu_type, child.hu_type_code} - {None}
    if allowed and not (child_codes & allowed):
        raise EquipmentError(
            f"HU type {parent_type.code} cannot hold a {child.hu_type}",
            details={"parent": parent.code, "child": child.code},
        )
    # Nesting changes the parent's content, so its mixing policy applies to what the
    # child actually holds (not just to the child HU itself).
    from factoryflow.services import hu_service

    nested = [item["identity_id"] for item in hu_service.contents(session, child)]
    if nested:
        assert_mixing_allowed(session, hu=parent, identity_ids=nested)


def _current_identities(session: Session, hu: HandlingUnit) -> list[int]:
    """What the HU holds right now - derived from the ledger, never from a content table."""
    from factoryflow.services import hu_service

    return [int(item["identity_id"]) for item in hu_service.contents(session, hu)]


# -------------------------------------------------------------------- carriers
def register_carrier(
    session: Session,
    *,
    code: str,
    carrier_type: str,
    model: str | None = None,
    owner_id: int | None = None,
    actor: str = "system",
) -> Carrier:
    if not code:
        raise ValidationError("a carrier needs a code")
    if session.scalar(select(Carrier).where(Carrier.code == code)):
        raise ConflictError(f"carrier {code!r} already exists")
    carrier = Carrier(code=code, carrier_type=carrier_type, model=model,
                      owner_id=owner_id, active=True, carrier_status="available")
    session.add(carrier)
    session.flush()
    return carrier


def bind_carrier(session: Session, *, carrier_code: str, hu: HandlingUnit) -> Carrier:
    carrier = _carrier(session, carrier_code, lock=True)
    if carrier.carrier_status == "retired" or not carrier.active:
        raise ConflictError(f"carrier {carrier.code} is retired")
    if carrier.current_hu_id is not None and carrier.current_hu_id != hu.id:
        raise EquipmentError(
            f"carrier {carrier.code} is already occupied by HU "
            f"{carrier.current_hu_id}",
            details={"carrier": carrier.code},
        )
    if hu.carrier_id is not None and hu.carrier_id != carrier.id:
        raise EquipmentError(
            f"HU {hu.code} is already on carrier {hu.carrier_id}",
            details={"hu": hu.code},
        )
    carrier.current_hu_id = hu.id
    carrier.carrier_status = "occupied"
    hu.carrier_id = carrier.id
    session.flush()
    return carrier


def unbind_carrier(session: Session, *, carrier_code: str, reason: str | None = None) -> Carrier:
    carrier = _carrier(session, carrier_code, lock=True)
    if carrier.current_hu_id is None:
        return carrier
    hu = session.get(HandlingUnit, carrier.current_hu_id)
    if hu is not None and hu.carrier_id == carrier.id:
        hu.carrier_id = None
    carrier.current_hu_id = None
    carrier.carrier_status = "available"
    session.flush()
    return carrier


def retire_carrier(session: Session, *, carrier_code: str) -> Carrier:
    carrier = _carrier(session, carrier_code, lock=True)
    if carrier.current_hu_id is not None:
        raise ConflictError(f"carrier {carrier.code} is still loaded")
    carrier.active = False
    carrier.carrier_status = "retired"
    session.flush()
    return carrier


def _carrier(session: Session, code: str, *, lock: bool = False) -> Carrier:
    stmt = select(Carrier).where(Carrier.code == code)
    if lock:
        stmt = stmt.with_for_update()
    carrier = session.scalar(stmt)
    if carrier is None:
        raise ValidationError(f"unknown carrier {code!r}")
    return carrier
