"""The unified stock posting service — the only writer of the ledger.

Design is derived from Q7 Simple WMS (MIT, commit d0b1cbe) with two fixes:
  * RB-001 first-balance-creation race is fixed via INSERT .. ON CONFLICT DO
    NOTHING + SELECT .. FOR UPDATE.
  * Idempotency is modelled as an explicit PostingCommand (command_ref +
    payload_hash) so one business operation can post many ledger rows and be
    safely replayed without double-posting.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, event, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from factoryflow.domain.errors import (
    ConflictError,
    IdempotencyConflict,
    InsufficientStock,
    PostingConflict,
    UomMismatch,
    ValidationError,
)
from factoryflow.domain.masterdata import QUALITY_STATUSES, Lot, Owner, Serial
from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    PostingCommand,
    Product,
    StockBalance,
    StockLedger,
)

_MAX_SCALE = 4  # Numeric(20, 4)


@dataclass(slots=True)
class PostingLine:
    location_id: int
    product_id: int
    qty_change: Decimal
    uom: str
    movement_type: str
    actor: str = "system"
    batch: str | None = None
    task_ref: str | None = None
    note: str | None = None
    at: datetime | None = None
    # --- P0004.1 (D0007): identity dimensions ----------------------------
    #: Existing identity id; when omitted it is resolved from the dimensions.
    identity_id: int | None = None
    owner_id: int | None = None
    quality_status: str | None = None
    hu_id: int | None = None
    serial_no: str | None = None
    received_at: datetime | None = None


@dataclass(slots=True)
class PostingResult:
    command_id: int
    ledger_rows: list[StockLedger]
    replayed: bool

    @property
    def identity_ids(self) -> list[int]:
        return [row.identity_id for row in self.ledger_rows if row.identity_id]


def compute_payload_hash(lines: list[PostingLine]) -> str:
    """Canonical hash of a posting's request content (order-independent)."""
    return _payload_hash(lines, legacy=False)


def _payload_hash(lines: list[PostingLine], *, legacy: bool) -> str:
    # None must be normalised before sorting: comparing None with str raises,
    # and the hash must stay stable for "no batch" lines.
    canonical = sorted(
        json.dumps(
            [
                line.location_id,
                line.product_id,
                "" if line.batch is None else line.batch,
                str(line.qty_change),
                line.uom,
                line.movement_type,
                -1 if line.identity_id is None else line.identity_id,
            ] + ([] if legacy else [
                line.owner_id, line.hu_id, line.serial_no,
                line.quality_status if line.identity_id is not None else line.quality_status or "AVAILABLE",
            ])
        )
        for line in lines
    )
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def _validate_quantity(qty: Decimal) -> None:
    value = Decimal(str(qty))
    if not value.is_finite() or value == 0:
        raise ValueError(f"invalid quantity {qty!r}")
    if value.as_tuple().exponent < -_MAX_SCALE:
        raise ValueError(f"quantity {qty} exceeds supported scale {_MAX_SCALE}")


def _prepare_lines(
    session: Session, lines: list[PostingLine], conserving: bool
) -> list[PostingLine]:
    """Validate UOM/quantity/batch and order lines deterministically for locking."""
    if not lines:
        raise ValueError("no posting lines")

    total = Decimal(0)
    prepared: list[PostingLine] = []
    for line in lines:
        _validate_quantity(line.qty_change)
        if line.batch is not None and len(line.batch) > 64:
            raise ValueError("batch exceeds 64 characters")

        product = session.get(Product, line.product_id)
        if product is None:
            raise ValueError(f"unknown product {line.product_id}")
        if line.uom != product.uom:
            raise UomMismatch(line.product_id, product.uom, line.uom)

        total += line.qty_change
        prepared.append(line)

    if conserving and total != 0:
        raise ValueError(f"conserving posting must net to zero, got {total}")

    # Resolve the identity for each line (D0007) so that locking can be ordered
    # by the real balance key and writes are keyed by (location, identity).
    net = Counter()
    for line in prepared:
        if line.identity_id is None:
            identity = resolve_identity(
                session,
                product_id=line.product_id,
                owner_id=line.owner_id,
                uom=line.uom,
                lot_code=line.batch,
                serial_no=line.serial_no,
                quality_status="AVAILABLE" if line.quality_status is None else line.quality_status,
                hu_id=line.hu_id,
            )
            line.identity_id = identity.id
        else:
            identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None or (identity.product_id, identity.uom) != (line.product_id, line.uom):
            raise ValidationError("请核对库存身份、物料和单位。")
        lot = session.get(Lot, identity.lot_id) if identity.lot_id is not None else None
        serial = session.get(Serial, identity.serial_id) if identity.serial_id is not None else None
        if ((lot and lot.product_id != line.product_id) or (serial and serial.product_id != line.product_id)
                or (line.owner_id is not None and line.owner_id != identity.owner_id)
                or (line.hu_id is not None and line.hu_id != identity.hu_id)
                or (line.quality_status is not None and line.quality_status != identity.quality_status)
                or (line.batch and (not lot or line.batch != lot.code))
                or (line.serial_no and (not serial or line.serial_no != serial.serial_no))):
            raise ValidationError("货主、容器、质量、批次或序列与库存身份不符。")
        line.owner_id, line.hu_id = identity.owner_id, identity.hu_id
        line.batch = lot.code if lot else None
        if conserving:
            net[(identity.owner_id, identity.product_id, identity.uom,
                 identity.lot_id, identity.serial_id)] += line.qty_change
    if any(net.values()):
        raise ValidationError("移转前后的货主、物料、单位、批次和序列必须分别守恒。")

    # Deterministic lock order to avoid deadlocks between opposing moves.
    return sorted(
        prepared, key=lambda ln: (ln.location_id, ln.identity_id or 0, ln.batch or "")
    )


def resolve_identity(
    session: Session,
    *,
    product_id: int,
    owner_id: int | None,
    uom: str,
    lot_code: str | None,
    serial_no: str | None,
    quality_status: str,
    hu_id: int | None,
) -> InventoryIdentity:
    """Resolve (or create) the immutable 7-attribute identity (D0007).

    Resolution order: owner falls back to the product's owner, then DEFAULT.
    Lot/serial codes are resolved to their master rows, creating them when the
    code is not yet known (mirrors Q7: "a receipt that names a batch creates the
    row if it is missing").
    """
    if quality_status not in QUALITY_STATUSES:
        raise ValueError(f"unknown quality_status {quality_status!r}")

    if owner_id is None:
        product = session.get(Product, product_id)
        owner_id = (product.owner_id if product and product.owner_id else None)
    if owner_id is None:
        default_owner = session.execute(
            select(Owner).where(Owner.code == "DEFAULT")
        ).scalar_one_or_none()
        if default_owner is None:
            default_owner = Owner(code="DEFAULT", name="Default owner")
            session.add(default_owner)
            session.flush()
        owner_id = default_owner.id

    # Lot / Serial masters are created on demand. Both use ON CONFLICT DO
    # NOTHING + re-select so two concurrent receipts of the same new code do
    # not race on the unique constraint (same discipline as RB-001).
    lot_id: int | None = None
    if lot_code:
        session.execute(
            pg_insert(Lot)
            .values(product_id=product_id, code=lot_code)
            .on_conflict_do_nothing(index_elements=["product_id", "code"])
        )
        lot_id = session.execute(
            select(Lot.id).where(Lot.product_id == product_id, Lot.code == lot_code)
        ).scalar_one()

    serial_id: int | None = None
    if serial_no:
        session.execute(
            pg_insert(Serial)
            .values(product_id=product_id, serial_no=serial_no)
            .on_conflict_do_nothing(index_elements=["product_id", "serial_no"])
        )
        serial_id = session.execute(
            select(Serial.id).where(
                Serial.product_id == product_id, Serial.serial_no == serial_no
            )
        ).scalar_one()

    key_filter = (
        InventoryIdentity.owner_id == owner_id,
        InventoryIdentity.product_id == product_id,
        InventoryIdentity.uom == uom,
        InventoryIdentity.lot_id.is_not_distinct_from(lot_id),
        InventoryIdentity.serial_id.is_not_distinct_from(serial_id),
        InventoryIdentity.quality_status == quality_status,
        InventoryIdentity.hu_id.is_not_distinct_from(hu_id),
    )
    existing = session.execute(
        select(InventoryIdentity).where(*key_filter)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    # Concurrent first-creation of the same identity: the INSERT is idempotent
    # and the winner is re-read afterwards.
    session.execute(
        pg_insert(InventoryIdentity)
        .values(
            owner_id=owner_id,
            product_id=product_id,
            uom=uom,
            lot_id=lot_id,
            serial_id=serial_id,
            quality_status=quality_status,
            hu_id=hu_id,
        )
        .on_conflict_do_nothing(
            index_elements=[
                "owner_id",
                "product_id",
                "uom",
                "lot_id",
                "serial_id",
                "quality_status",
                "hu_id",
            ],
            index_where=None,
        )
    )
    return session.execute(
        select(InventoryIdentity).where(*key_filter).with_for_update()
    ).scalar_one()


def _get_or_create_balance(
    session: Session,
    *,
    warehouse_id: int,
    location_id: int,
    identity: InventoryIdentity,
    batch: str | None,
) -> StockBalance:
    """Ensure the (location, identity) balance row exists, then lock it.

    The INSERT is idempotent via ON CONFLICT DO NOTHING; the following
    SELECT .. FOR UPDATE serialises the quantity application (RB-001 fix).
    """
    session.execute(
        pg_insert(StockBalance)
        .values(
            warehouse_id=warehouse_id,
            location_id=location_id,
            product_id=identity.product_id,
            batch=batch,
            on_hand=Decimal(0),
            reserved=Decimal(0),
            held=Decimal(0),
            uom=identity.uom,
            identity_id=identity.id,
        )
        .on_conflict_do_nothing(index_elements=["location_id", "identity_id"])
    )
    return session.execute(
        select(StockBalance)
        .where(
            StockBalance.location_id == location_id,
            StockBalance.identity_id == identity.id,
        )
        .with_for_update()
    ).scalar_one()


def _apply_lines(
    session: Session, command: PostingCommand, lines: list[PostingLine]
) -> list[StockLedger]:
    rows: list[StockLedger] = []
    for line in lines:
        location = session.get(Location, line.location_id)
        if location is None:
            raise ValueError(f"unknown location {line.location_id}")

        identity = session.get(InventoryIdentity, line.identity_id)
        if identity is None:
            raise ValueError(f"unknown identity {line.identity_id}")

        balance = _get_or_create_balance(
            session,
            warehouse_id=location.warehouse_id,
            location_id=line.location_id,
            identity=identity,
            batch=line.batch,
        )

        on_hand = balance.on_hand
        new_on_hand = on_hand + line.qty_change
        if new_on_hand < 0:
            raise InsufficientStock(
                line.location_id,
                line.product_id,
                line.batch,
                on_hand,
                -line.qty_change,
            )

        validate_stock_quantity(session.get(Product, line.product_id), line.qty_change, line.uom)
        row = StockLedger(
            command_id=command.id,
            warehouse_id=location.warehouse_id,
            location_id=line.location_id,
            product_id=line.product_id,
            batch=line.batch,
            qty_change=line.qty_change,
            uom=line.uom,
            movement_type=line.movement_type,
            task_ref=line.task_ref,
            actor=line.actor,
            note=line.note,
            identity_id=identity.id,
            hu_id=identity.hu_id,
            owner_id=identity.owner_id,
        )
        if line.at is not None:
            row.at = line.at
        if line.received_at is not None:
            row.received_at = line.received_at
        session.add(row)
        rows.append(row)
        balance.on_hand = new_on_hand
    return rows


def _is_retryable(exc: OperationalError) -> bool:
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    return sqlstate in ("40001", "40P01")  # serialization_failure, deadlock_detected


def _assert_serial_rules(session, lines) -> None:
    """Serialised stock: one live piece per serial, decided by the posting transaction.

    The rules sit here - not in one receiving handler - because *every* stock change goes
    through this function. A serial is either a whole piece or it is nothing:

    * a serialised product may only be added as one piece carrying its serial name;
    * a serial may be live at most once per owner and product (a drained, shipped row is
      history, not a duplicate, so a legitimate return can reuse the serial);
    * the serial row is locked before the check, so two concurrent receipts of the same
      serial cannot both succeed - the second one sees the first one's committed stock.

    The check runs only when the command is new: a replay of the same `command_ref` returns
    the original result instead of re-validating facts its own first execution created.
    """
    from factoryflow.domain.masterdata import Serial
    from factoryflow.services import serial_service

    if not lines:
        return

    # Net change per identity inside *this* command: moving one piece from A to B leaves
    # its own identity's live quantity unchanged, so that is not a duplicate.
    net: dict[int, Decimal] = {}
    for line in lines:
        if getattr(line, "identity_id", None) is not None:
            net[line.identity_id] = net.get(line.identity_id, Decimal(0)) + line.qty_change

    # Identities this command empties are not duplicates of the piece being booked: a
    # quality conversion moves one piece from QUARANTINE to AVAILABLE.
    draining = {identity_id for identity_id, delta in net.items() if delta < 0}

    work: list[tuple[int, Any, Any]] = []   # (serial_id, product, line)
    seen: dict[tuple[int, int, int], int] = {}
    for line in lines:
        product = session.get(Product, line.product_id)
        if product is None or not product.serial_controlled:
            continue
        policy = product.serial_policy or "single_piece"
        serial_id = None
        if not line.serial_no and getattr(line, "identity_id", None):
            # A conserving move of one piece names its identity, not its serial: the
            # identity already carries the serial, so requiring the caller to repeat it
            # would only push the same lookup into every business path.
            from factoryflow.domain.masterdata import Serial as _Serial

            found = session.execute(
                select(_Serial.serial_no)
                .join(InventoryIdentity, InventoryIdentity.serial_id == _Serial.id)
                .where(InventoryIdentity.id == line.identity_id)).scalar()
            if found:
                line.serial_no = found
        if line.serial_no:
            session.execute(
                pg_insert(Serial)
                .values(product_id=line.product_id, serial_no=line.serial_no)
                .on_conflict_do_nothing(index_elements=["product_id", "serial_no"])
            )
            serial_id = session.execute(
                select(Serial.id).where(
                    Serial.product_id == line.product_id,
                    Serial.serial_no == line.serial_no)
            ).scalar_one()
        if line.qty_change > 0:
            serial_service.assert_serial_quantity(
                session, product=product, serial_no=line.serial_no,
                qty=line.qty_change, policy=policy)
            key = (line.owner_id or 0, line.product_id, serial_id or 0)
            if key in seen:
                raise ConflictError(
                    f"serial {line.serial_no!r} appears twice in one command; "
                    "one piece cannot be added twice"
                )
            seen[key] = id(line)
        if serial_id is not None:
            work.append((serial_id, product, line))

    # Deterministic lock order over the serial rows named by this command.
    locked: set[int] = set()
    for serial_id, product, line in sorted(work, key=lambda item: item[0]):
        if serial_id not in locked:
            session.execute(
                select(Serial).where(Serial.id == serial_id).with_for_update())
            locked.add(serial_id)
        if line.qty_change <= 0:
            continue
        if net.get(line.identity_id or 0, line.qty_change) > 0:
            serial_service.assert_serial_not_already_live(
                session, identity_id=line.identity_id, serial_no=line.serial_no)
        serial_service.assert_serial_unique(
            session, owner_id=line.owner_id, product_id=line.product_id,
            serial_id=serial_id, exclude_identity_id=line.identity_id,
            also_exclude=draining)


def _check_hu_locations(session):
    """A multi-line pallet transfer may post each identity separately."""
    if session.in_nested_transaction():
        return
    ids = session.info.get("posting_hus")
    if not ids:
        return
    session.flush()
    split = session.scalar(
        select(InventoryIdentity.hu_id)
        .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
        .where(InventoryIdentity.hu_id.in_(ids), StockBalance.on_hand > 0)
        .group_by(InventoryIdentity.hu_id)
        .having(func.count(StockBalance.location_id.distinct()) > 1)
        .limit(1))
    if split is not None:
        raise ConflictError("同一容器不能同时在多个库位，请整托移动或先拆分实物。")

    # A transaction may move a whole subtree in several postings. Inspect the
    # final edges only, including empty parents and siblings of changed units.
    from factoryflow.domain.hu import HandlingUnit as HU
    from sqlalchemy.orm import aliased

    parent = aliased(HU)
    conflict = session.scalar(
        select(HU.id).join(parent, parent.id == HU.parent_hu_id)
        .where(HU.id.in_(ids) | parent.id.in_(ids),
               HU.location_id.is_distinct_from(parent.location_id))
        .limit(1))
    if conflict is not None:
        raise ConflictError("嵌套容器位置不一致，请先拆出或整托搬运。")


def _clear_hu_checks(session, transaction):
    if transaction.parent is None:
        session.info.pop("posting_hus", None)


def _lock_posting_hus(session, lines):
    from factoryflow.domain.hu import HandlingUnit

    ids = {line.hu_id for line in lines if line.hu_id is not None}
    if not ids:
        return []
    units = session.scalars(select(HandlingUnit).where(HandlingUnit.id.in_(ids))
                            .order_by(HandlingUnit.id).with_for_update()
                            .execution_options(populate_existing=True)).all()
    if len(units) != len(ids):
        raise ValidationError("请核对库存容器。")
    if not event.contains(session, "before_commit", _check_hu_locations):
        event.listen(session, "before_commit", _check_hu_locations)
        event.listen(session, "after_transaction_end", _clear_hu_checks)
    session.info.setdefault("posting_hus", set()).update(ids)
    return units


def _assert_hus_changeable(session, lines) -> None:
    """Sealed packing units accept no content change except the shipment itself."""
    from factoryflow.services import packing_unit_service

    for line in lines:
        hu_id = line.hu_id
        if hu_id is None and getattr(line, "identity_id", None) is not None:
            # The load may be named only by identity; the guard must still see the HU the
            # stock actually sits in, otherwise sealing would be bypassable.
            identity = session.get(InventoryIdentity, line.identity_id)
            hu_id = identity.hu_id if identity is not None else None
        if hu_id is None:
            continue
        state = packing_unit_service.live_unit_state(session, hu_id)
        if state != "sealed":
            continue
        if line.qty_change > 0:
            raise ConflictError(
                f"HU {hu_id} is sealed in a packing unit; stock cannot be added to it"
            )
        if getattr(line, "movement_type", None) != "shipment":
            raise ConflictError(
                f"HU {hu_id} is sealed in a packing unit; only a shipment may empty it"
            )


def post(
    session: Session,
    *,
    command_ref: str,
    payload_hash: str,
    lines: list[PostingLine],
    conserving: bool = False,
    compensates_ref: str | None = None,
    approval_ref: str | None = None,
) -> PostingResult:
    """Apply a business posting idempotently.

    - Same (command_ref, payload_hash) replays without re-posting.
    - Same command_ref with different payload_hash raises IdempotencyConflict.
    - Command record, ledger rows and balance updates share one transaction.
    """
    if not command_ref or not payload_hash:
        raise ValueError("command_ref and payload_hash are required")

    # Resolution fills in dimensions. Capture the incoming request first.
    legacy = _payload_hash(lines, legacy=True) if payload_hash == compute_payload_hash(lines) else None
    ordered = _prepare_lines(session, lines, conserving)

    compensates_id = None
    if compensates_ref is not None:
        compensates_id = session.scalar(select(PostingCommand.id).where(
            PostingCommand.command_ref == compensates_ref))
        if compensates_id is None:
            raise ValueError(f"compensated command {compensates_ref!r} does not exist")
    insert_result = session.execute(
        pg_insert(PostingCommand)
        .values(command_ref=command_ref, payload_hash=payload_hash,
                compensates_command_id=compensates_id, approval_ref=approval_ref)
        .on_conflict_do_nothing(index_elements=["command_ref"])
        .returning(PostingCommand.id)
    )
    command_id = insert_result.scalar()

    if command_id is None:
        # A concurrent or prior command owns this reference.
        command = session.execute(
            select(PostingCommand)
            .where(PostingCommand.command_ref == command_ref)
            .with_for_update()
        ).scalar_one()
        if (command.payload_hash not in (payload_hash, legacy)
                or command.compensates_command_id != compensates_id or command.approval_ref != approval_ref):
            session.rollback()
            raise IdempotencyConflict(command_ref)
        rows = session.execute(
            select(StockLedger)
            .where(StockLedger.command_id == command.id)
            .order_by(StockLedger.id)
        ).scalars().all()
        # An old digest alone cannot establish owner, HU, serial or quality.
        def effects(entries):
            return Counter((r.location_id, r.identity_id, r.product_id, r.uom, r.qty_change,
                            r.movement_type) for r in entries)

        if effects(rows) != effects(ordered):
            session.rollback()
            raise IdempotencyConflict(command_ref)
        return PostingResult(command_id=command.id, ledger_rows=rows, replayed=True)

    command = session.get(PostingCommand, command_id)
    try:
        # Only a *new* command validates serial facts: a replay must return the original
        # result, not re-judge the stock its own first execution created.
        units = _lock_posting_hus(session, ordered)
        _assert_hus_changeable(session, ordered)
        _assert_serial_rules(session, ordered)
        rows = _apply_lines(session, command, ordered)
        session.flush()
        if units:
            from factoryflow.services import hu_service
            for unit in units:
                hu_service.sync_position(session, unit)
    except OperationalError as exc:
        session.rollback()
        if _is_retryable(exc):
            raise PostingConflict(
                "deadlock or serialization failure; retry with the same command_ref"
            ) from exc
        raise
    except Exception:
        session.rollback()
        raise

    return PostingResult(command_id=command.id, ledger_rows=rows, replayed=False)


def move(
    session: Session,
    *,
    command_ref: str,
    from_location_id: int,
    to_location_id: int,
    product_id: int,
    qty: Decimal | str,
    uom: str,
    batch: str | None = None,
    actor: str = "system",
    note: str | None = None,
    payload_hash: str | None = None,
    identity_id: int | None = None,
    owner_id: int | None = None,
    quality_status: str | None = None,
    hu_id: int | None = None,
    serial_no: str | None = None,
) -> PostingResult:
    """Quantity-conserving move from one location to another.

    Two ledger rows (negative at source, positive at destination) are applied
    atomically with a deterministic lock order.
    """
    quantity = Decimal(str(qty))
    common = dict(
        product_id=product_id,
        uom=uom,
        movement_type="move",
        batch=batch,
        actor=actor,
        note=note,
        identity_id=identity_id,
        owner_id=owner_id,
        quality_status=quality_status,
        hu_id=hu_id,
        serial_no=serial_no,
    )
    lines = [
        PostingLine(location_id=from_location_id, qty_change=-quantity, **common),
        PostingLine(location_id=to_location_id, qty_change=quantity, **common),
    ]
    return post(
        session,
        command_ref=command_ref,
        payload_hash=payload_hash or compute_payload_hash(lines),
        lines=lines,
        conserving=True,
    )


def rebuild_balances(session: Session) -> int:
    """Rebuild on_hand per balance key from the ledger alone.

    The balance key is ``(location_id, identity_id)`` (D0007). ``batch`` and
    ``uom`` are denormalised mirrors derived from the identity, so they must NOT
    participate in the grouping — doing so would split one identity into several
    balance rows and violate ``uq_stock_balance_identity``.

    Rows written before the identity backfill (``identity_id IS NULL``) are
    grouped by the legacy key so a partially migrated database still rebuilds.

    ``reserved`` and ``held`` are preserved: they come from reservation/hold
    records, never from the ledger.
    """
    from factoryflow.domain.masterdata import Lot

    identity_sums = session.execute(
        select(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.identity_id,
            func.sum(StockLedger.qty_change).label("on_hand"),
        )
        .where(StockLedger.identity_id.is_not(None))
        .group_by(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.identity_id,
        )
    ).all()

    legacy_sums = session.execute(
        select(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.product_id,
            StockLedger.batch,
            func.max(StockLedger.uom).label("uom"),
            func.sum(StockLedger.qty_change).label("on_hand"),
        )
        .where(StockLedger.identity_id.is_(None))
        .group_by(
            StockLedger.warehouse_id,
            StockLedger.location_id,
            StockLedger.product_id,
            StockLedger.batch,
        )
    ).all()

    targets: dict[tuple[int, int | None], tuple[int, int, str, str | None, Decimal]] = {}
    for warehouse_id, location_id, identity_id, on_hand in identity_sums:
        identity = session.get(InventoryIdentity, identity_id)
        if identity is None:
            continue
        lot_code = None
        if identity.lot_id is not None:
            lot = session.get(Lot, identity.lot_id)
            lot_code = lot.code if lot else None
        targets[(location_id, identity_id)] = (
            warehouse_id,
            identity.product_id,
            identity.uom,
            lot_code,
            on_hand,
        )
    for warehouse_id, location_id, product_id, batch, uom, on_hand in legacy_sums:
        targets[(location_id, None)] = (warehouse_id, product_id, uom, batch, on_hand)

    existing = {
        (b.location_id, b.identity_id): b
        for b in session.execute(select(StockBalance)).scalars().all()
    }

    count = 0
    for key, balance in existing.items():
        if key in targets:
            warehouse_id, product_id, uom, batch, on_hand = targets.pop(key)
            balance.warehouse_id = warehouse_id
            balance.product_id = product_id
            balance.uom = uom
            balance.batch = batch
            balance.on_hand = on_hand
        else:
            # The key no longer exists in the ledger; zero it but keep the row
            # so reservation/hold references stay resolvable.
            balance.on_hand = Decimal(0)
        count += 1

    for (location_id, identity_id), (warehouse_id, product_id, uom, batch, on_hand) in targets.items():
        if on_hand == 0:
            continue
        session.add(
            StockBalance(
                warehouse_id=warehouse_id,
                location_id=location_id,
                product_id=product_id,
                batch=batch,
                on_hand=on_hand,
                reserved=Decimal(0),
                held=Decimal(0),
                uom=uom,
                identity_id=identity_id,
            )
        )
        count += 1

    session.flush()
    return count


def rebuild_reserved(session: Session) -> int:
    """Rebuild reserved from open work. Not implemented until the reservation
    source exists — must not silently zero reserved."""
    raise NotImplementedError(
        "reserved is derived from open work, which is not yet implemented"
    )
