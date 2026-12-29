"""Inbound: inbound orders, receipts, HU allocations, variances, putaway demand.

Reuse (Q7 Simple WMS, MIT, commit d0b1cbe):
  * `api/wms/models/documents.py:Receipt/ReceiptLine` — order header + line shape,
    cumulative `received_qty`, receipt lifecycle vocabulary
    (expected/arrived/receiving/complete/closed_short/cancelled);
  * `api/wms/services/tasks.py:_confirm_receive` — the confirmation rules:
    a target location is mandatory, batch must match the line and be present when
    the product is batch-tracked, quantity must be positive, mixing is checked,
    and an *over-tolerance* arrival needs supervisor authority;
  * `api/wms/services/batches.py:ensure` — a named batch creates the lot master.

Adapted (documented in `docs/research/wms-reuse-provenance.md`):
  * identity resolution goes through `posting.resolve_identity` (D0007) instead of
    a free-text batch column;
  * over-receipt is a first-class `ReceiptVariance` record rather than a
    `supervisor_override` reason on a ledger row (R00 §七 design);
  * a receipt line may be spread over several HUs (R01.2 intake D-2), recorded in
    `receipt_hu_allocation`, so one line no longer implies one container;
  * short/over quantities are separated from *accepted* quantities: the
    physically arrived amount and the stocked amount are different facts.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    JSON,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base
from factoryflow.domain.partner import Partner

#: Inbound order lifecycle (R00 §五 lifecycle 1).
ORDER_STATES = ("draft", "open", "partially_received", "received", "closed", "cancelled")
ORDER_TERMINAL = ("received", "closed", "cancelled")

#: Receipt lifecycle (R00 §五 lifecycle 2, Q7 vocabulary adapted).
RECEIPT_STATES = (
    "expected",
    "arrived",
    "receiving",
    "received",
    "variance_pending",
    "closed",
    "cancelled",
)
RECEIPT_TERMINAL = ("closed", "cancelled")
#: States in which a confirmation may still be accepted.
RECEIPT_RECEIVABLE = ("arrived", "receiving", "variance_pending")

LINE_STATES = ("open", "partial", "received", "closed", "cancelled")

VARIANCE_KINDS = ("over_receipt", "short_receipt")
VARIANCE_STATES = ("open", "accepted", "rejected", "closed")


class InboundOrder(Base):
    """The demand: what we expect to receive (not the receipt fact)."""

    __tablename__ = "inbound_order"
    __table_args__ = (
        CheckConstraint("(partner_id IS NULL) = (partner_snapshot IS NULL)",
                        name="ck_inbound_order_partner"),
        UniqueConstraint("order_no", name="uq_inbound_order_no"),
        CheckConstraint(
            "state IN ('" + "','".join(ORDER_STATES) + "')", name="ck_inbound_order_state"
        ),
    )

    partner_id: Mapped[int | None] = mapped_column(ForeignKey(Partner.id), index=True)
    partner_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    responsible: Mapped[str | None] = mapped_column(String(64))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    supplier_ref: Mapped[str | None] = mapped_column(String(120))
    #: supplier / transfer / production / return (Q7 `Receipt.kind`)
    kind: Mapped[str] = mapped_column(String(16), default="supplier")
    state: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[InboundLine]] = relationship(
        back_populates="order", order_by="InboundLine.line_no"
    )


class InboundLine(Base):
    __tablename__ = "inbound_line"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_inbound_line_no"),
        CheckConstraint("min_remaining_days BETWEEN 0 AND 36500", name="ck_inbound_line_days"),
        CheckConstraint("expected_qty > 0", name="ck_inbound_line_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("inbound_order.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    lot_code: Mapped[str | None] = mapped_column(String(64))
    min_remaining_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expected_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Cumulative quantity that has been *stocked* against this demand line.
    received_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="open")

    order: Mapped[InboundOrder] = relationship(back_populates="lines")


class Receipt(Base):
    """The arrival fact: what physically turned up, and what we accepted."""

    __tablename__ = "receipt"
    __table_args__ = (
        UniqueConstraint("receipt_no", name="uq_receipt_no"),
        CheckConstraint(
            "state IN ('" + "','".join(RECEIPT_STATES) + "')", name="ck_receipt_state"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), index=True)
    inbound_order_id: Mapped[int] = mapped_column(
        ForeignKey("inbound_order.id"), index=True
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    supplier_ref: Mapped[str | None] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16), default="supplier")
    state: Mapped[str] = mapped_column(String(24), default="expected", index=True)
    #: Where the stock lands on posting (Q7 requires an explicit target).
    dock_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[ReceiptLine]] = relationship(
        back_populates="receipt", order_by="ReceiptLine.line_no"
    )


class ReceiptLine(Base):
    """One line of the arrival: expected vs arrived vs accepted (three facts)."""

    __tablename__ = "receipt_line"
    __table_args__ = (
        UniqueConstraint("receipt_id", "line_no", name="uq_receipt_line_no"),
        CheckConstraint("arrived_qty >= 0", name="ck_receipt_line_arrived"),
        CheckConstraint("accepted_qty >= 0", name="ck_receipt_line_accepted"),
        CheckConstraint("accepted_qty <= arrived_qty", name="ck_receipt_line_conserving"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("receipt.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    inbound_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("inbound_line.id"), index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    lot_code: Mapped[str | None] = mapped_column(String(64))
    uom: Mapped[str] = mapped_column(String(16))
    #: What the demand line asked for (copied, never overwritten by arrivals).
    expected_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Physical quantity that arrived (cumulative).
    arrived_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    #: Quantity actually stocked (cumulative) — this is what the ledger holds.
    accepted_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    state: Mapped[str] = mapped_column(String(16), default="open")

    receipt: Mapped[Receipt] = relationship(back_populates="lines")

    @property
    def unstocked_qty(self) -> Decimal:
        return self.arrived_qty - self.accepted_qty


class ReceiptHuAllocation(Base):
    """How accepted stock of a receipt line is distributed over HUs (D-2).

    `hu_id` is NULL for loose (散货) stock, which is a legitimate receipt shape.
    One row per (line, HU, identity): a pallet carrying two lots has two rows,
    because lot and quality are part of the stock identity (D0007), not an
    attribute of the pallet. Quantities here add up to `accepted_qty` (I-A4).
    """

    __tablename__ = "receipt_hu_allocation"
    __table_args__ = (
        # A HU may hold several identities at once (LOT-A 30 + LOT-B 20 on one
        # pallet), so the key must include the identity: merging by HU alone
        # silently loses the lot/quality split (P0004.2-B §1).
        UniqueConstraint(
            "receipt_line_id", "hu_id", "identity_id", name="uq_receipt_hu_allocation",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("qty > 0", name="ck_receipt_hu_allocation_qty"),
        Index("ix_receipt_hu_allocation_line", "receipt_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_line_id: Mapped[int] = mapped_column(
        ForeignKey("receipt_line.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReceiptConfirmation(Base):
    """One confirmation command (idempotency + audit for a receive call)."""

    __tablename__ = "receipt_confirmation"
    __table_args__ = (
        UniqueConstraint("command_ref", name="uq_receipt_confirmation_ref"),
        CheckConstraint("qty > 0", name="ck_receipt_confirmation_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    receipt_line_id: Mapped[int] = mapped_column(
        ForeignKey("receipt_line.id"), index=True
    )
    #: Physically arrived in this call.
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Stocked in this call (may be less when the excess is held as a variance).
    accepted_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Digest of the *business request* (qty/allocations/lot/quality). A replay
    #: must match it exactly, otherwise it is a different command (F03).
    request_digest: Mapped[str | None] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReceiptVariance(Base):
    """An independent difference fact (R00 §五.2): never a silent adjustment."""

    __tablename__ = "receipt_variance"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('" + "','".join(VARIANCE_KINDS) + "')", name="ck_variance_kind"
        ),
        CheckConstraint(
            "state IN ('" + "','".join(VARIANCE_STATES) + "')", name="ck_variance_state"
        ),
        CheckConstraint("qty > 0", name="ck_variance_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("receipt.id"), index=True)
    receipt_line_id: Mapped[int] = mapped_column(
        ForeignKey("receipt_line.id"), index=True
    )
    kind: Mapped[str] = mapped_column(String(24), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    reason_code: Mapped[str] = mapped_column(String(64))
    # --- original arrival identity (F04) --------------------------------
    #: The excess is *this* stock: the HU, lot and quality it physically arrived
    #: with. Accepting it must post that identity, never a generic loose row.
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    lot_code: Mapped[str | None] = mapped_column(String(64))
    quality_status: Mapped[str] = mapped_column(
        String(16), default="AVAILABLE", server_default="AVAILABLE"
    )
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The verified approval grant id that authorised an accepted over-receipt.
    approval_grant_id: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PutawayDemand(Base):
    """Persisted pending-putaway demand produced by receiving (D-7).

    Intentionally *not* a task: the warehouse task engine arrives in package B.
    """

    __tablename__ = "putaway_demand"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_putaway_demand_qty"),
        CheckConstraint("state IN ('pending','claimed','done','cancelled')",
                        name="ck_putaway_demand_state"),
        Index("ix_putaway_demand_pending", "warehouse_id", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("receipt.id"), index=True)
    receipt_line_id: Mapped[int] = mapped_column(
        ForeignKey("receipt_line.id"), index=True
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ArrivalNotice(Base):
    """一车到货预告。实到前没有收货单和余额。"""

    __tablename__ = "arrival_notice"
    __table_args__ = (
        CheckConstraint("state IN ('expected','scheduled','arrived','cancelled')",
                        name="ck_arrival_state"),
        CheckConstraint("version > 0", name="ck_arrival_revision"),
        CheckConstraint("(state = 'arrived') = (receipt_id IS NOT NULL)", name="ck_arrival_receipt"),
        CheckConstraint("(dock_id IS NULL AND window_end IS NULL AND state IN ('expected','cancelled')) OR "
                        "(dock_id IS NOT NULL AND window_end IS NOT NULL AND window_end > expected_at "
                        "AND state != 'expected')", name="ck_arrival_window"),
        Index("ix_arrival_slot", "dock_id", "expected_at", "window_end"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    notice_no: Mapped[str] = mapped_column(String(64), unique=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("inbound_order.id"), index=True)
    dock_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    expected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    initial_expected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supplier_ref: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(64))
    changed_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("receipt.id"), unique=True)


class ArrivalPlanLine(Base):
    __tablename__ = "arrival_plan_line"
    __table_args__ = (CheckConstraint("qty > 0", name="ck_arrival_line_qty"),)
    notice_id: Mapped[int] = mapped_column(ForeignKey("arrival_notice.id"), primary_key=True)
    inbound_line_id: Mapped[int] = mapped_column(ForeignKey("inbound_line.id"), primary_key=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
