"""Handling-unit operations.

Reference: Q7 Simple WMS `api/wms/services/containers.py` (MIT, commit
d0b1cbe) — `CAN_HOLD` matrix, `nest`/`unnest` with cycle detection,
family-wide conserving move, and content read from the ledger.

Deliberate differences (see wms-reuse-provenance.md):
  * content is aggregated by `stock_ledger.hu_id` (FK), not a container code;
  * `hu_relation` records split/merge/repack/load/unload history;
  * no authoritative `hu_content` table.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.errors import EquipmentError
from factoryflow.domain.hu import (
    CAN_HOLD,
    HU_RELATION_KINDS,
    Carrier,
    HandlingUnit,
    HuRelation,
    HuType,
)
from factoryflow.domain.masterdata import Lot
from factoryflow.domain.models import InventoryIdentity, Location, StockBalance, StockLedger
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.domain.reservation import (
    ACTIVE_GROUP_STATES,
    ReservationAllocation,
    ReservationGroup,
    StockHold,
    StockHoldAllocation,
)
from factoryflow.services import locks
from factoryflow.errors import ConflictError, DataIntegrityError, ValidationError


# ------------------------------------------------------- occupancy guards
def _balance_rows_for_hus(session: Session, hu_ids: list[int]) -> list[StockBalance]:
    if not hu_ids:
        return []
    return list(
        session.execute(
            select(StockBalance)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(InventoryIdentity.hu_id.in_(hu_ids), StockBalance.on_hand != 0)
        ).scalars()
    )


#: `hu_relation.reason` carries the operator's reason for a container relation. The container
#: capabilities accept up to 255 characters for it, so the column holds the whole text and an
#: over-long reason is a clear refusal instead of a database error.
REASON_MAX = 255


def relation_reason(reason: str | None) -> str | None:
    """The reason as it may be stored on a HU relation; never truncated."""
    if reason is None:
        return None
    text = str(reason)
    if len(text) > REASON_MAX:
        raise ValidationError(
            f"reason may not exceed {REASON_MAX} characters (got {len(text)})")
    return text


def _open_allocations_for(
    session: Session, balance_rows: list[StockBalance]
) -> list[ReservationAllocation]:
    keys = {(b.location_id, b.identity_id) for b in balance_rows}
    if not keys:
        return []
    rows = session.execute(
        select(ReservationAllocation)
        .join(ReservationGroup, ReservationGroup.id == ReservationAllocation.group_id)
        .where(
            ReservationAllocation.state == "open",
            ReservationGroup.state.in_(ACTIVE_GROUP_STATES),
        )
        .with_for_update()
    ).scalars()
    return [a for a in rows if (a.location_id, a.identity_id) in keys]


def _hold_matches(session: Session, hold: StockHold, *, hu_ids: set[int],
                  keys: set[tuple[int, int]],
                  batch_of_identity: dict[int, int | None], location_ids: set[int]) -> bool:
    """Does this hold block the given HU family? One rule per scope (§2).

    scope     matched when
    --------  ---------------------------------------------------------------
    identity  the (location, identity) balance key is in the family
    location  the hold's location is any location occupied by the family
    hu        scope_ref contains one of the family's HU ids
    batch      the held lot is carried by any identity in the family
    """
    if hold.location_id is not None and hold.identity_id is not None:
        if (hold.location_id, hold.identity_id) in keys:
            return True
    if hold.scope == "location":
        # scope_ref may be a single id or a comma separated list.
        refs = {
            part.strip() for part in str(hold.scope_ref).split(",") if part.strip()
        }
        if refs & {str(i) for i in location_ids}:
            return True
        if hold.location_id is not None and hold.location_id in location_ids:
            return True
    if hold.scope == "hu":
        refs = {
            part.strip() for part in str(hold.scope_ref).split(",") if part.strip()
        }
        if refs & {str(i) for i in hu_ids}:
            return True
    if hold.scope == "batch":
        # batch -> Lot -> InventoryIdentity: the hold names a lot code/id.
        target = str(hold.scope_ref).strip()
        for identity_id, lot_id in batch_of_identity.items():
            if lot_id is None:
                continue
            if target in {str(lot_id)}:
                return True
            lot = session.get(Lot, lot_id)
            if lot is not None and target == lot.code:
                return True
    return False


def _open_holds_for(
    session: Session, hu_ids: list[int], balance_rows: list[StockBalance]
) -> list[StockHold]:
    """Every open hold whose scope intersects this HU family."""
    keys = {(b.location_id, b.identity_id) for b in balance_rows}
    location_ids = {b.location_id for b in balance_rows}
    batch_of_identity: dict[int, int | None] = {}
    for identity_id in {b.identity_id for b in balance_rows}:
        identity = session.get(InventoryIdentity, identity_id)
        batch_of_identity[identity_id] = identity.lot_id if identity else None

    holds = list(session.execute(select(StockHold).where(StockHold.state == "open")).scalars())
    return [
        hold
        for hold in holds
        if _hold_matches(
            session,
            hold,
            hu_ids=set(hu_ids),
            keys=keys,
            batch_of_identity=batch_of_identity,
            location_ids=location_ids,
        )
    ]


def assert_balance_integrity(balance_rows: list[StockBalance]) -> None:
    """Never clamp: a negative derived quantity is a defect to surface."""
    for balance in balance_rows:
        on_hand = balance.on_hand or Decimal(0)
        reserved = balance.reserved or Decimal(0)
        held = balance.held or Decimal(0)
        if on_hand < 0:
            raise DataIntegrityError(
                "negative on-hand while handling a HU",
                details={"location_id": balance.location_id,
                         "identity_id": balance.identity_id,
                         "on_hand": str(on_hand)},
            )
        if reserved + held > on_hand:
            raise DataIntegrityError(
                "reserved + held exceeds on-hand while handling a HU",
                details={
                    "location_id": balance.location_id,
                    "identity_id": balance.identity_id,
                    "on_hand": str(on_hand),
                    "reserved": str(reserved),
                    "held": str(held),
                },
            )


def _guard_source_balance(
    session: Session, *, location_id: int, identity_id: int, action: str
) -> None:
    """Refuse an identity-changing operation on reserved or frozen stock."""
    balance = session.execute(
        select(StockBalance)
        .where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if balance is None:
        return
    assert_balance_integrity([balance])
    if (balance.held or Decimal(0)) > 0:
        raise ConflictError(
            f"{action} refused: {balance.held} of this stock is frozen",
            details={"location_id": location_id, "identity_id": identity_id},
        )
    if (balance.reserved or Decimal(0)) > 0:
        raise ConflictError(
            f"{action} refused: {balance.reserved} of this stock is reserved",
            details={"location_id": location_id, "identity_id": identity_id},
        )


def move_held_with_stock(
    session: Session, *, rows: list[StockBalance], to_location_id: int
) -> int:
    """Relocate frozen quantity together with the stock (§2).

    ``rows`` must be the balance rows captured **before** the posting: after it
    the source rows are zero and would no longer be found by an ``on_hand != 0``
    filter, so the frozen quantity would silently stay behind.

    Frozen stock that stays behind becomes an orphan: the destination row shows
    ``held = 0`` while the hold record still claims quantity. Any inconsistency
    is raised, never clamped.
    """
    moved = 0
    for row in rows:
        if row.location_id == to_location_id:
            continue
        # Re-read under the row lock: the caller's `rows` were captured before
        # the warehouse lock, so their `held` may already be stale.
        source = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == row.location_id,
                StockBalance.identity_id == row.identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if source is None:
            continue
        held = source.held or Decimal(0)
        if held <= 0:
            continue

        target = session.execute(
            select(StockBalance)
            .where(
                StockBalance.location_id == to_location_id,
                StockBalance.identity_id == row.identity_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if target is None:
            raise DataIntegrityError(
                "cannot relocate a hold without a destination balance row",
                details={"location_id": to_location_id, "identity_id": row.identity_id},
            )

        source.held = Decimal(0)
        target.held = (target.held or Decimal(0)) + held

        # The materialised allocations move with the balance, and the hold master
        # record follows when it was pinned to the old key.
        for allocation in session.execute(
            select(StockHoldAllocation).where(
                StockHoldAllocation.location_id == row.location_id,
                StockHoldAllocation.identity_id == row.identity_id,
            )
        ).scalars():
            allocation.location_id = to_location_id
        for hold in session.execute(
            select(StockHold).where(
                StockHold.state == "open",
                StockHold.location_id == row.location_id,
                StockHold.identity_id == row.identity_id,
            )
        ).scalars():
            hold.location_id = to_location_id
        moved += 1
    return moved


def relocate_reserved_with_stock(
    session: Session,
    *,
    allocations: list[ReservationAllocation],
    to_location_id: int,
) -> None:
    """Move the reserved quantity of each allocation to the destination balance.

    Reserved follows the stock: the source row is decremented by exactly the
    allocation remainder and the destination row is incremented by the same
    amount, in the caller's transaction. A source row that cannot cover the
    remainder is a data defect — it is raised, never clamped.
    """
    for allocation in allocations:
        if allocation.location_id == to_location_id:
            continue
        remaining = allocation.remaining
        if remaining > 0:
            source = session.execute(
                select(StockBalance)
                .where(
                    StockBalance.location_id == allocation.location_id,
                    StockBalance.identity_id == allocation.identity_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            target = session.execute(
                select(StockBalance)
                .where(
                    StockBalance.location_id == to_location_id,
                    StockBalance.identity_id == allocation.identity_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if source is None or target is None:
                raise DataIntegrityError(
                    "cannot relocate a reservation without both balance rows",
                    details={
                        "allocation_id": allocation.id,
                        "identity_id": allocation.identity_id,
                        "to_location_id": to_location_id,
                    },
                )
            have = source.reserved or Decimal(0)
            if have < remaining:
                raise DataIntegrityError(
                    "source balance reserved is lower than the allocation remainder",
                    details={
                        "allocation_id": allocation.id,
                        "reserved": str(have),
                        "remaining": str(remaining),
                    },
                )
            source.reserved = have - remaining
            target.reserved = (target.reserved or Decimal(0)) + remaining
        allocation.location_id = to_location_id


def _target_location_for(allocation: ReservationAllocation, rows: list[StockBalance]) -> int:
    for balance in rows:
        if balance.identity_id == allocation.identity_id:
            return balance.location_id
    return allocation.location_id


def _guard_occupancy(
    session: Session,
    *,
    hu_ids: list[int],
    action: str,
    relocate_reservations: bool,
    allow_held: bool,
    reason: str | None,
) -> None:
    """Block or relocate the stock occupancy around a HU operation (§三).

      * a HU holding reserved stock may only move when the reservation can be
        relocated atomically; identity-changing operations must refuse;
      * any open hold blocks the operation unless explicitly overridden;
      * quantities are never silently clamped.
    """
    rows = _balance_rows_for_hus(session, hu_ids)
    assert_balance_integrity(rows)

    holds = _open_holds_for(session, hu_ids, rows)
    if holds:
        from factoryflow.domain.incident import StockIncident
        if session.scalar(select(StockIncident.id).where(StockIncident.hold_id.in_([h.id for h in holds]))):
            raise ConflictError("容器内有异常保护，请先从库存异常原案处理。")
    if holds and not allow_held:
        raise ConflictError(
            f"HU is frozen ({action} refused): {len(holds)} open hold(s)",
            details={
                "action": action,
                "holds": [h.reason_code for h in holds],
                "hint": "pass allow_held=True with a reason to override",
            },
        )
    if holds and allow_held and not reason:
        raise ValidationError("overriding a hold requires an explicit reason")

    allocations = _open_allocations_for(session, rows)
    if not allocations:
        return []
    if not relocate_reservations:
        raise ConflictError(
            f"HU carries {len(allocations)} open reservation allocation(s); "
            f"{action} would keep them pinned to the old balance key",
            details={"action": action, "allocations": [a.id for a in allocations]},
        )
    # Caller relocates exactly these rows after the posting, in the same txn.
    return allocations


# ------------------------------------------------------------------ create
def create_hu(
    session: Session,
    *,
    code: str,
    owner_id: int,
    hu_type: str = "pallet",
    warehouse_id: int,
    sscc: str | None = None,
    carrier_id: int | None = None,
) -> HandlingUnit:
    # A type is legal if it is a registered master-data row in `active` state, or one of
    # the legacy literals that the matrix still knows. Anything else - including a disabled
    # or unverified type - is refused here, at the single creation entry point.
    from factoryflow.services import equipment_service

    hu_type_code = None
    registered = session.scalar(select(HuType).where(HuType.code == hu_type))
    if registered is not None:
        if registered.status != "active":
            raise ValidationError(
                f"HU type {hu_type!r} is {registered.status}; it cannot be used for new HUs"
            )
        hu_type_code = registered.code
    elif hu_type not in CAN_HOLD:
        raise ValidationError(f"unknown HU type {hu_type!r}", details={"allowed": sorted(CAN_HOLD)})
    dup = session.execute(select(HandlingUnit).where(HandlingUnit.code == code)).scalar_one_or_none()
    if dup:
        raise ConflictError(f"HU code {code!r} already exists")
    hu = HandlingUnit(
        code=code, owner_id=owner_id, hu_type=hu_type,
        hu_type_code=hu_type_code,
        warehouse_id=warehouse_id, sscc=sscc, status="empty",
    )
    session.add(hu)
    session.flush()
    if carrier_id is not None:
        # One lifecycle: attaching at creation goes through the same rule as binding later.
        carrier = session.get(Carrier, carrier_id)
        if carrier is None:
            raise ValidationError(f"unknown carrier {carrier_id}")
        equipment_service.bind_carrier(session, carrier_code=carrier.code, hu=hu)
    return hu


def sscc_check_digit(body: str) -> str:
    """GS1 mod-10 (Q7 `sscc_check_digit`)."""
    total = 0
    for index, char in enumerate(reversed(body)):
        digit = int(char)
        total += digit * (3 if index % 2 == 0 else 1)
    return str((10 - total % 10) % 10)


def make_sscc(prefix: str, extension: int, serial: int) -> str:
    body = f"{extension}{prefix}{serial:0{17 - len(prefix) - 1}d}"
    return body + sscc_check_digit(body)


# -------------------------------------------------------------- hierarchy
def descendants(session: Session, hu: HandlingUnit) -> list[HandlingUnit]:
    """Breadth-first, cycle-safe (Q7 `descendants`)."""
    out: list[HandlingUnit] = []
    queue = list(hu.children)
    seen = {hu.id}
    while queue:
        child = queue.pop(0)
        if child.id in seen:
            continue
        seen.add(child.id)
        out.append(child)
        queue.extend(child.children)
    return out


def _guard_staged_boxes(session: Session, hu_ids: list[int]) -> None:
    """跨位或嵌套会改变已核对的箱位关系，须先按原单撤装。"""
    from factoryflow.domain.outbound import StagingBinding

    if session.scalar(select(StagingBinding.id).where(
            StagingBinding.hu_id.in_(hu_ids), StagingBinding.packing_unit_id.is_not(None),
            StagingBinding.state.in_(("bound", "partially_shipped")))):
        raise ConflictError("容器有已装箱的出库货物，请先按原单撤装。")


def _family(session, hu):
    chain = _ancestors(session, hu)
    root = chain[-1] if chain else hu
    return [root, *descendants(session, root)]


def _same_place(session, members, location_id=None):
    """An in-place operation may place an unlocated empty unit, never move goods."""
    known = {m.location_id for m in members if m.location_id is not None}
    if location_id is not None:
        known.add(location_id)
    balances = _balance_rows_for_hus(session, [m.id for m in members])
    known.update(b.location_id for b in balances)
    if len(known) > 1:
        raise ConflictError("容器与库存库位不一致，请先核实位置并完成移库。")
    return next(iter(known), None)


def _composition(session, hu):
    """Refresh the handling state of open units after changing their contents."""
    for member in [hu, *_ancestors(session, hu)]:
        if member.status in ("empty", "loading"):
            occupied = member.children or _balance_rows_for_hus(session, [member.id])
            member.status = "loading" if occupied else "empty"
    session.flush()


def _nesting_facts(session, hu, parent):
    from factoryflow.domain.counting import CountScope
    from factoryflow.domain.transfer import TaskTransit

    family = {m.id: m for m in [*_family(session, hu), *_family(session, parent)]}
    if any((m.owner_id, m.warehouse_id) != (hu.owner_id, hu.warehouse_id)
           for m in family.values()):
        raise ConflictError("请使用同仓同货主的容器。")
    if any(m.status not in ("empty", "loading") for m in family.values()):
        raise ConflictError("请先核实容器状态。")
    ids = list(family)
    place = _same_place(session, family.values())
    if place is not None and session.scalar(select(CountScope.id).filter_by(
            state="active", location_id=place)):
        raise ConflictError("库位正在盘点，不能调整嵌套。")
    if _stack_position_of(session, hu.id) or session.scalar(select(TaskTransit.id).where(
            TaskTransit.state == "PENDING",
            TaskTransit.from_hu_id.in_(ids) | TaskTransit.to_hu_id.in_(ids))):
        raise ConflictError("请先处理堆叠位置或在途任务。")
    _guard_staged_boxes(session, ids)
    assert_content_changeable(session, *family.values())
    _guard_occupancy(session, hu_ids=ids, action="nest", relocate_reservations=False,
                     allow_held=False, reason=None)
    for member in family.values():
        member.location_id = place


class NestingOwnerConflict(EquipmentError):
    """Owner mixing is an equipment refusal, even for an empty child."""

    def __init__(self) -> None:
        super().__init__(internal="containers with different owners cannot be nested")


def nest(session: Session, *, hu: HandlingUnit, parent: HandlingUnit, actor: str = "system") -> None:
    if hu.id == parent.id:
        raise ValidationError("a HU cannot contain itself")
    if hu.warehouse_id != parent.warehouse_id:
        raise ValidationError("a HU can only nest in the same warehouse")
    locks.acquire_scope_lock(session, hu.warehouse_id)
    session.flush()
    session.refresh(hu)
    session.refresh(parent)
    if hu.owner_id != parent.owner_id:
        raise NestingOwnerConflict()
    _guard_staged_boxes(session, [hu.id, parent.id])
    if parent.status not in ("empty", "loading"):
        raise ConflictError(f"parent HU {parent.code} is {parent.status}, cannot accept children")
    from factoryflow.services import equipment_service
    from factoryflow.services.equipment_service import (
        assert_nested_content_mixes,
        assert_nesting_allowed,
    )

    # One rule source (equipment_service): the configured `can_hold` list, or the built-in
    # matrix when nothing is configured. An explicit empty list forbids nesting.
    assert_nesting_allowed(session, child=hu, parent=parent)
    # The child's whole subtree is judged by the parent's mixing policy, not just the child.
    assert_nested_content_mixes(session, hu=parent, child=hu)
    # Cycle check: the parent must not already be inside the child.
    if parent.id in {c.id for c in descendants(session, hu)}:
        raise ValidationError(f"{parent.code} is already inside {hu.code}")
    if hu.warehouse_id != parent.warehouse_id:
        raise ValidationError("a HU can only nest in the same warehouse")

    assert_content_changeable(session, parent)
    equipment_service.assert_hu_type_active(session, parent)
    _assert_parent_chain_has_room(session, parent)
    if hu.parent_hu_id is not None:
        raise ConflictError("已嵌套，请先从原容器取出。")
    _nesting_facts(session, hu, parent)
    for ancestor in _ancestors(session, parent):
        assert_nested_content_mixes(session, hu=ancestor, child=hu)
    hu.parent = parent
    session.flush()
    _composition(session, parent)
    equipment_service.check_loaded_hu(session, parent)
    session.add(
        HuRelation(kind="nest", from_hu_id=hu.id, to_hu_id=parent.id, actor=actor)
    )
    session.flush()


def _ancestors(session: Session, hu: HandlingUnit) -> list[HandlingUnit]:
    """The containers above `hu`, nearest first (cycle-safe)."""
    chain: list[HandlingUnit] = []
    seen: set[int] = set()
    current = hu.parent
    while current is not None and current.id not in seen:
        seen.add(current.id)
        chain.append(current)
        current = current.parent
    return chain


def _assert_parent_chain_has_room(session: Session, parent: HandlingUnit) -> None:
    """Nesting is only legal if every container above also accepts the new child type."""
    from factoryflow.services.equipment_service import assert_nesting_allowed

    for ancestor in _ancestors(session, parent):
        assert_nesting_allowed(session, child=parent, parent=ancestor)


def unnest(session: Session, *, hu: HandlingUnit, actor: str = "system") -> None:
    locks.acquire_scope_lock(session, hu.warehouse_id)
    session.flush()
    session.refresh(hu)
    parent = hu.parent
    if parent is None:
        raise ConflictError("该容器不在其他容器内。")
    session.refresh(parent)
    _nesting_facts(session, hu, parent)
    parent_id = parent.id
    hu.parent = None
    session.flush()
    _composition(session, parent)
    session.add(HuRelation(kind="unnest", from_hu_id=hu.id, to_hu_id=parent_id, actor=actor))
    session.flush()


# ------------------------------------------------------------- content read
def content_codes(session: Session, hu: HandlingUnit, *, include_nested: bool = False) -> list[int]:
    codes = [hu.id]
    if include_nested:
        codes += [c.id for c in descendants(session, hu)]
    return codes


def contents(session: Session, hu: HandlingUnit, *, include_nested: bool = False) -> list[dict]:
    """Current content, derived from the ledger (never from a content table).

    `SUM(qty_change) HAVING <> 0`, `MIN(received_at)` for the FIFO date, owner
    isolation on both ledger and identity (F07).
    """
    hu_ids = content_codes(session, hu, include_nested=include_nested)
    rows = session.execute(
        select(
            StockLedger.identity_id,
            StockLedger.uom,
            func.sum(StockLedger.qty_change).label("qty"),
            func.min(StockLedger.at).label("first_at"),
        )
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(
            StockLedger.hu_id.in_(hu_ids),
            StockLedger.owner_id == hu.owner_id,
            InventoryIdentity.owner_id == hu.owner_id,
            InventoryIdentity.hu_id == StockLedger.hu_id,
        )
        .group_by(StockLedger.identity_id, StockLedger.uom)
        .having(func.sum(StockLedger.qty_change) != 0)
        .order_by(StockLedger.identity_id)
    ).all()
    out = []
    for identity_id, uom, qty, first_at in rows:
        identity = session.get(InventoryIdentity, identity_id)
        out.append(
            {
                "identity_id": identity_id,
                "product_id": identity.product_id if identity else None,
                "lot_id": identity.lot_id if identity else None,
                "quality_status": identity.quality_status if identity else None,
                "qty": str(qty),
                "uom": uom,
                "first_at": first_at,
            }
        )
    return out


def sync_position(session: Session, hu: HandlingUnit) -> int | None:
    """Point the HU at the location that actually holds its content.

    A pallet that is picked as a whole stays one physical thing: when all of its content
    sits in a single location, its `location_id` must follow. When the content is spread
    over several locations the HU is **not** silently teleported - the position is left
    alone and `I-B6` reports it, because a pallet cannot be in two places at once and the
    fix has to be a real split, not a guess.
    """
    rows = session.execute(
        select(StockBalance.location_id, func.sum(StockBalance.on_hand))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.hu_id == hu.id)
        .group_by(StockBalance.location_id)
    ).all()
    occupied = [location_id for location_id, qty in rows if qty and qty != 0]
    if len(occupied) != 1:
        return None
    if hu.location_id != occupied[0]:
        hu.location_id = occupied[0]
        session.flush()
    return occupied[0]


def assert_content_changeable(session: Session, *hus: HandlingUnit) -> None:
    """A sealed packing unit is a closed fact: its content may not change any more.

    The whole ancestor chain is checked: loading a child changes what its parents carry, so
    a sealed parent must refuse a nested child's load just as it refuses its own.
    """
    from factoryflow.services import packing_unit_service

    seen: set[int] = set()
    for hu in hus:
        if hu is None:
            continue
        for current in [hu, *_ancestors(session, hu)]:
            if current is None or current.id in seen:
                continue
            seen.add(current.id)
            if packing_unit_service.live_unit_state(session, current) == "sealed":
                raise ConflictError(
                    f"HU {current.code} is sealed in a packing unit; "
                    "reopen it before changing content"
                )


def content_total(session: Session, hu: HandlingUnit, *, include_nested: bool = False) -> Decimal:
    return sum(
        (Decimal(item["qty"]) for item in contents(session, hu, include_nested=include_nested)),
        Decimal(0),
    )


# ------------------------------------------------------------------ move
#: Historical private name; kept as an alias so existing call sites keep working.
_move_reserved_with_stock = relocate_reserved_with_stock


def move(
    session: Session,
    *,
    hu: HandlingUnit,
    to_location_id: int,
    command_ref: str,
    actor: str = "system",
    reason: str | None = None,
    allow_held: bool = False,
    movement_type: str = "hu_move",
) -> Decimal:
    """Move the HU and its whole family; conserving per identity (Q7 `move`).

    ``movement_type`` lets a caller label *why* the load moved (e.g. `putaway`)
    without forking a second posting path: the movement is still one conserving
    `-q @from / +q @to` pair produced by `post()`.

    Reserved stock moves together with the HU: the allocations are relocated in
    the same transaction. A frozen HU is refused unless ``allow_held`` is given
    with a reason (P0004.1.1 §三).
    """
    to_location = session.get(Location, to_location_id)
    if to_location is None:
        raise ValidationError(f"unknown location {to_location_id}")
    from factoryflow.services import resource_service, stack_service

    if hu.parent_hu_id is not None:
        raise ConflictError("请移动整托或先解除嵌套。")
    # A whole-pallet move must still fit physically, and a stacked target needs a free
    # position - otherwise the HU would stand on top of nothing.
    verdict = resource_service.evaluate(session, location=to_location, hu=hu)
    if not verdict["allowed"]:
        raise EquipmentError(
            f"location {to_location.code} refuses the load: {', '.join(verdict['reasons'])}"
        )
    # Taking a load out of a stack requires it to be reachable; a blocked load must be
    # unblocked by a removal task first, never moved "because the caller asked".
    current = stack_service.reachability(session, hu)
    if current["state"] == stack_service.SHUTTLE_REQUIRED:
        raise EquipmentError(
            f"HU {hu.code} sits in device-based storage; movement is not proven"
        )
    if current["state"] != stack_service.DIRECT:
        raise EquipmentError(
            f"HU {hu.code} is not directly reachable ({current['state']}); move "
            f"{', '.join(current.get('blocker_codes') or ['the blocking load'])} first"
        )
    target_stack = resource_service.stack_of(session, location_id=to_location.id)
    if target_stack is not None:
        free = stack_service.free_positions(session, stack=target_stack, for_hu=hu)
        if not free:
            raise EquipmentError(
                f"stack {target_stack.code} at {to_location.code} has no legal position "
                f"for {hu.code}"
            )
    if to_location.warehouse_id != hu.warehouse_id:
        raise ValidationError("use a transfer for another warehouse")
    if hu.location_id == to_location_id:
        raise ValidationError(f"{hu.code} is already at {to_location.code}")

    # A HU move relocates a whole family (reserved, held, allocations), which is
    # a scope-level mutation: take the exclusive level so it can never interleave
    # with hold create/release, a rebuild, or another family move.
    locks.acquire_scope_lock(session, hu.warehouse_id)

    family = [hu, *descendants(session, hu)]
    _guard_staged_boxes(session, [member.id for member in family])
    occupancy_rows = _balance_rows_for_hus(session, [m.id for m in family])
    pinned_allocations = _guard_occupancy(
        session,
        hu_ids=[m.id for m in family],
        action="move",
        relocate_reservations=True,
        allow_held=allow_held,
        reason=reason,
    )
    if pinned_allocations and movement_type not in ("production_supply", "production_return"):
        from factoryflow.services.production_progress import in_use
        if in_use(session, [a.group_id for a in pinned_allocations]):
            raise ConflictError("容器已用于工单备料，须从原工单处理。")
    items: list[tuple[HandlingUnit, int, int, Decimal, str]] = []
    for member in family:
        if member.location_id is None:
            continue
        for row in session.execute(
            select(StockBalance, InventoryIdentity)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(
                StockBalance.location_id == member.location_id,
                InventoryIdentity.hu_id == member.id,
            )
        ).all():
            if row[0].on_hand == 0:
                continue
            items.append((member, row[0].identity_id, row[0].location_id, row[0].on_hand, row[0].uom))

    if not items:
        stack_service.release(session, hu=hu)
        for member in family:
            member.location_id = to_location_id
        stack_service.place_in_first_free(session, hu=hu, location_id=to_location_id)
        relocate_reserved_with_stock(
            session, allocations=pinned_allocations or [], to_location_id=to_location_id
        )
        move_held_with_stock(
            session, rows=occupancy_rows, to_location_id=to_location_id
        )
        session.flush()
        return Decimal(0)

    lines = []
    moved = Decimal(0)
    for member, identity_id, source_location, qty, uom in items:
        common = dict(
            product_id=session.get(InventoryIdentity, identity_id).product_id,
            uom=uom,
            movement_type=movement_type,
            actor=actor,
            note=reason or f"HU {hu.code}",
            identity_id=identity_id,
        )
        lines.append(PostingLine(location_id=source_location, qty_change=-qty, **common))
        lines.append(PostingLine(location_id=to_location_id, qty_change=qty, **common))
        moved += qty
    movement = post(
        session,
        command_ref=command_ref,
        payload_hash=compute_payload_hash(lines),
        lines=lines,
        conserving=True,
    )
    if movement_type == "putaway" and movement.replayed:
        raise ConflictError("该载具已有上架流水，请核对实物与任务。")
    # Physical occupancy follows the move: the old position is released and the HU lands in
    # the target stack's first free position, so stack state cannot drift from HU position.
    stack_service.release(session, hu=hu)
    for member in family:
        member.location_id = to_location_id
    stack_service.place_in_first_free(session, hu=hu, location_id=to_location_id)
    # Reserved stock follows the HU in the same transaction. Use the allocations
    # captured by the guard *before* the posting: after it they still point at
    # the old balance key, so a fresh lookup would find nothing to move.
    relocate_reserved_with_stock(
        session, allocations=pinned_allocations or [], to_location_id=to_location_id
    )
    # Frozen quantity follows the stock too, or it is left behind as an orphan.
    move_held_with_stock(session, rows=occupancy_rows, to_location_id=to_location_id)
    session.add(HuRelation(kind="nest", from_hu_id=hu.id, to_hu_id=None,
                           actor=actor, reason=relation_reason(reason) or "move"))
    from factoryflow.services import equipment_service as _equipment

    _equipment.check_loaded_hu(session, hu)
    session.flush()
    return moved


# ------------------------------------------------- split / merge / repack
def _stack_position_of(session: Session, hu_id: int):
    from factoryflow.domain.masterdata import StackPosition

    return session.scalar(select(StackPosition).where(
        StackPosition.occupied_by_hu_id == hu_id))


def _same_origin(session, identity_id, source, target, location_id):
    identity = session.get(InventoryIdentity, identity_id)
    if not identity or identity.hu_id != (source.id if source else None):
        raise ConflictError("库存身份与本次实物来源不一致。")
    location = session.get(Location, location_id) if location_id else None
    for unit in (source, target):
        if unit is not None:
            if location is None or unit.warehouse_id != location.warehouse_id:
                raise ConflictError("容器与实物库位必须属于同一仓库。")
            if unit.owner_id != identity.owner_id:
                raise ConflictError("库存与容器所属货主不一致。")
            family = _family(session, unit)
            place = _same_place(session, family, location_id)
            if target is unit and len(family) > 1:
                for member in family:
                    member.location_id = place
    if source and target and source.id == target.id:
        raise ConflictError("请选择不同的目标容器。")


def _identity_transition(
    session: Session,
    *,
    command_ref: str,
    actor: str,
    location_id: int,
    from_identity_id: int,
    to_hu_id: int | None,
    qty: Decimal,
    kind: str,
    reason: str | None = None,
) -> int:
    """Conserving `-q @old / +q @new` at one location (D0007 §3.3)."""
    from_identity = session.get(InventoryIdentity, from_identity_id)
    if from_identity is None:
        raise ValidationError(f"unknown identity {from_identity_id}")

    lines = [
        PostingLine(
            location_id=location_id,
            product_id=from_identity.product_id,
            qty_change=-qty,
            uom=from_identity.uom,
            movement_type=f"hu_{kind}_out",
            actor=actor,
            identity_id=from_identity.id,
            note=reason,
        ),
        PostingLine(
            location_id=location_id,
            product_id=from_identity.product_id,
            qty_change=qty,
            uom=from_identity.uom,
            movement_type=f"hu_{kind}_in",
            actor=actor,
            owner_id=from_identity.owner_id,
            quality_status=from_identity.quality_status,
            batch=None,
            hu_id=to_hu_id,
            note=reason,
        ),
    ]
    # Keep the lot and the serial when the identity carries them (posting resolves them by
    # code). A serialised piece must stay the same piece across a container transition -
    # dropping the serial would create a second "unknown" piece of the same product.
    if from_identity.lot_id is not None:
        from factoryflow.domain.masterdata import Lot

        lot = session.get(Lot, from_identity.lot_id)
        if lot is not None:
            lines[1].batch = lot.code
    if from_identity.serial_id is not None:
        from factoryflow.domain.masterdata import Serial

        serial = session.get(Serial, from_identity.serial_id)
        if serial is not None:
            lines[1].serial_no = serial.serial_no
    result = post(
        session,
        command_ref=command_ref,
        payload_hash=compute_payload_hash(lines),
        lines=lines,
        conserving=True,
    )
    # Posting Core sorts by balance key for locking. Unloading into an older
    # loose identity therefore posts the positive side *first*.
    return next(row.identity_id for row in result.ledger_rows if row.qty_change > 0)


def load(
    session: Session, *, hu: HandlingUnit, location_id: int, identity_id: int,
    qty: Decimal, command_ref: str, actor: str = "system",
    allow_held: bool = False, reason: str | None = None,
) -> int:
    """Put stock into an HU (散货 → HU): conserving identity transition.

    Refused while the source balance is reserved or frozen: the transition
    changes the balance key, which would strand the occupancy (§三).
    """
    from factoryflow.services import equipment_service
    from factoryflow.services.equipment_service import (
        assert_ancestors_allow,
        assert_mixing_allowed,
    )

    # Mixing is a property of the logistics unit, checked against the persisted identities
    # before the conserving transition touches any balance (P0005.2 §3.2).
    assert_mixing_allowed(session, hu=hu, identity_ids=[identity_id])
    assert_content_changeable(session, hu)
    assert_ancestors_allow(session, hu=hu, identity_ids=[identity_id])
    equipment_service.assert_hu_type_active(session, hu)
    _guard_occupancy(
        session, hu_ids=[hu.id], action="load", relocate_reservations=False,
        allow_held=allow_held, reason=reason,
    )
    _guard_source_balance(session, location_id=location_id, identity_id=identity_id,
                          action="load")
    _same_origin(session, identity_id, None, hu, location_id)
    new_identity = _identity_transition(
        session, command_ref=f"{command_ref}:load", actor=actor, location_id=location_id,
        from_identity_id=identity_id, to_hu_id=hu.id, qty=qty, kind="load",
        reason=relation_reason(reason),
    )
    _composition(session, hu)
    # the container follows its content: leaving a stale position makes every later in-place
    # operation (split, merge, repack) post against the wrong place.
    sync_position(session, hu)
    equipment_service.check_loaded_hu(session, hu)
    session.add(HuRelation(kind="load", to_hu_id=hu.id, identity_id=new_identity,
                           qty=qty, actor=actor, command_ref=command_ref))
    session.flush()
    return new_identity


def unload(
    session: Session, *, hu: HandlingUnit, identity_id: int, qty: Decimal,
    command_ref: str, actor: str = "system",
    allow_held: bool = False, reason: str | None = None,
) -> int:
    """Take stock out of an HU (HU → 散货). Refused while occupied (§三)."""
    from factoryflow.services import equipment_service
    from factoryflow.services.equipment_service import assert_ancestors_allow

    assert_content_changeable(session, hu)
    assert_ancestors_allow(session, hu=hu, identity_ids=[identity_id])
    equipment_service.assert_hu_type_active(session, hu)
    if hu.location_id is None:
        raise ValidationError(f"HU {hu.code} has no location")
    _guard_occupancy(
        session, hu_ids=[hu.id], action="unload", relocate_reservations=False,
        allow_held=allow_held, reason=reason,
    )
    _guard_source_balance(session, location_id=hu.location_id, identity_id=identity_id,
                          action="unload")
    _same_origin(session, identity_id, hu, None, hu.location_id)
    new_identity = _identity_transition(
        session, command_ref=f"{command_ref}:unload", actor=actor,
        location_id=hu.location_id, from_identity_id=identity_id, to_hu_id=None,
        qty=qty, kind="unload",
    )
    _composition(session, hu)
    session.add(HuRelation(kind="unload", from_hu_id=hu.id, identity_id=new_identity,
                           qty=qty, actor=actor, command_ref=command_ref))
    # Reducing a load must stay possible even if the location or stack is already over a
    # limit - otherwise an over-limit warehouse could never be recovered.
    equipment_service.check_loaded_hu(session, hu, allow_relief=True)
    session.flush()
    return new_identity


def repack(
    session: Session, *, from_hu: HandlingUnit, to_hu: HandlingUnit, identity_id: int,
    qty: Decimal, command_ref: str, actor: str = "system", reason: str | None = None,
    allow_held: bool = False,
) -> int:
    """Change the container of stock (箱→托), conserving quantity. Refused while occupied."""
    from factoryflow.services import equipment_service

    assert_content_changeable(session, from_hu, to_hu)
    equipment_service.assert_hu_type_active(session, to_hu)
    if from_hu.location_id is None:
        raise ValidationError(f"HU {from_hu.code} has no location")
    _guard_occupancy(
        session, hu_ids=[from_hu.id], action="repack", relocate_reservations=False,
        allow_held=allow_held, reason=reason,
    )
    from factoryflow.services.equipment_service import (
        assert_ancestors_allow,
        assert_mixing_allowed,
    )

    assert_mixing_allowed(session, hu=to_hu, identity_ids=[identity_id])
    assert_ancestors_allow(session, hu=to_hu, identity_ids=[identity_id])
    _guard_source_balance(
        session, location_id=from_hu.location_id, identity_id=identity_id, action="repack"
    )
    _same_origin(session, identity_id, from_hu, to_hu, from_hu.location_id)
    new_identity = _identity_transition(
        session, command_ref=f"{command_ref}:repack", actor=actor,
        location_id=from_hu.location_id, from_identity_id=identity_id,
        to_hu_id=to_hu.id, qty=qty, kind="repack", reason=reason,
    )
    _composition(session, from_hu)
    _composition(session, to_hu)
    session.add(HuRelation(kind="repack", from_hu_id=from_hu.id, to_hu_id=to_hu.id,
                           identity_id=new_identity, qty=qty, actor=actor,
                           command_ref=command_ref, reason=relation_reason(reason)))
    equipment_service.check_loaded_hu(session, from_hu, allow_relief=True)
    equipment_service.check_loaded_hu(session, to_hu)
    session.flush()
    return new_identity


def split(
    session: Session, *, hu: HandlingUnit, identity_id: int, qty: Decimal,
    new_hu: HandlingUnit, command_ref: str, actor: str = "system",
    allow_held: bool = False, reason: str | None = None,
) -> int:
    """Move part of an HU's content into a new HU (same location). Refused while occupied."""
    from factoryflow.services import equipment_service

    assert_content_changeable(session, hu, new_hu)
    # The split posts two ledger lines at the container's location, so that location has to be a
    # fact. A container whose position is unknown (empty, or content spread over several places)
    # cannot be split in place - refuse instead of posting to nowhere.
    location_id = hu.location_id or sync_position(session, hu)
    if location_id is None:
        raise ValidationError(
            f"container {hu.code} has no single location: its content is empty or spread over "
            "several locations, so it cannot be split in place"
        )
    equipment_service.assert_hu_type_active(session, new_hu)
    _guard_occupancy(
        session, hu_ids=[hu.id], action="split", relocate_reservations=False,
        allow_held=allow_held, reason=reason,
    )
    from factoryflow.services.equipment_service import (
        assert_ancestors_allow,
        assert_mixing_allowed,
    )

    assert_mixing_allowed(session, hu=new_hu, identity_ids=[identity_id])
    assert_ancestors_allow(session, hu=new_hu, identity_ids=[identity_id])
    if location_id is not None:
        _guard_source_balance(
            session, location_id=location_id, identity_id=identity_id, action="split"
        )
    # the new container takes the position before its content is written, so every ledger line
    # names a real location
    _same_origin(session, identity_id, hu, new_hu, location_id)
    new_hu.location_id = location_id
    hu.location_id = location_id
    new_identity = _identity_transition(
        session, command_ref=f"{command_ref}:split", actor=actor,
        location_id=location_id, from_identity_id=identity_id, to_hu_id=new_hu.id,
        qty=qty, kind="split",
    )
    _composition(session, hu)
    _composition(session, new_hu)
    session.add(HuRelation(kind="split", from_hu_id=hu.id, to_hu_id=new_hu.id,
                           identity_id=new_identity, qty=qty, actor=actor,
                           command_ref=command_ref))
    equipment_service.check_loaded_hu(session, hu, allow_relief=True)
    equipment_service.check_loaded_hu(session, new_hu)
    session.flush()
    return new_identity


def merge_hus(
    session: Session, *, sources: list[HandlingUnit], target: HandlingUnit,
    command_ref: str, actor: str = "system",
    allow_held: bool = False, reason: str | None = None,
) -> list[int]:
    """Move every identity of the sources into the target HU. Refused while occupied."""
    from factoryflow.services import equipment_service

    if target.location_id is None:
        raise ValidationError(f"target HU {target.code} has no location")
    assert_content_changeable(session, *sources, target)
    equipment_service.assert_hu_type_active(session, target)
    _guard_occupancy(
        session,
        hu_ids=[h.id for h in [*sources, target]],
        action="merge",
        relocate_reservations=False,
        allow_held=allow_held,
        reason=reason,
    )
    from factoryflow.services.equipment_service import (
        assert_ancestors_allow,
        assert_mixing_allowed,
    )

    moved = [item["identity_id"] for source in sources for item in contents(session, source)]
    if moved:
        # Merging changes the target's content: its policy applies to every identity.
        assert_mixing_allowed(session, hu=target, identity_ids=moved)
        assert_ancestors_allow(session, hu=target, identity_ids=moved)
    new_ids: list[int] = []
    index = 0
    for source in sources:
        for item in contents(session, source):
            _same_origin(session, item["identity_id"], source, target, source.location_id)
            index += 1
            new_ids.append(
                _identity_transition(
                    session, command_ref=f"{command_ref}:merge:{index}", actor=actor,
                    location_id=source.location_id, from_identity_id=item["identity_id"],
                    to_hu_id=target.id, qty=Decimal(item["qty"]), kind="merge",
                )
            )
        _composition(session, source)
        session.add(HuRelation(kind="merge", from_hu_id=source.id, to_hu_id=target.id,
                               actor=actor, command_ref=command_ref))
    session.flush()

    from factoryflow.services import equipment_service as _equipment

    _composition(session, target)
    _equipment.check_loaded_hu(session, target)
    return new_ids


# ------------------------------------------------------------ reconciliation
def reconcile_hus(session: Session, *, warehouse_id: int | None = None) -> list[dict]:
    """Two consistency rules from wms-domain-model §4.1b (F07)."""
    problems: list[dict] = []

    # ① ledger.hu_id must equal the identity's hu_id.
    for row in session.execute(
        select(StockLedger.id, StockLedger.hu_id, InventoryIdentity.hu_id)
        .join(InventoryIdentity, InventoryIdentity.id == StockLedger.identity_id)
        .where(StockLedger.hu_id.is_distinct_from(InventoryIdentity.hu_id))
    ).all():
        problems.append(
            {"rule": "ledger_identity_hu_mismatch", "ledger_id": row[0],
             "ledger_hu": row[1], "identity_hu": row[2]}
        )

    # ② HU location must equal the location of its non-zero balances.
    stmt = (
        select(HandlingUnit.id, HandlingUnit.code, HandlingUnit.location_id,
               StockBalance.location_id)
        .join(InventoryIdentity, InventoryIdentity.hu_id == HandlingUnit.id)
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .where(StockBalance.on_hand != 0)
        .where(HandlingUnit.location_id.is_distinct_from(StockBalance.location_id))
    )
    if warehouse_id is not None:
        stmt = stmt.where(HandlingUnit.warehouse_id == warehouse_id)
    for hu_id, code, hu_loc, balance_loc in session.execute(stmt).all():
        problems.append(
            {"rule": "hu_location_mismatch", "hu_id": hu_id, "hu_code": code,
             "hu_location_id": hu_loc, "balance_location_id": balance_loc}
        )
    return problems


def history(session: Session, hu: HandlingUnit) -> list[dict]:
    """Append-only HU relation history for one HU."""
    rows = session.execute(
        select(HuRelation)
        .where((HuRelation.from_hu_id == hu.id) | (HuRelation.to_hu_id == hu.id))
        .order_by(HuRelation.id)
    ).scalars()
    return [
        {
            "kind": r.kind, "from_hu_id": r.from_hu_id, "to_hu_id": r.to_hu_id,
            "identity_id": r.identity_id, "qty": None if r.qty is None else str(r.qty),
            "command_ref": r.command_ref, "actor": r.actor, "at": r.at,
        }
        for r in rows
    ]
