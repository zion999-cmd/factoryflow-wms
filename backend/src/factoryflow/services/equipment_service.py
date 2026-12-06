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
#: `departed` is a real state: the carrier left the building with its goods and is not
#: available stock in the warehouse until it is physically recovered.
CARRIER_STATUSES = ("available", "occupied", "departed", "retired")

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
    tare_weight_kg: Decimal | str | None = None,
    max_bearing_weight_kg: Decimal | str | None = None,
    length_cm: Decimal | str | None = None,
    width_cm: Decimal | str | None = None,
    height_cm: Decimal | str | None = None,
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
        # None keeps the legacy built-in matrix; an explicit list *is* the rule, and an
        # explicit empty list means "this type nests nothing" (P0005.2 rework §1).
        can_hold=None if can_hold is None else list(can_hold),
        allowed_carrier_types=(None if allowed_carrier_types is None
                               else list(allowed_carrier_types)),
        tare_weight_kg=None if tare_weight_kg is None else Decimal(str(tare_weight_kg)),
        max_bearing_weight_kg=(None if max_bearing_weight_kg is None
                               else Decimal(str(max_bearing_weight_kg))),
        length_cm=None if length_cm is None else Decimal(str(length_cm)),
        width_cm=None if width_cm is None else Decimal(str(width_cm)),
        height_cm=None if height_cm is None else Decimal(str(height_cm)),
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
    owners = {identity.owner_id for identity in identities.values()} | _loaded_owners(
        session, existing | incoming, identities
    )
    if len(owners) > 1:
        # Cross-owner sharing is a data-integrity defect, never a policy.
        return False, "identities of different owners cannot share one HU"

    if hu.owner_id is not None and owners and hu.owner_id not in owners:
        # The container itself belongs to someone else than what it carries.
        return False, "the HU owner must be the owner of its content"

    if hu_type.mixing_policy == "SINGLE_IDENTITY":
        # `identities` carry `hu_id`, so the same goods sitting in two HUs have two ids.
        # Mixing is a business question: compare the goods, not the row ids.
        goods = {_goods_key(identity) for identity in identities.values()}
        if len(goods) > 1:
            return False, (
                f"HU type {hu_type.code} allows a single inventory identity "
                f"({len(goods)} distinct goods would be present)"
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
    if parent_type.can_hold is not None:
        # An explicit list is the whole rule - including an empty one, which means this
        # type nests nothing. Falling back to the matrix here would turn "no nesting"
        # into "any nesting", the exact inversion the review flagged.
        return set(parent_type.can_hold)
    code = parent.hu_type_code or parent.hu_type
    return set(CAN_HOLD.get(code, ()))


def assert_nesting_allowed(session: Session, *, child: HandlingUnit, parent: HandlingUnit) -> None:
    parent_type = hu_type_of(session, parent)
    allowed = allowed_children(session, parent)
    child_codes = {child.hu_type, child.hu_type_code} - {None}
    if not allowed:
        raise EquipmentError(
            f"HU type {parent_type.code} cannot hold anything",
            details={"parent": parent.code, "child": child.code},
        )
    if not (child_codes & allowed):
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


def _goods_key(identity: InventoryIdentity) -> tuple:
    """What makes two stock rows "the same goods" for a mixing decision.

    Deliberately excludes `hu_id` (and the row id) and nothing else: the same goods split
    over two containers are one identity and may share a single-identity pallet, while a
    different serial, lot, quality or unit still counts as a second identity.
    """
    # Every identity dimension except `hu_id`: serial control and the unit of measure are
    # part of what the goods *are*, and dropping them would merge distinct identities.
    return (identity.owner_id, identity.product_id, identity.uom, identity.lot_id,
            identity.serial_id, identity.quality_status)


def _loaded_owners(session: Session, ids: set[int], known: dict) -> set[int]:
    """Owners of the target identities; a missing row is a refusal-worthy defect."""
    owners = set()
    for identity_id in ids - set(known):
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            raise ValidationError(f"unknown inventory identity {identity_id}")
        owners.add(identity.owner_id)
    return owners


def assert_nested_content_mixes(session: Session, *, hu: HandlingUnit,
                                child: HandlingUnit) -> None:
    """Nesting must not smuggle content past the container's mixing policy.

    The child's whole subtree is judged, because the stock physically inside the parent is
    the sum of it - a nested tote with two owners would otherwise look like one object.
    """
    from factoryflow.services import hu_service

    nested = [item["identity_id"]
              for item in hu_service.contents(session, child, include_nested=True)]
    if nested:
        assert_mixing_allowed(session, hu=hu, identity_ids=nested)


def _ancestors(session: Session, hu: HandlingUnit) -> list[HandlingUnit]:
    chain: list[HandlingUnit] = []
    seen: set[int] = set()
    current = hu.parent
    while current is not None and current.id not in seen:
        seen.add(current.id)
        chain.append(current)
        current = current.parent
    return chain


def assert_ancestors_allow(session: Session, *, hu: HandlingUnit,
                           identity_ids: list[int]) -> None:
    """A child may not grow into content its parents forbidden.

    Loading a child is only legal if the *whole chain* still satisfies the mixing policies
    of the containers above it (P0005.2 rework §2).
    """
    for ancestor in _ancestors(session, hu):
        assert_mixing_allowed(session, hu=ancestor, identity_ids=identity_ids)


def check_loaded_hu(session: Session, hu: HandlingUnit, *,
                    allow_relief: bool = False) -> None:
    """Delegate: does the HU still fit its container, carrier, location and stack?"""
    from factoryflow.services import resource_service

    resource_service.check_loaded_hu(session, hu, allow_relief=allow_relief)


def assert_hu_type_active(session: Session, hu: HandlingUnit) -> None:
    """A disabled or unverified type cannot receive new load."""
    hu_type = hu_type_of(session, hu)
    if hu_type.status != "active":
        raise ValidationError(
            f"HU type {hu_type.code} is {hu_type.status}; it cannot be loaded"
        )


def carrier_allowed_for(session: Session, *, hu: HandlingUnit, carrier: Carrier) -> None:
    """The HU type may restrict which physical carriers it sits on (master data rule)."""
    hu_type = hu_type_of(session, hu)
    allowed = set(hu_type.allowed_carrier_types or [])
    if allowed and carrier.carrier_type not in allowed:
        raise EquipmentError(
            f"HU type {hu_type.code} cannot use a {carrier.carrier_type} carrier",
            details={"allowed": sorted(allowed), "carrier": carrier.code},
        )


def recover_carrier(session: Session, *, carrier_code: str, model: str | None = None) -> Carrier:
    """A carrier that left the building comes back before it can be used again.

    Shipping moves a carrier to `departed`; pretending it is an available empty carrier in
    the warehouse would invent stock that is not there.
    """
    carrier = _carrier(session, carrier_code, lock=True)
    if carrier.carrier_status != "departed":
        raise ConflictError(
            f"carrier {carrier.code} is {carrier.carrier_status}; only a departed carrier "
            "can be recovered"
        )
    if not carrier.active:
        raise ConflictError(f"carrier {carrier.code} is retired")
    carrier.carrier_status = "available"
    if model is not None:
        carrier.model = model
    session.flush()
    return carrier


def _current_identities(session: Session, hu: HandlingUnit) -> list[int]:
    """What the HU holds right now - derived from the ledger, never from a content table.

    Nested content counts: a container physically carries whatever its children carry, so a
    parent's policy must be judged on the whole subtree (P0005.2 rework §2).
    """
    from factoryflow.services import hu_service

    return [int(item["identity_id"])
            for item in hu_service.contents(session, hu, include_nested=True)]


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
    if carrier.carrier_status == "departed":
        raise ConflictError(
            f"carrier {carrier.code} has departed the warehouse; recover it first"
        )
    carrier_allowed_for(session, hu=hu, carrier=carrier)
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
    # The carrier becomes part of the load: its own limits apply from now on.
    check_loaded_hu(session, hu)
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
