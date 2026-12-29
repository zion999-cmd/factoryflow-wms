"""Inbound service: demand → arrival → acceptance → variance adjudication.

Business truths this file is written against (P0004.2-A §4, S-02, S-01, S-03):

  * A receipt records **three different facts**: what was expected, what
    physically arrived, and what was accepted into stock. They are never merged
    (Q7 merges arrived+accepted into `actual_qty`; we deliberately do not).
  * An over-delivery is posted **only up to the demand remainder**; the excess
    becomes a `ReceiptVariance(over_receipt)` and waits for adjudication.
    Nothing is posted twice, nothing is silently clamped.
  * Accepting an over-receipt requires a **verified `ApprovalGrant`** — a caller
    cannot assert its own authority (P0004.1.1 §四 rule, reused verbatim).
  * A short-receipt variance is registered when the receipt is closed, and the
    missing quantity is never invented into stock.
  * Receiving produces stock at the receiving location plus a persisted
    `PutawayDemand`. It does **not** mean the goods are stored, and it does not
    create a warehouse task (that engine belongs to package B).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.domain.quantity import validate_stock_quantity
from factoryflow.audit.service import record_audit
from factoryflow.capabilities.approval import ApprovalGrant
from factoryflow.domain.errors import (
    ConflictError,
    DomainError,
    IdempotencyConflict,
    UomMismatch,
    ValidationError,
)
from factoryflow.domain.hu import HandlingUnit
from factoryflow.domain.inbound import (
    RECEIPT_RECEIVABLE,
    InboundLine,
    InboundOrder,
    PutawayDemand,
    Receipt,
    ReceiptConfirmation,
    ReceiptHuAllocation,
    ReceiptLine,
    ReceiptVariance,
)
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Location, Product, StockBalance, StockLedger, Warehouse
from factoryflow.domain.posting import PostingLine, compute_payload_hash, post
from factoryflow.services import receipt_settlement as settlement, shelf_life
from factoryflow.services.locks import acquire_command_lock, acquire_write_lock

#: Capability that authorises accepting an over-receipt (high risk).
OVER_RECEIPT_CAPABILITY = "CAP-IN-011"
#: 仅保留领域调用的历史短收许可。可信入口只接受独立的 CAP-IN-012。
SHORT_RECEIPT_CAPABILITY = "CAP-IN-010"

#: Allowed location kinds for receiving.
#:
#: Deliberately excludes storage kinds (``bulk``/``shelf``/``pickface``): stock
#: received in package A lands in a *receiving* location and a
#: ``PutawayDemand`` is raised. Receiving straight onto a storage location would
#: silently claim the putaway step, which belongs to package B.
DOCK_KINDS = ("dock", "staging")


class InboundStateError(ConflictError):
    """An illegal lifecycle transition was requested."""

    code = "INBOUND_STATE_INVALID"


class ReceiptRuleError(DomainError):
    """A warehousing rule rejected the confirmation."""

    code = "RECEIPT_RULE_VIOLATION"


# ---------------------------------------------------------------------------
# state machine
# ---------------------------------------------------------------------------

_ORDER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("partially_received", "received", "closed", "cancelled"),
    "partially_received": ("partially_received", "received", "cancelled"),
    "received": ("closed",),
    "closed": (),
    "cancelled": (),
}

_RECEIPT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "expected": ("arrived", "cancelled"),
    "arrived": ("receiving", "received", "variance_pending", "cancelled"),
    "receiving": ("receiving", "received", "variance_pending", "cancelled"),
    "variance_pending": ("receiving", "received", "variance_pending", "cancelled"),
    "received": ("closed",),
    "closed": (),
    "cancelled": (),
}


def _transition(obj, target: str, table: dict[str, tuple[str, ...]], entity: str) -> None:
    """Move through the declared lifecycle, or refuse (never skip a state)."""
    current = obj.state
    if target == current:
        return
    if target not in table.get(current, ()):
        raise InboundStateError(
            f"{entity} {getattr(obj, 'id', '?')} cannot move {current!r} → {target!r}"
        )
    obj.state = target


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dec(value) -> Decimal:
    if isinstance(value, Decimal):
        d = value
    else:
        try:
            d = Decimal(str(value))
        except Exception as exc:  # noqa: BLE001
            raise ValidationError(f"invalid quantity {value!r}") from exc
    if not d.is_finite():
        raise ValidationError(f"quantity {d} is not finite")
    return d


def _effective_quality(session: Session, *, receipt_id: int, line_no: int,
                       requested: str | None) -> str:
    """What quality state this arrival really lands in.

    A product that requires inspection cannot be received as AVAILABLE by omission: the
    master-data policy wins over a missing argument, and an explicit *stricter* value is
    honoured. An explicit AVAILABLE for such a product is refused rather than silently
    downgraded - the caller must not be able to bypass the policy.
    """
    from factoryflow.domain.inbound import ReceiptLine
    from factoryflow.domain.models import Product

    line = session.scalar(select(ReceiptLine).where(
        ReceiptLine.receipt_id == receipt_id, ReceiptLine.line_no == line_no))
    product = session.get(Product, line.product_id) if line is not None else None
    wanted = (requested or "").upper() or None
    if wanted and wanted not in ("AVAILABLE", "QUARANTINE", "BLOCKED"):
        raise ReceiptRuleError("请使用允许的收货质量状态。")
    if product is not None and product.inspection_required:
        if wanted is None:
            # Omission follows the master-data policy: the arrival is not sellable yet.
            return "QUARANTINE"
        if wanted == "AVAILABLE":
            # An explicit sellable state would bypass the inspection policy: refuse it
            # rather than silently "fixing" the caller's intent.
            raise ValidationError(
                "this product requires inspection: a receipt lands in QUARANTINE "
                "and cannot be posted as AVAILABLE"
            )
        return wanted
    return wanted or "AVAILABLE"


def _positive(value, field_name: str) -> Decimal:
    d = _dec(value)
    if d <= 0:
        raise ValidationError(f"{field_name} must be greater than zero, got {d}")
    return d


# ---------------------------------------------------------------------------
# result objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConfirmationResult:
    receipt_id: int
    receipt_line_id: int
    command_ref: str
    arrived_qty: Decimal
    accepted_qty: Decimal
    accepted_now: Decimal
    over_qty: Decimal
    variance_id: int | None
    variance_ids: tuple[int, ...]
    replayed: bool
    ledger_rows: int
    line_state: str
    receipt_state: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "receipt_line_id": self.receipt_line_id,
            "command_ref": self.command_ref,
            "arrived_qty": str(self.arrived_qty),
            "accepted_qty": str(self.accepted_qty),
            "accepted_now": str(self.accepted_now),
            "over_qty": str(self.over_qty),
            "variance_id": self.variance_id,
            "variance_ids": list(self.variance_ids),
            "replayed": self.replayed,
            "ledger_rows": self.ledger_rows,
            "line_state": self.line_state,
            "receipt_state": self.receipt_state,
        }


@dataclass(frozen=True, slots=True)
class HuAllocationInput:
    """How much of one confirmation goes onto which HU (None ⇒ loose stock)."""

    hu_id: int | None
    qty: Decimal
    lot_code: str | None = None
    #: None means "inherit the confirmation's quality status"; a HU-level value
    #: overrides it (e.g. one pallet arrived damaged while the rest is fine).
    quality_status: str | None = None


@dataclass(frozen=True, slots=True)
class InboundLineInput:
    product_id: int
    expected_qty: Decimal
    uom: str | None = None
    lot_code: str | None = None
    line_no: int | None = None
    min_remaining_days: int = 0


# ---------------------------------------------------------------------------
# demand: inbound orders
# ---------------------------------------------------------------------------


def create_inbound_order(
    session: Session,
    *,
    order_no: str,
    owner_id: int,
    warehouse_id: int,
    lines: Iterable[InboundLineInput],
    kind: str = "supplier",
    partner_id: int | None = None,
    partner_snapshot: dict | None = None,
    supplier_ref: str | None = None,
    note: str | None = None,
    actor: str = "system",
    responsible: str | None = None,
) -> InboundOrder:
    if not order_no or len(order_no) > 64:
        raise ValidationError("order_no is required and must be ≤ 64 characters")
    if session.get(Warehouse, warehouse_id) is None:
        raise ValidationError(f"unknown warehouse {warehouse_id}")
    if session.get(Owner, owner_id) is None:
        raise ValidationError(f"unknown owner {owner_id}")
    existing = session.scalar(
        select(InboundOrder).where(InboundOrder.order_no == order_no)
    )
    if existing is not None:
        raise ConflictError(f"inbound order {order_no!r} already exists")

    order = InboundOrder(
        created_by=actor, responsible=responsible or actor,
        order_no=order_no,
        owner_id=owner_id,
        warehouse_id=warehouse_id,
        partner_id=partner_id, partner_snapshot=partner_snapshot,
        supplier_ref=supplier_ref,
        kind=kind,
        note=note,
        state="draft",
    )
    session.add(order)
    session.flush()

    seen: set[int] = set()
    seq = 0
    for item in lines:
        seq += 1
        line_no = item.line_no or seq
        if line_no in seen:
            raise ValidationError(f"duplicate line_no {line_no} on order {order_no}")
        seen.add(line_no)
        product = session.get(Product, item.product_id)
        if product is None:
            raise ValidationError(f"unknown product {item.product_id}")
        uom = item.uom or product.uom
        if uom != product.uom:
            raise UomMismatch(item.product_id, product.uom, uom)
        validate_stock_quantity(product, _positive(item.expected_qty, "expected_qty"), uom)
        session.add(
            InboundLine(
                order_id=order.id,
                line_no=line_no,
                product_id=item.product_id,
                lot_code=item.lot_code,
                min_remaining_days=shelf_life.minimum_for(product, item.min_remaining_days),
                expected_qty=_positive(item.expected_qty, "expected_qty"),
                received_qty=Decimal(0),
                uom=uom,
                state="open",
            )
        )
    session.flush()
    record_audit(
        session,
        action="inbound_order.created",
        entity_type="inbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order_no, "lines": seq, "warehouse_id": warehouse_id},
    )
    return order


def dispatch_inbound_order(session: Session, order_id: int, *, actor: str = "system", scope=None) -> InboundOrder:
    """draft → open: the demand is now something we expect to receive."""
    order = _order(session, order_id)
    from factoryflow.services.document_review_service import guard_release

    guard_release(session, "inbound", order, actor, scope)
    _transition(order, "open", _ORDER_TRANSITIONS, "inbound order")
    order.dispatched_at = _now()
    session.flush()
    record_audit(
        session,
        action="inbound_order.dispatched",
        entity_type="inbound_order",
        entity_id=order.id,
        actor_id=actor,
        metadata={"order_no": order.order_no},
    )
    return order


def _order(session: Session, order_id: int) -> InboundOrder:
    order = session.get(InboundOrder, order_id)
    if order is None:
        raise ValidationError(f"unknown inbound order {order_id}")
    return order


# ---------------------------------------------------------------------------
# arrival: receipts
# ---------------------------------------------------------------------------


def lock_receipt(session, receipt, scope=None):
    acquire_write_lock(session, receipt.warehouse_id)
    return settlement.lock_receipt_rows(session, receipt, scope)


def create_receipt(
    session: Session,
    *,
    receipt_no: str,
    inbound_order_id: int,
    dock_location_id: int | None = None,
    supplier_ref: str | None = None,
    note: str | None = None,
    actor: str = "system",
    line_numbers: Iterable[int] | None = None,
) -> Receipt:
    """Open a receipt against a demand order (state `expected`)."""
    if not receipt_no or len(receipt_no) > 64:
        raise ValidationError("receipt_no is required and must be ≤ 64 characters")
    order = _order(session, inbound_order_id)
    owner_id = order.owner_id
    acquire_write_lock(session, order.warehouse_id)
    order = settlement.lock_order_row(session, order.id, order.warehouse_id)
    if owner_id != order.owner_id:
        raise ConflictError("原单货主已变化，请重新登记。")
    if order.state == "draft":
        raise InboundStateError(
            f"inbound order {order.order_no} is still draft; dispatch it before receiving"
        )
    if order.state in ("closed", "cancelled"):
        raise InboundStateError(
            f"inbound order {order.order_no} is {order.state}; no new receipt allowed"
        )
    if session.scalar(select(Receipt).where(Receipt.receipt_no == receipt_no)) is not None:
        raise ConflictError(f"receipt {receipt_no!r} already exists")
    if dock_location_id is not None:
        _check_dock(session, dock_location_id, order.warehouse_id)

    receipt = Receipt(
        receipt_no=receipt_no,
        inbound_order_id=order.id,
        warehouse_id=order.warehouse_id,
        owner_id=order.owner_id,
        supplier_ref=supplier_ref or order.supplier_ref,
        kind=order.kind,
        state="expected",
        dock_location_id=dock_location_id,
        note=note,
    )
    session.add(receipt)
    session.flush()

    wanted = set(line_numbers) if line_numbers is not None else None
    for order_line in order.lines:
        if wanted is not None and order_line.line_no not in wanted:
            continue
        session.add(
            ReceiptLine(
                receipt_id=receipt.id,
                line_no=order_line.line_no,
                inbound_line_id=order_line.id,
                product_id=order_line.product_id,
                lot_code=order_line.lot_code,
                uom=order_line.uom,
                expected_qty=order_line.expected_qty,
                arrived_qty=Decimal(0),
                accepted_qty=Decimal(0),
                state="open",
            )
        )
    session.flush()
    record_audit(
        session,
        action="receipt.created",
        entity_type="receipt",
        entity_id=receipt.id,
        actor_id=actor,
        metadata={"receipt_no": receipt_no, "order_no": order.order_no},
    )
    return receipt


def register_arrival(
    session: Session, receipt_id: int, *, actor: str = "system", at: datetime | None = None
) -> Receipt:
    """expected → arrived: the truck is at the dock (a fact, not a stock movement)."""
    receipt = _receipt(session, receipt_id)
    lock_receipt(session, receipt)
    _transition(receipt, "arrived", _RECEIPT_TRANSITIONS, "receipt")
    receipt.arrived_at = at or _now()
    session.flush()
    record_audit(
        session,
        action="receipt.arrived",
        entity_type="receipt",
        entity_id=receipt.id,
        actor_id=actor,
        metadata={"receipt_no": receipt.receipt_no},
    )
    return receipt


def _receipt(session: Session, receipt_id: int) -> Receipt:
    receipt = session.get(Receipt, receipt_id)
    if receipt is None:
        raise ValidationError(f"unknown receipt {receipt_id}")
    return receipt


def _check_dock(session: Session, location_id: int, warehouse_id: int) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise ValidationError(f"unknown location {location_id}")
    if location.warehouse_id != warehouse_id:
        raise ReceiptRuleError(
            f"location {location.code} does not belong to warehouse {warehouse_id}"
        )
    kind = (location.kind or "").lower()
    if kind and kind not in DOCK_KINDS:
        raise ReceiptRuleError(
            f"location {location.code} is a {kind!r} location; receiving needs one of {DOCK_KINDS}"
        )
    return location


# ---------------------------------------------------------------------------
# confirmation
# ---------------------------------------------------------------------------


#: Field names that make two confirmations *different commands* (F03).
BUSINESS_FIELDS = ("receipt_id", "line_no", "qty", "lot_code", "quality_status", "allocations")


def _normalise_serials(serials: Iterable[str] | None, *, qty: Decimal) -> list[str]:
    """Scan list of one confirmation: one distinct serial per whole piece."""
    scanned = [str(serial).strip() for serial in (serials or ()) if str(serial).strip()]
    if not scanned:
        return []
    if qty != qty.to_integral_value():
        raise ReceiptRuleError(
            f"{len(scanned)} serials scanned for a fractional quantity {qty}")
    if Decimal(len(scanned)) != _dec(qty):
        raise ReceiptRuleError(
            f"{len(scanned)} serials scanned but {qty} arrived; "
            "one serial identifies one piece")
    if len(set(scanned)) != len(scanned):
        duplicates = sorted({s for s in scanned if scanned.count(s) > 1})
        raise ReceiptRuleError(f"serials scanned twice in one confirmation: {duplicates}")
    return scanned


def _request_digest(
    *,
    receipt_id: int,
    line_no: int,
    qty: Decimal,
    lot_code: str | None,
    quality_status: str,
    allocations: Iterable["HuAllocationInput"],
    serials: Iterable[str] = (),
) -> str:
    """Canonical digest of the business request behind one command_ref.

    Normalised so formatting differences (``55`` vs ``55.0000``, allocation
    order) do not create false conflicts, while any real change to quantity, HU
    split, lot or quality does.
    """
    import hashlib
    import json

    payload = {
        "receipt_id": receipt_id,
        "line_no": line_no,
        "qty": str(_dec(qty).normalize()),
        "lot_code": lot_code,
        "quality_status": (quality_status or "AVAILABLE").upper(),
        "serials": list(serials),
        "allocations": sorted(
            [
                {
                    "hu_id": a.hu_id,
                    "qty": str(_dec(a.qty).normalize()),
                    "lot_code": a.lot_code,
                    "quality_status": (a.quality_status or "AVAILABLE").upper(),
                }
                for a in allocations
            ],
            key=lambda item: (item["hu_id"] is None, item["hu_id"] or 0, item["qty"]),
        ),
    }
    if payload["serials"] and len(payload["allocations"]) > 1:
        # 序列按扫描顺序分入载具，交换两托不是同一个实物请求。
        payload["scan_hus"] = [a.hu_id for a in allocations]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _guard_landing(session, receipt, line, allocations):
    """同一到货位置与容器串行增载，检查整批身份和原有混放。"""
    from factoryflow.services import equipment_service, hu_service, resource_service, stack_service

    dock = session.scalar(select(Location).where(Location.id == receipt.dock_location_id)
                          .with_for_update().execution_options(populate_existing=True))
    if not dock or not dock.active or dock.warehouse_id != receipt.warehouse_id:
        raise ReceiptRuleError("收货库位不可用，请核实月台。")
    _check_dock(session, dock.id, receipt.warehouse_id)
    demand = _locked_demand_line(session, line)
    if line.inbound_line_id and (not demand or demand.order_id != receipt.inbound_order_id
                                  or demand.product_id != line.product_id):
        raise ConflictError("请核对原需求行与收货明细。")
    shelf_life.require_receipt(session, receipt.warehouse_id, line.product_id, allocations,
                               demand.min_remaining_days if demand else 0)
    loose = sum((a.qty for a in allocations if not a.hu_id), Decimal(0))
    if loose:
        resource_service.assert_location_accepts(session, location=dock, product_id=line.product_id,
                                                 uom=line.uom, qty=loose, owner_id=receipt.owner_id)
    containers = []
    for key in sorted({a.hu_id for a in allocations if a.hu_id is not None}):
        hu = session.scalar(select(HandlingUnit).where(HandlingUnit.id == key)
                            .with_for_update().execution_options(populate_existing=True))
        if (not hu or hu.owner_id != receipt.owner_id or hu.warehouse_id != receipt.warehouse_id
                or hu.location_id not in (None, dock.id) or hu.status in ("retired", "in_transit", "sealed")):
            raise ReceiptRuleError("请核实载具归属、当前位置及装载状态。")
        if hu.parent_hu_id:
            raise ReceiptRuleError("请先将待收货载具从上级载具取出。")
        hu_service.assert_content_changeable(session, hu)
        stack_service.assert_reachable(session, hu)
        equipment_service.assert_hu_type_active(session, hu)
        equipment_service.assert_mixing_allowed(session, hu=hu, identity_ids=[
            a.identity_id for a in allocations if a.hu_id == key])
        containers.append(hu)
    return containers


def _verify_load(session, containers):
    from factoryflow.services import equipment_service

    session.flush()
    for hu in containers:
        equipment_service.check_loaded_hu(session, hu)


def confirm_receipt_line(
    session: Session,
    *,
    receipt_id: int,
    line_no: int,
    qty,
    command_ref: str,
    hu_allocations: Iterable[HuAllocationInput] | None = None,
    lot_code: str | None = None,
    quality_status: str | None = None,
    serials: Iterable[str] | None = None,
    actor: str = "system",
    note: str | None = None,
    at: datetime | None = None,
    data_scope=None,
) -> ConfirmationResult:
    """Record a physical arrival and stock the acceptable part of it.

    Two rules drive this function:

    * **The demand remainder is the order line's, not this receipt's** (F01/F02).
      Two receipts against one demand line share one budget; it is read under a
      row lock so two terminals cannot each "see" a full remainder.
    * **A serialised product arrives piece by piece** (P0005.5 §3.6): the scan list is part
      of the command, one serial per piece, and each piece becomes its own identity.
    * **A replay must be the same command** (F03). ``command_ref`` is serialised
      and its payload digest compared; a different quantity/HU/lot/quality under
      the same ref is an `IdempotencyConflict`, never a silent replay.
    """
    if not command_ref or len(command_ref) > 64:
        raise ValidationError("command_ref is required and must be ≤ 64 characters")
    qty = _positive(qty, "qty")
    quality_status = _effective_quality(
        session, receipt_id=receipt_id, line_no=line_no, requested=quality_status
    )

    receipt = _receipt(session, receipt_id)
    if receipt.state not in RECEIPT_RECEIVABLE:
        raise InboundStateError(
            f"receipt {receipt.receipt_no} is {receipt.state}; "
            f"a confirmation needs one of {RECEIPT_RECEIVABLE}"
        )
    if receipt.dock_location_id is None:
        raise ReceiptRuleError(
            f"receipt {receipt.receipt_no} has no receiving location; say where the goods land"
        )
    line = _receipt_line(session, receipt.id, line_no)
    if line.state in ("closed", "cancelled"):
        raise InboundStateError(f"receipt line {line_no} is {line.state}")

    product = session.get(Product, line.product_id)
    if product is None:
        raise ValidationError(f"unknown product {line.product_id}")
    if line.uom != product.uom:
        raise UomMismatch(line.product_id, product.uom, line.uom)
    validate_stock_quantity(product, qty, line.uom)

    lot = lot_code or line.lot_code
    if getattr(product, "batch_tracked", False) and not lot:
        raise ReceiptRuleError(
            f"{product.sku} is batch tracked; scan the batch before confirming"
        )
    if line.lot_code and lot_code and lot_code != line.lot_code:
        raise ReceiptRuleError(
            f"line {line_no} expects batch {line.lot_code}, not {lot_code}"
        )

    raw_allocations = list(hu_allocations or [])
    scanned = _normalise_serials(serials, qty=qty)
    digest = _request_digest(
        receipt_id=receipt.id,
        line_no=line_no,
        qty=qty,
        lot_code=lot,
        quality_status=quality_status,
        allocations=raw_allocations,
        serials=scanned,
    )

    # F03: serialise this command_ref, so a concurrent retry cannot double-post
    # and a changed payload is detected rather than replayed.
    acquire_command_lock(session, command_ref)

    previous = session.scalar(
        select(ReceiptConfirmation).where(
            ReceiptConfirmation.command_ref == command_ref
        )
    )
    if previous is not None:
        if previous.receipt_line_id != line.id:
            raise ConflictError(
                f"command_ref {command_ref!r} was already used on another receipt line"
            )
        if previous.request_digest and previous.request_digest != digest:
            raise IdempotencyConflict(
                command_ref,
                "the same command_ref was already used with a different payload "
                "(quantity, HU split, lot or quality)",
            )
        return ConfirmationResult(
            receipt_id=receipt.id,
            receipt_line_id=line.id,
            command_ref=command_ref,
            arrived_qty=line.arrived_qty,
            accepted_qty=line.accepted_qty,
            accepted_now=Decimal(0),
            over_qty=Decimal(0),
            variance_id=None,
            variance_ids=(),
            replayed=True,
            ledger_rows=0,
            line_state=line.state,
            receipt_state=receipt.state,
        )

    # F01/F02: the budget belongs to the demand line and is read under its lock.
    before = (line.receipt_id, line.inbound_line_id, line.product_id, line.line_no, line.lot_code, line.uom)
    order = lock_receipt(session, receipt, data_scope)
    session.refresh(line, with_for_update=True)
    if before != (line.receipt_id, line.inbound_line_id, line.product_id, line.line_no, line.lot_code, line.uom):
        raise ConflictError("收货行已改变，请重新核实。")
    if receipt.state not in RECEIPT_RECEIVABLE or line.state in ("cancelled", "closed") or order.state in (
            "closed", "cancelled"):
        raise InboundStateError("本批次或原需求已结束，请刷新后核实。")
    session.refresh(product)
    # D0007 以实际收货货主形成身份，历史多货主物料的默认货主可以不同。
    # 有调用者时必须同时有权读取物料和操作原收货单。
    if data_scope is not None:
        data_scope.assert_owner(product.owner_id)
    if not product.active or product.uom != line.uom:
        raise ReceiptRuleError("物料已停用或单位已变化，请核实。")
    demand_line = _locked_demand_line(session, line)
    if demand_line and (demand_line.order_id != order.id or demand_line.product_id != line.product_id
                        or demand_line.uom != line.uom or demand_line.state in ("cancelled", "closed")):
        raise InboundStateError("原需求行已结束或与收货行不符。")
    remainder = _demand_remainder(line, demand_line)
    accepted_now = qty if qty <= remainder else remainder
    if accepted_now < 0:  # pragma: no cover - guarded by the clamp above
        accepted_now = Decimal(0)
    over_now = qty - accepted_now

    allocations, excess = _split_arrivals(
        session,
        receipt=receipt,
        line=line,
        arrived=qty,
        accepted_now=accepted_now,
        hu_allocations=raw_allocations,
        lot_code=lot,
        quality_status=quality_status,
        serials=scanned,
    )

    from factoryflow.services.production_notice import guard_receipt
    guard_receipt(session, order, line, allocations, excess)
    ledger_rows = 0
    replayed = False
    if allocations:
        containers = _guard_landing(session, receipt, line, allocations)
        posting_lines = [
            PostingLine(
                location_id=receipt.dock_location_id,
                product_id=line.product_id,
                qty_change=alloc.qty,
                uom=line.uom,
                movement_type="receipt",
                actor=actor,
                batch=alloc.lot_code,
                hu_id=alloc.hu_id,
                owner_id=receipt.owner_id,
                quality_status=alloc.quality_status,
                serial_no=alloc.serial_no,
                note=note,
                at=at,
                received_at=at,
            )
            for alloc in allocations
        ]
        result = post(
            session,
            command_ref=command_ref,
            payload_hash=compute_payload_hash(posting_lines),
            lines=posting_lines,
        )
        _verify_load(session, containers)
        ledger_rows = len(result.ledger_rows)
        replayed = result.replayed

    # Facts are recorded in the caller's transaction, after the posting.
    line.arrived_qty = line.arrived_qty + qty
    line.accepted_qty = line.accepted_qty + accepted_now
    line.state = _line_state(line)

    variances: list[ReceiptVariance] = []
    for piece in excess:
        variance = ReceiptVariance(
            receipt_id=receipt.id,
            receipt_line_id=line.id,
            kind="over_receipt",
            qty=piece.qty,
            uom=line.uom,
            state="open",
            reason_code="over_receipt",
            # F04: the excess keeps the identity it physically arrived with.
            hu_id=piece.hu_id,
            identity_id=piece.identity_id,
            lot_code=piece.lot_code,
            quality_status=piece.quality_status,
            note=f"arrival exceeded the demand remainder by {piece.qty}",
        )
        session.add(variance)
        variances.append(variance)
    if variances:
        session.flush()
        _transition(receipt, "variance_pending", _RECEIPT_TRANSITIONS, "receipt")
    elif receipt.state == "arrived":
        _transition(receipt, "receiving", _RECEIPT_TRANSITIONS, "receipt")

    # A HU that received stock is physically on the dock now: receiving is what
    # gives the load its position (putaway later moves it). Without this the HU
    # has content but no location, which putaway must refuse — and correctly
    # does, so the gap is closed at its source rather than worked around later.
    for alloc in allocations:
        if alloc.hu_id is None:
            continue
        hu = session.get(HandlingUnit, alloc.hu_id)
        if hu is None:  # pragma: no cover - validated in _split_arrivals
            continue
        if hu.location_id is None:
            hu.location_id = receipt.dock_location_id
        elif hu.location_id != receipt.dock_location_id:
            raise ReceiptRuleError(
                f"HU {hu.code} is recorded at location {hu.location_id}, but it is "
                f"being received at {receipt.dock_location_id}"
            )

    pieces = []
    for alloc in allocations:
        _record_allocation(session, line, alloc)
        pieces.append(
            PutawayDemand(
                receipt_id=receipt.id,
                receipt_line_id=line.id,
                warehouse_id=receipt.warehouse_id,
                location_id=receipt.dock_location_id,
                identity_id=alloc.identity_id,
                hu_id=alloc.hu_id,
                qty=alloc.qty,
                uom=line.uom,
                state="pending",
            )
        )

    session.add_all(pieces)
    session.add(
        ReceiptConfirmation(
            command_ref=command_ref,
            payload_hash=compute_payload_hash(
                [
                    PostingLine(
                        location_id=receipt.dock_location_id,
                        product_id=line.product_id,
                        qty_change=qty,
                        uom=line.uom,
                        movement_type="receipt",
                        batch=lot,
                    )
                ]
            ),
            request_digest=digest,
            receipt_line_id=line.id,
            qty=qty,
            accepted_qty=accepted_now,
            actor=actor,
        )
    )
    receipt.received_at = receipt.received_at or (at or _now())

    _apply_to_order(session, receipt, line, accepted_now, demand_line)

    session.flush()
    from factoryflow.services.flow_receipts import bind
    bind(session, receipt, pieces, actor)
    record_audit(
        session,
        action="receipt.confirmed",
        entity_type="receipt_line",
        entity_id=line.id,
        actor_id=actor,
        metadata={
            "receipt_no": receipt.receipt_no,
            "line_no": line_no,
            "qty": str(qty),
            "accepted": str(accepted_now),
            "over": str(over_now),
            "lot": lot,
            "allocations": len(allocations),
            "excess_pieces": len(excess),
            "command_ref": command_ref,
            "demand_line_id": line.inbound_line_id,
        },
    )
    for variance in variances:
        record_audit(
            session,
            action="receipt.variance_raised",
            entity_type="receipt_variance",
            entity_id=variance.id,
            actor_id=actor,
            reason_code="over_receipt",
            metadata={
                "qty": str(variance.qty),
                "receipt_no": receipt.receipt_no,
                "hu_id": variance.hu_id,
                "lot": variance.lot_code,
                "quality": variance.quality_status,
            },
        )

    return ConfirmationResult(
        receipt_id=receipt.id,
        receipt_line_id=line.id,
        command_ref=command_ref,
        arrived_qty=line.arrived_qty,
        accepted_qty=line.accepted_qty,
        accepted_now=accepted_now,
        over_qty=over_now,
        variance_id=variances[0].id if variances else None,
        variance_ids=tuple(v.id for v in variances),
        replayed=replayed,
        ledger_rows=ledger_rows,
        line_state=line.state,
        receipt_state=receipt.state,
    )


def _locked_demand_line(session: Session, line: ReceiptLine) -> InboundLine | None:
    """Lock the demand line so its remainder cannot be spent twice (F01/F02)."""
    if line.inbound_line_id is None:
        return None
    return session.scalar(
        select(InboundLine)
        .where(InboundLine.id == line.inbound_line_id)
        .with_for_update().execution_options(populate_existing=True)
    )


def _demand_remainder(line: ReceiptLine, demand_line: InboundLine | None) -> Decimal:
    """How much may still be stocked against this demand.

    The demand line is authoritative: every receipt opened against it shares one
    budget. Only a line with no demand reference (not produced by this service)
    falls back to its own copy, and that is reported as such in the audit trail.
    """
    if demand_line is None:
        remainder = line.expected_qty - line.accepted_qty
    else:
        remainder = demand_line.expected_qty - demand_line.received_qty
    return remainder if remainder > 0 else Decimal(0)


def _line_state(line: ReceiptLine) -> str:
    if line.arrived_qty >= line.expected_qty:
        return "received"
    if line.arrived_qty > 0:
        return "partial"
    return "open"


@dataclass(frozen=True, slots=True)
class _ResolvedAllocation:
    hu_id: int | None
    qty: Decimal
    identity_id: int
    lot_code: str | None = None
    quality_status: str = "AVAILABLE"
    serial_no: str | None = None


def _split_arrivals(
    session: Session,
    *,
    receipt: Receipt,
    line: ReceiptLine,
    arrived: Decimal,
    accepted_now: Decimal,
    hu_allocations: Iterable[HuAllocationInput] | None,
    lot_code: str | None,
    quality_status: str,
    serials: Iterable[str] | None = None,
) -> tuple[list[_ResolvedAllocation], list[_ResolvedAllocation]]:
    """Split an arrival into the stocked part and the excess, per HU and per piece (F04).

    The caller's HU split describes **what physically arrived** (`arrived`), not
    what will be stocked. The accepted budget is consumed in the caller's order;
    each allocation's remainder becomes an excess piece carrying that HU's
    identity, lot and quality, so adjudicating it later posts the real stock
    instead of a generic loose row.

    A serialised product is expanded to one piece per scanned serial: the serial is part of
    the identity, so two pieces sharing a serial would be an identity lie rather than a
    rounding detail.
    """
    raw = list(hu_allocations or [])
    if not raw:
        raw = [HuAllocationInput(hu_id=None, qty=arrived)]

    total = sum((_positive(a.qty, "allocation qty") for a in raw), Decimal(0))
    if total != arrived:
        raise ReceiptRuleError(
            f"HU allocations total {total} {line.uom} but {arrived} arrived"
        )

    product = session.get(Product, line.product_id)
    if product is None:
        raise ValidationError(f"unknown product {line.product_id}")
    serial_controlled = bool(getattr(product, "serial_controlled", False))
    scanned = list(serials or ())
    if serial_controlled and not scanned:
        raise ReceiptRuleError(
            f"{product.sku} is serial controlled; scan the serial of every piece")
    if not serial_controlled and scanned:
        raise ReceiptRuleError(f"{product.sku} is not serial controlled; it has no serials")

    seen: set[int | None] = set()
    pieces: list[tuple[HuAllocationInput, str | None]] = []
    cursor = 0
    for item in raw:
        if item.hu_id in seen:
            raise ReceiptRuleError(f"HU {item.hu_id} appears twice in one confirmation")
        seen.add(item.hu_id)
        if item.hu_id is not None:
            hu = session.get(HandlingUnit, item.hu_id)
            if hu is None:
                raise ValidationError(f"unknown handling unit {item.hu_id}")
            # D-2: a HU must be compatible with this receipt, or we refuse it.
            if hu.warehouse_id != receipt.warehouse_id:
                raise ReceiptRuleError(
                    f"HU {hu.code} belongs to warehouse {hu.warehouse_id}; "
                    f"receipt is in {receipt.warehouse_id}"
                )
            if hu.owner_id != receipt.owner_id:
                raise ReceiptRuleError(
                    f"HU {hu.code} belongs to another owner than the receipt"
                )
            if hu.status == "retired":
                raise ReceiptRuleError(f"HU {hu.code} is retired")
        item_qty = _dec(item.qty)
        if serial_controlled:
            if item_qty != item_qty.to_integral_value():
                raise ReceiptRuleError(
                    f"{product.sku} is serial controlled; {item_qty} is not a whole piece")
            for _ in range(int(item_qty)):
                pieces.append((HuAllocationInput(
                    hu_id=item.hu_id, qty=Decimal(1),
                    lot_code=item.lot_code, quality_status=item.quality_status,
                ), scanned[cursor]))
                cursor += 1
        else:
            pieces.append((item, None))

    resolved: list[_ResolvedAllocation] = []
    from factoryflow.domain.posting import resolve_identity

    for item, serial_no in pieces:
        item_lot = item.lot_code if item.lot_code is not None else lot_code
        item_quality = (item.quality_status or quality_status).upper()
        if lot_code and item_lot != lot_code:
            raise ReceiptRuleError("载具批次与本次确认不一致，请按批次分别收货。")
        if product.batch_tracked and not (item_lot or "").strip():
            raise ReceiptRuleError("请核实实物批次。")
        if (item_quality not in ("AVAILABLE", "QUARANTINE", "BLOCKED")
                or ((product.inspection_required or quality_status != "AVAILABLE") and item_quality == "AVAILABLE")
                or (quality_status == "BLOCKED" and item_quality != "BLOCKED")):
            raise ReceiptRuleError("载具明细不得放宽收货质量条件。")
        identity = resolve_identity(
            session,
            product_id=line.product_id,
            owner_id=receipt.owner_id,
            uom=line.uom,
            lot_code=item_lot,
            serial_no=serial_no,
            quality_status=item_quality,
            hu_id=item.hu_id,
        )
        session.flush()
        resolved.append(
            _ResolvedAllocation(
                hu_id=item.hu_id,
                qty=_dec(item.qty),
                identity_id=identity.id,
                lot_code=item_lot,
                quality_status=item_quality,
                serial_no=serial_no,
            )
        )

    accepted: list[_ResolvedAllocation] = []
    excess: list[_ResolvedAllocation] = []
    budget = accepted_now
    for alloc in resolved:
        take = alloc.qty if alloc.qty <= budget else budget
        if take > 0:
            accepted.append(
                _ResolvedAllocation(
                    hu_id=alloc.hu_id,
                    qty=take,
                    identity_id=alloc.identity_id,
                    lot_code=alloc.lot_code,
                    quality_status=alloc.quality_status,
                    serial_no=alloc.serial_no,
                )
            )
            budget -= take
        rest = alloc.qty - take
        if rest > 0:
            excess.append(
                _ResolvedAllocation(
                    hu_id=alloc.hu_id,
                    qty=rest,
                    identity_id=alloc.identity_id,
                    lot_code=alloc.lot_code,
                    quality_status=alloc.quality_status,
                    serial_no=alloc.serial_no,
                )
            )
    return accepted, excess


def _record_allocation(
    session: Session, line: ReceiptLine, alloc: _ResolvedAllocation
) -> None:
    """Accumulate the allocation for this (line, HU, identity) triple.

    The identity is part of the key on purpose: one pallet can carry LOT-A and
    LOT-B, and merging those rows would destroy the lot/quality split that the
    ledger, the balances and the putaway demand all depend on (P0004.2-B §1).
    """
    existing = session.scalar(
        select(ReceiptHuAllocation).where(
            ReceiptHuAllocation.receipt_line_id == line.id,
            ReceiptHuAllocation.identity_id == alloc.identity_id,
            ReceiptHuAllocation.hu_id.is_(None)
            if alloc.hu_id is None
            else ReceiptHuAllocation.hu_id == alloc.hu_id,
        )
    )
    if existing is not None:
        existing.qty = existing.qty + alloc.qty
        return
    session.add(
        ReceiptHuAllocation(
            receipt_line_id=line.id,
            hu_id=alloc.hu_id,
            identity_id=alloc.identity_id,
            qty=alloc.qty,
            uom=line.uom,
        )
    )


def _apply_to_order(
    session: Session,
    receipt: Receipt,
    line: ReceiptLine,
    accepted_now: Decimal,
    demand_line: InboundLine | None = None,
) -> None:
    order = session.get(InboundOrder, receipt.inbound_order_id)
    if order is None:  # pragma: no cover - FK guarantees it
        return
    if line.inbound_line_id is not None and accepted_now > 0:
        order_line = demand_line or session.get(InboundLine, line.inbound_line_id)
        if order_line is not None:
            # F01: the demand line is the single authority for "how much has
            # been accepted against this demand", whichever receipt it came from.
            order_line.received_qty = order_line.received_qty + accepted_now
            if order_line.received_qty >= order_line.expected_qty:
                order_line.state = "received"
            elif order_line.received_qty > 0:
                order_line.state = "partial"
    # The order only reaches `received` when every line is satisfied in full.
    satisfied = all(
        ln.received_qty >= ln.expected_qty
        for ln in order.lines
        if ln.state not in ("cancelled", "closed")
    )
    all_done = all(
        ln.state in ("received", "closed", "cancelled") for ln in order.lines
    )
    if order.state in ("open", "partially_received"):
        target = "received" if (satisfied or all_done) else "partially_received"
        if target != order.state:
            _transition(order, target, _ORDER_TRANSITIONS, "inbound order")


def _receipt_line(session: Session, receipt_id: int, line_no: int) -> ReceiptLine:
    line = session.scalar(
        select(ReceiptLine).where(
            ReceiptLine.receipt_id == receipt_id, ReceiptLine.line_no == line_no
        )
    )
    if line is None:
        raise ValidationError(f"receipt {receipt_id} has no line {line_no}")
    return line


# ---------------------------------------------------------------------------
# variance adjudication
# ---------------------------------------------------------------------------


def adjudicate_variance(
    session: Session,
    variance_id: int,
    *,
    accept: bool,
    grant: ApprovalGrant | None,
    actor: str = "system",
    reason_code: str | None = None,
    note: str | None = None,
    at: datetime | None = None,
    data_scope=None,
) -> ReceiptVariance:
    """Accept or refuse the excess. Accepting posts it; refusing records why.

    Authority is *not* taken from the caller's word: an acceptance needs an
    already-verified `ApprovalGrant` covering this variance and quantity.

    F04: the accepted stock keeps the identity the excess arrived with
    (`hu_id` / `identity_id` / lot / quality). A variance without that
    provenance cannot be accepted — guessing "it is loose, available stock"
    would silently rewrite what the dock actually counted.
    """
    variance = session.get(ReceiptVariance, variance_id)
    if variance is None:
        raise ValidationError(f"unknown variance {variance_id}")
    receipt = _receipt(session, variance.receipt_id)

    # Both decisions — accepting and refusing — take the same warehouse lock and the
    # same row lock, so one decision cannot overwrite the other (W4-5 final).
    lock_receipt(session, receipt, data_scope)
    locked_receipt_id = receipt.id
    session.scalar(
        select(ReceiptVariance).where(ReceiptVariance.id == variance_id).with_for_update()
    )
    session.expire_all()
    variance = session.get(ReceiptVariance, variance_id)
    receipt = session.get(Receipt, variance.receipt_id)
    line = session.get(ReceiptLine, variance.receipt_line_id)
    if receipt is None or line is None:
        raise ReceiptRuleError("variance has no receipt line")
    if receipt.id != locked_receipt_id or line.receipt_id != receipt.id:
        from factoryflow.security import ScopeViolation

        raise ScopeViolation("收货差异归属发生变化。")
    if receipt.state in ("closed", "cancelled"):
        raise InboundStateError("收货单已结束。")
    if variance.state != "open":
        raise InboundStateError(
            f"variance {variance_id} is already {variance.state}"
        )
    if receipt.dock_location_id is None:
        receipt_dock = None
    else:
        receipt_dock = session.get(Location, receipt.dock_location_id)

    if accept:
        required = OVER_RECEIPT_CAPABILITY
        if grant is None:
            raise ReceiptRuleError(
                "accepting an over-receipt needs a verified approval grant"
            )
        scope = {
            "variance_id": variance.id,
            "receipt_line_id": line.id,
            "qty": str(variance.qty),
            "action": "accept",
        }
        if not grant.covers(required, scope):
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} does not cover accepting "
                f"{variance.qty} on variance {variance.id}"
            )
        if variance.kind != "over_receipt":
            raise ReceiptRuleError(
                f"variance {variance.id} is {variance.kind}; only an over-receipt can "
                "be accepted into stock"
            )
        if receipt_dock is None:
            raise ReceiptRuleError("receipt has no receiving location; cannot stock the excess")
        if variance.identity_id is None:
            raise ReceiptRuleError(
                f"variance {variance.id} has no arrival identity; the excess cannot be "
                "stocked without knowing which HU / lot / quality it was"
            )
        # The approval must bind the business facts of *this* acceptance, re-read under
        # the lock, not only the variance id (W4-5 final).
        if grant.scope.get("variance_id") != variance.id:
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} does not bind this variance"
            )
        if grant.scope.get("receipt_line_id") != variance.receipt_line_id:
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} does not bind this receipt line"
            )
        if grant.scope.get("qty") != str(variance.qty):
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} was issued for "
                f"{grant.scope.get('qty')}, this variance now holds {variance.qty}"
            )
        if grant.scope.get("action") != "accept":
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} does not authorise 'accept'"
            )
        if data_scope is not None:
            from factoryflow.security.authorization import authorize_receipt_variance

            authorize_receipt_variance(session, data_scope, variance_id)

        containers = _guard_landing(session, receipt, line, [variance])
        posting_lines = [
            PostingLine(
                location_id=receipt.dock_location_id,
                product_id=line.product_id,
                identity_id=variance.identity_id,
                qty_change=variance.qty,
                uom=line.uom,
                movement_type="receipt_over_accepted",
                actor=actor,
                batch=variance.lot_code,
                hu_id=variance.hu_id,
                owner_id=receipt.owner_id,
                quality_status=variance.quality_status,
                note=note,
                at=at,
                received_at=at,
            )
        ]
        post(
            session,
            command_ref=f"variance-accept:{variance.id}",
            payload_hash=compute_payload_hash(posting_lines),
            lines=posting_lines,
        )
        _verify_load(session, containers)
        line.accepted_qty = line.accepted_qty + variance.qty
        line.state = _line_state(line)
        variance.state = "accepted"
        variance.approval_grant_id = grant.grant_id
        variance.decided_by = grant.approver
        order_line = (
            session.get(InboundLine, line.inbound_line_id)
            if line.inbound_line_id
            else None
        )
        if order_line is not None:
            order_line.received_qty = order_line.received_qty + variance.qty
            if order_line.received_qty >= order_line.expected_qty:
                order_line.state = "received"
        _apply_to_order(session, receipt, line, Decimal(0), order_line)
        # The excess lives exactly where it arrived: same HU, same identity.
        alloc = _ResolvedAllocation(
            hu_id=variance.hu_id,
            qty=variance.qty,
            identity_id=variance.identity_id,
            lot_code=variance.lot_code,
            quality_status=variance.quality_status,
        )
        _record_allocation(session, line, alloc)
        pieces = []
        pieces.append(
            PutawayDemand(
                receipt_id=receipt.id,
                receipt_line_id=line.id,
                warehouse_id=receipt.warehouse_id,
                location_id=receipt.dock_location_id,
                identity_id=variance.identity_id,
                hu_id=variance.hu_id,
                qty=variance.qty,
                uom=line.uom,
                state="pending",
            )
        )
        session.add_all(pieces)
        session.flush()
        from factoryflow.services.flow_receipts import bind
        bind(session, receipt, pieces, actor)
        action = "variance.accept"
    else:
        variance.state = "rejected"
        variance.decided_by = actor
        action = "variance.reject"

    variance.decided_at = at or _now()
    variance.reason_code = reason_code or variance.reason_code
    if note:
        variance.note = note
    session.flush()
    record_audit(
        session,
        action=action,
        entity_type="receipt_variance",
        entity_id=variance.id,
        actor_id=actor,
        reason_code=variance.reason_code,
        metadata={
            "kind": variance.kind,
            "qty": str(variance.qty),
            "receipt_no": receipt.receipt_no,
            "grant": variance.approval_grant_id,
            "hu_id": variance.hu_id,
            "identity_id": variance.identity_id,
            "lot": variance.lot_code,
            "quality": variance.quality_status,
        },
    )
    return variance


# ---------------------------------------------------------------------------
# closing
# ---------------------------------------------------------------------------


def close_receipt(
    session: Session,
    receipt_id: int,
    *,
    grant: ApprovalGrant | None = None,
    actor: str = "system",
    allow_short: bool = True,
    finish_batch: bool = False,
    approved_digest: str | None = None,
    data_scope=None,
    note: str | None = None,
) -> Receipt:
    """Finish a receipt: register any shortfall, then close it.

    F01/F02: "short" is measured against the **demand line**, not against this
    receipt's private copy of the expected quantity. With two receipts against
    one demand, closing the one that merely delivered part of a satisfied demand
    is not a shortfall at all — the demand was met across both.
    """
    receipt = _receipt(session, receipt_id)
    order = lock_receipt(session, receipt, data_scope)
    if receipt.state == "closed" and approved_digest is None:
        return receipt
    if order.state in ("closed", "cancelled") or receipt.state == "closed":
        raise InboundStateError("原单或本次收货已结束。")
    if not receipt.lines:
        raise ReceiptRuleError("收货没有有效明细。")
    for line in receipt.lines:
        if line.inbound_line_id is not None and not any(
                d.id == line.inbound_line_id and d.product_id == line.product_id and d.uom == line.uom
                for d in order.lines):
            raise ReceiptRuleError("收货行与原单不一致。")
    if receipt.state in ("expected", "cancelled"):
        raise InboundStateError(
            f"receipt {receipt.receipt_no} is {receipt.state}; nothing to close"
        )
    open_variance = session.scalar(
        select(func.count())
        .select_from(ReceiptVariance)
        .where(
            ReceiptVariance.receipt_id == receipt.id, ReceiptVariance.state == "open"
        )
    )
    if open_variance:
        raise InboundStateError(
            f"receipt {receipt.receipt_no} has {open_variance} undecided variance(ies); "
            "adjudicate them before closing"
        )

    outstanding = any(d.received_qty < d.expected_qty and d.state not in ("closed", "cancelled")
                      for d in order.lines)
    if finish_batch and (not outstanding or not any(line.arrived_qty > 0 for line in receipt.lines)):
        raise ReceiptRuleError("只有已实收且原单未收足时才能分批继续。")
    if not finish_batch:
        from factoryflow.services.arrival_service import require_no_pending_arrivals
        require_no_pending_arrivals(session, order.id)
    shortfalls = [] if finish_batch else _demand_shortfalls(session, receipt)
    if approved_digest is not None:
        from factoryflow.services.document_review_service import _author

        _author(session, actor, "inbound.receive", order.warehouse_id, order.owner_id)
        expected = settlement.subject(session, {"receipt_id": receipt.id, "digest": approved_digest,
                                                "reason": note or ""})
        if (not shortfalls or not grant or grant.scope != expected
                or not grant.covers(settlement.SHORT, expected) or grant.approver == actor):
            raise ReceiptRuleError("短收审批依据不一致，请重新申请。")
    if shortfalls and not allow_short:
        raise ReceiptRuleError(
            f"receipt {receipt.receipt_no} would leave the demand short by "
            f"{sum(q for _, _, q in shortfalls)}"
        )
    if shortfalls and approved_digest is None:
        if grant is None:
            raise ReceiptRuleError(
                f"receipt {receipt.receipt_no} would leave the demand short by "
                f"{sum(q for _, _, q in shortfalls)}; closing it needs an approval grant"
            )
        scope = {"receipt_id": receipt.id, "action": "close_short"}
        if grant.scope != scope or not grant.covers(SHORT_RECEIPT_CAPABILITY, scope):
            raise ReceiptRuleError(
                f"approval grant {grant.grant_id} does not cover closing this short receipt"
            )

    for line, demand_line, missing in shortfalls:
        session.add(
            ReceiptVariance(
                receipt_id=receipt.id,
                receipt_line_id=line.id,
                kind="short_receipt",
                qty=missing,
                uom=line.uom,
                state="closed",
                reason_code="short_receipt",
                decided_by=grant.approver if grant else actor,
                decided_at=_now(),
                approval_grant_id=grant.grant_id if grant else None,
                note=note,
            )
        )
        line.state = "closed"
        if demand_line is not None:
            # The shortfall is settled once, on the demand line it belongs to,
            # so a later close of a sibling receipt does not report it again.
            demand_line.state = "closed"

    if receipt.state in ("arrived", "receiving", "variance_pending"):
        _transition(receipt, "received", _RECEIPT_TRANSITIONS, "receipt")
    _transition(receipt, "closed", _RECEIPT_TRANSITIONS, "receipt")
    receipt.closed_at = _now()
    session.flush()

    order = session.get(InboundOrder, receipt.inbound_order_id)
    if order is not None and order.state not in ("closed", "cancelled"):
        siblings_open = session.scalar(
            select(func.count())
            .select_from(Receipt)
            .where(
                Receipt.inbound_order_id == order.id,
                Receipt.id != receipt.id,
                Receipt.state.notin_(("closed", "cancelled")),
            )
        )
        if not siblings_open and not finish_batch and not any(
                d.state not in ("closed", "cancelled") and d.received_qty < d.expected_qty for d in order.lines):
            for order_line in order.lines:
                if order_line.state not in ("received", "closed", "cancelled"):
                    order_line.state = "closed"
            if order.state != "received":
                _transition(order, "received", _ORDER_TRANSITIONS, "inbound order")
            _transition(order, "closed", _ORDER_TRANSITIONS, "inbound order")
            order.closed_at = _now()
    record_audit(
        session,
        action="receipt.closed",
        entity_type="receipt",
        entity_id=receipt.id,
        actor_id=actor,
        reason_code="short_receipt" if shortfalls else None,
        metadata={
            "receipt_no": receipt.receipt_no,
            "finish_batch": finish_batch,
            "note": note,
            "approval_digest": approved_digest,
            "short_lines": len(shortfalls),
            "short_total": (str(sum((q for _, _, q in shortfalls), Decimal(0)))
                            if len({r.uom for r, _, _ in shortfalls}) <= 1 else None),
            "short_by_line": [{"line_no": r.line_no, "uom": r.uom, "qty": str(q)} for r, _, q in shortfalls],
            "grant": grant.grant_id if grant else None,
        },
    )
    session.flush()
    return receipt


def _demand_shortfalls(
    session: Session, receipt: Receipt
) -> list[tuple[ReceiptLine, InboundLine | None, Decimal]]:
    """Quantities this receipt leaves outstanding on its demand lines."""
    out: list[tuple[ReceiptLine, InboundLine | None, Decimal]] = []
    for line in receipt.lines:
        if line.state in ("cancelled",):
            continue
        demand_line = (
            session.scalar(
                select(InboundLine)
                .where(InboundLine.id == line.inbound_line_id)
                .with_for_update()
            )
            if line.inbound_line_id is not None
            else None
        )
        if demand_line is None:
            missing = line.expected_qty - line.arrived_qty
            if missing > 0:
                out.append((line, None, missing))
            continue
        if demand_line.state in ("closed", "cancelled"):
            continue
        missing = demand_line.expected_qty - demand_line.received_qty
        if missing > 0:
            out.append((line, demand_line, missing))
    return out


# ---------------------------------------------------------------------------
# read side
# ---------------------------------------------------------------------------


def receipt_view(session: Session, receipt_id: int) -> dict[str, Any]:
    receipt = _receipt(session, receipt_id)
    lines = []
    for line in receipt.lines:
        allocations = session.scalars(
            select(ReceiptHuAllocation).where(
                ReceiptHuAllocation.receipt_line_id == line.id
            )
        ).all()
        variances = session.scalars(
            select(ReceiptVariance).where(ReceiptVariance.receipt_line_id == line.id)
        ).all()
        stocked = sum((a.qty for a in allocations), Decimal(0))
        lines.append(
            {
                "line_no": line.line_no,
                "product_id": line.product_id,
                "uom": line.uom,
                "expected_qty": str(line.expected_qty),
                "arrived_qty": str(line.arrived_qty),
                "accepted_qty": str(line.accepted_qty),
                "unstocked_qty": str(line.arrived_qty - line.accepted_qty),
                "state": line.state,
                "hu_allocations": [
                    {"hu_id": a.hu_id, "qty": str(a.qty), "identity_id": a.identity_id}
                    for a in allocations
                ],
                "variances": [
                    {
                        "id": v.id,
                        "kind": v.kind,
                        "qty": str(v.qty),
                        "state": v.state,
                        "reason_code": v.reason_code,
                    }
                    for v in variances
                ],
                "stocked_qty": str(stocked),
            }
        )
    return {
        "id": receipt.id,
        "receipt_no": receipt.receipt_no,
        "inbound_order_id": receipt.inbound_order_id,
        "warehouse_id": receipt.warehouse_id,
        "owner_id": receipt.owner_id,
        "state": receipt.state,
        "kind": receipt.kind,
        "dock_location_id": receipt.dock_location_id,
        "lines": lines,
        "putaway_demands": [
            {
                "id": d.id,
                "line_no": None,
                "receipt_line_id": d.receipt_line_id,
                "hu_id": d.hu_id,
                "qty": str(d.qty),
                "state": d.state,
            }
            for d in session.scalars(
                select(PutawayDemand).where(PutawayDemand.receipt_id == receipt.id)
            ).all()
        ],
    }


def pending_putaway(
    session: Session, *, warehouse_id: int, scope=None
) -> list[dict[str, Any]]:
    """Query interface for package B: persisted, queryable pending putaway demand.

    `scope` restricts the demand to the caller's warehouse **and** owner (through the
    demand's inventory identity) inside SQL (RP-01 W4-1A). The capability handler
    always passes it; internal business callers keep the pre-existing behaviour.
    """
    predicates = list(scope.predicates(PutawayDemand)) if scope is not None else []
    rows = session.scalars(
        select(PutawayDemand)
        .where(
            PutawayDemand.warehouse_id == warehouse_id,
            PutawayDemand.state == "pending",
            *predicates,
        )
        .order_by(PutawayDemand.id)
    ).all()
    return [
        {
            "id": r.id,
            "receipt_id": r.receipt_id,
            "receipt_line_id": r.receipt_line_id,
            "location_id": r.location_id,
            "identity_id": r.identity_id,
            "hu_id": r.hu_id,
            "qty": str(r.qty),
            "uom": r.uom,
        }
        for r in rows
    ]


def open_variances(
    session: Session, *, receipt_id: int | None = None, scope=None
) -> list[dict[str, Any]]:
    """Open variances.

    `scope` (a `DataScope`) is applied as SQL predicates over the variance's receipt,
    so another owner's variances never leave the database (RP-01 W4-1A). The capability
    handler always passes it; internal business callers keep the previous behaviour.
    """
    stmt = select(ReceiptVariance)
    if scope is not None:
        stmt = stmt.where(*scope.predicates(ReceiptVariance))
    if receipt_id is not None:
        stmt = stmt.where(ReceiptVariance.receipt_id == receipt_id)
    stmt = stmt.order_by(ReceiptVariance.id)
    return [
        {
            "id": v.id,
            "receipt_id": v.receipt_id,
            "receipt_line_id": v.receipt_line_id,
            "kind": v.kind,
            "qty": str(v.qty),
            "uom": v.uom,
            "state": v.state,
            "reason_code": v.reason_code,
            "approval_grant_id": v.approval_grant_id,
            "note": v.note if v.state != "open" else None,
            "decided_by": v.decided_by,
            "lot_code": v.lot_code,
        }
        for v in session.scalars(stmt).all()
    ]


def on_hand(session: Session, *, warehouse_id: int, product_id: int) -> Decimal:
    """Total on hand for one product in one warehouse (semantic-oracle helper)."""
    total = session.scalar(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0))
        .select_from(StockBalance)
        .join(Location, StockBalance.location_id == Location.id)
        .where(Location.warehouse_id == warehouse_id, StockBalance.product_id == product_id)
    )
    return Decimal(total or 0)


def ledger_total(session: Session, *, product_id: int, movement_type: str | None = None) -> Decimal:
    stmt = select(func.coalesce(func.sum(StockLedger.qty_change), 0)).where(
        StockLedger.product_id == product_id
    )
    if movement_type:
        stmt = stmt.where(StockLedger.movement_type == movement_type)
    return Decimal(session.scalar(stmt) or 0)


def inbound_invariant_violations(session: Session) -> list[dict[str, Any]]:
    """Package A invariants, evaluated over the whole database."""
    problems: list[dict[str, Any]] = []

    # I-A1: accepted never exceeds arrived, and both are non-negative.
    for line in session.scalars(select(ReceiptLine)).all():
        if line.accepted_qty < 0 or line.arrived_qty < 0:
            problems.append(
                {
                    "invariant": "I-A1-negative-quantity",
                    "receipt_line_id": line.id,
                    "arrived": str(line.arrived_qty),
                    "accepted": str(line.accepted_qty),
                }
            )
        if line.accepted_qty > line.arrived_qty:
            problems.append(
                {
                    "invariant": "I-A1-accepted-over-arrived",
                    "receipt_line_id": line.id,
                    "arrived": str(line.arrived_qty),
                    "accepted": str(line.accepted_qty),
                }
            )

        # I-A2: every unstocked unit is explained by an undecided/rejected over variance.
        explained = sum(
            (
                v.qty
                for v in session.scalars(
                    select(ReceiptVariance).where(
                        ReceiptVariance.receipt_line_id == line.id,
                        ReceiptVariance.kind == "over_receipt",
                        ReceiptVariance.state.in_(("open", "rejected")),
                    )
                ).all()
            ),
            Decimal(0),
        )
        outstanding = line.arrived_qty - line.accepted_qty
        if outstanding != explained:
            problems.append(
                {
                    "invariant": "I-A2-unexplained-arrival",
                    "receipt_line_id": line.id,
                    "outstanding": str(outstanding),
                    "explained": str(explained),
                }
            )

        # I-A4: HU allocations always add up to what was accepted.
        allocated = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(ReceiptHuAllocation.qty), 0)).where(
                    ReceiptHuAllocation.receipt_line_id == line.id
                )
            )
            or 0
        )
        if allocated != line.accepted_qty:
            problems.append(
                {
                    "invariant": "I-A4-allocation-mismatch",
                    "receipt_line_id": line.id,
                    "allocated": str(allocated),
                    "accepted": str(line.accepted_qty),
                }
            )

    # I-A6: an accepted over-receipt must be attributable to a real identity.
    for variance in session.scalars(select(ReceiptVariance)).all():
        if variance.state == "accepted" and variance.identity_id is None:
            problems.append(
                {
                    "invariant": "I-A6-accepted-variance-without-identity",
                    "receipt_variance_id": variance.id,
                    "qty": str(variance.qty),
                }
            )
        if variance.kind == "over_receipt" and variance.state in ("open", "rejected"):
            # The excess is physically present, so it must still name its stock.
            if variance.qty <= 0:
                problems.append(
                    {
                        "invariant": "I-A6-non-positive-variance",
                        "receipt_variance_id": variance.id,
                        "qty": str(variance.qty),
                    }
                )

    # Note: there is deliberately **no** "demand is never over-satisfied" check.
    # Accepting an over-receipt under authority (CAP-IN-011) legitimately stocks
    # more than the demand; the guarantee we do enforce is that the *remainder*
    # is spent once (F01/F02 — single locked authority, see `_demand_remainder`),
    # and that every accepted unit is attributable (I-A5/I-A6).

    # I-A5: the demand line totals what the receipts accepted against it.
    for order_line in session.scalars(select(InboundLine)).all():
        accepted = Decimal(
            session.scalar(
                select(func.coalesce(func.sum(ReceiptLine.accepted_qty), 0)).where(
                    ReceiptLine.inbound_line_id == order_line.id
                )
            )
            or 0
        )
        if accepted != order_line.received_qty:
            problems.append(
                {
                    "invariant": "I-A5-order-line-received-mismatch",
                    "inbound_line_id": order_line.id,
                    "order_line_received": str(order_line.received_qty),
                    "receipt_accepted": str(accepted),
                }
            )
    return problems
