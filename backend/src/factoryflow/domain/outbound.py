"""Outbound: demand → allocation → reservation → pick → staging → shipment (D).

The five-step model fixed in R01, expressed as five different things:

  ① demand        `outbound_order` / `outbound_line`      — what the customer wants
  ② allocation    `outbound_allocation`                   — which stock we *intend* to use
  ③ reservation   `ReservationGroup`/`ReservationAllocation` — the stock is now spoken for
  ④ pick          `WarehouseTask(kind='pick')`             — a person/machine moves it
  ⑤ staging       `staging_binding`                        — the picked stock belongs to a line
  ⑥ shipment      `shipment` / `shipment_line`             — it left the building

Steps ①②⑤⑥ are business records; only ④ (pick) and ⑥ (ship) touch stock, and both
go through the single posting engine. That separation is the whole point: a
business allocation is a plan, a reservation is a claim, a pick is a movement, and
a shipment is a consumption.

Two deliberate couplings:

  * **A pick and its staging binding are one transaction.** Stock landing in STAGE
    without a binding would be stock nobody can explain or ship — the classic
    "orphan staging" defect, which `outbound_invariant_violations()` reports.
  * **A reservation follows the stock it protects.** Picking moves the reservation
    allocation from BIN to STAGE so `reserved` never sits on a location that no
    longer holds the goods (S-15 semantics, reused rather than reimplemented).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base
from factoryflow.domain.partner import Partner

#: `partially_allocated` is a real state: some lines could not be covered.
OUTBOUND_STATES = (
    "draft",
    "open",
    "partially_allocated",
    "allocated",
    "picking",
    "staged",
    "partially_shipped",
    "shipped",
    "closed",
    "cancelled",
)
OUTBOUND_TERMINAL = ("shipped", "closed", "cancelled")

OUTBOUND_LINE_STATES = (
    "open",
    "partially_allocated",
    "allocated",
    "picking",
    "staged",
    "partially_shipped",
    "shipped",
    "cancelled",
)

ALLOCATION_STATES = ("allocated", "reserved", "picked", "shipped", "released")

BINDING_STATES = ("bound", "partially_shipped", "fulfilled", "released")

SHIPMENT_STATES = ("draft", "shipped", "cancelled")
SHIPMENT_LINE_STATES = ("draft", "shipped", "cancelled")

#: A packing unit is a shipping instance over an HU (P0005.2 §3.5).
PACKING_UNIT_STATES = ("open", "sealed", "unpacked", "repacked", "shipped", "cancelled")


class OutboundOrder(Base):
    __tablename__ = "outbound_order"
    __table_args__ = (
        CheckConstraint("(partner_id IS NULL) = (partner_snapshot IS NULL)",
                        name="ck_outbound_order_partner"),
        UniqueConstraint("order_no", name="uq_outbound_order_no"),
        CheckConstraint("dispatch_mode IN ('direct','checked')", name="ck_outbound_dispatch"),
        CheckConstraint("priority IN ('normal','urgent')", name="ck_outbound_priority"),
        CheckConstraint(
            "state IN ('" + "','".join(OUTBOUND_STATES) + "')",
            name="ck_outbound_order_state",
        ),
    )

    partner_id: Mapped[int | None] = mapped_column(ForeignKey(Partner.id), index=True)
    partner_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    responsible: Mapped[str | None] = mapped_column(String(64))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    customer_ref: Mapped[str | None] = mapped_column(String(120))
    promised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_mode: Mapped[str] = mapped_column(String(12), default="direct", server_default="direct")
    priority: Mapped[str] = mapped_column(String(12), default="normal", server_default="normal")
    state: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    #: Where picked stock waits before shipping. Must be a staging location.
    staging_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[OutboundLine]] = relationship(
        back_populates="order", order_by="OutboundLine.line_no"
    )


class OutboundLine(Base):
    __tablename__ = "outbound_line"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_outbound_line_no"),
        CheckConstraint("min_remaining_days BETWEEN 0 AND 36500", name="ck_outbound_line_days"),
        CheckConstraint("qty > 0", name="ck_outbound_line_qty"),
        CheckConstraint("waived_qty >= 0 AND (waived_qty = 0 OR waived_qty + shipped_qty = qty)",
                        name="ck_outbound_waived"),
        CheckConstraint("allocated_qty >= 0", name="ck_outbound_line_allocated"),
        CheckConstraint("short_qty >= 0", name="ck_outbound_line_short"),
        CheckConstraint("picked_qty >= 0", name="ck_outbound_line_picked"),
        CheckConstraint("shipped_qty >= 0", name="ck_outbound_line_shipped"),
        CheckConstraint(
            "state IN ('" + "','".join(OUTBOUND_LINE_STATES) + "')",
            name="ck_outbound_line_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_order.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    lot_code: Mapped[str | None] = mapped_column(String(64))
    min_remaining_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    allocated_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    #: The uncovered remainder — a stored fact, never a silent rounding.
    waived_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0), server_default="0")
    short_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    picked_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    shipped_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    state: Mapped[str] = mapped_column(String(24), default="open")

    order: Mapped[OutboundOrder] = relationship(back_populates="lines")


class OutboundAllocationCommand(Base):
    """One allocation command and the payload it was issued with (F02).

    Idempotency belongs to the *command*, not to a row: a single command creates
    as many allocation rows as it needs. Replaying it with the same payload is a
    no-op; reusing the reference with a different payload is a conflict.
    """

    __tablename__ = "outbound_allocation_command"
    __table_args__ = (
        UniqueConstraint("command_ref", name="uq_outbound_allocation_command"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(64))
    outbound_order_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_order.id"), index=True
    )
    #: Digest of the requested payload (order + which lines were asked for).
    payload_hash: Mapped[str] = mapped_column(String(64))
    allocations: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class OutboundAllocation(Base):
    """Which stock this demand *intends* to use. Changes no balance."""

    __tablename__ = "outbound_allocation"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_outbound_allocation_qty"),
        CheckConstraint(
            "state IN ('" + "','".join(ALLOCATION_STATES) + "')",
            name="ck_outbound_allocation_state",
        ),
        Index("ix_outbound_allocation_line", "order_line_id"),
        Index("ux_dock_active", "dock_demand_id", unique=True, postgresql_where=text(
            "dock_demand_id IS NOT NULL AND state <> 'released'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_line_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_line.id", ondelete="CASCADE"), index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="allocated", index=True)
    dock_demand_id: Mapped[int | None] = mapped_column(ForeignKey("putaway_demand.id"))
    #: The reservation that materialised this plan (step ③).
    reservation_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("reservation_group.id")
    )
    picked_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    shipped_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    #: The command that produced this row. Not unique: one command legitimately
    #: creates several allocations (60 from one bin + 40 from another). Command
    #: idempotency is recorded in `outbound_allocation_command`.
    command_ref: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StagingBinding(Base):
    """Picked stock that belongs to a specific outbound line (CAP-OUT-009).

    Without this, STAGE would hold stock nobody can attribute: unsellable,
    unshippable and impossible to reconcile. `shipped_qty` is what keeps a
    partially shipped binding alive instead of silently becoming orphan stock.
    """

    __tablename__ = "staging_binding"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_staging_binding_qty"),
        CheckConstraint("shipped_qty >= 0", name="ck_staging_binding_shipped"),
        CheckConstraint("shipped_qty <= qty", name="ck_staging_binding_ship_le_qty"),
        CheckConstraint(
            "state IN ('" + "','".join(BINDING_STATES) + "')",
            name="ck_staging_binding_state",
        ),
        Index("ix_staging_binding_stage", "staging_location_id", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    outbound_line_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_line.id"), index=True
    )
    allocation_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_allocation.id"), index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    packing_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("packing_unit.id")
    )
    staging_location_id: Mapped[int] = mapped_column(
        ForeignKey("location.id"), index=True
    )
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    shipped_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="bound", index=True)
    #: The pick posting that produced this staged stock. A whole container arrives as itself; a
    #: part taken out of a container arrives as loose stock, and this command is the proof that
    #: the two identities are the same goods (migration 0063).
    pick_command_id: Mapped[int | None] = mapped_column(
        ForeignKey("posting_command.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    @property
    def remaining(self) -> Decimal:
        return self.qty - self.shipped_qty


class Shipment(Base):
    __tablename__ = "shipment"
    __table_args__ = (
        UniqueConstraint("shipment_no", name="uq_shipment_no"),
        CheckConstraint(
            "state IN ('" + "','".join(SHIPMENT_STATES) + "')",
            name="ck_shipment_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_no: Mapped[str] = mapped_column(String(64), index=True)
    outbound_order_id: Mapped[int] = mapped_column(
        ForeignKey("outbound_order.id"), index=True
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    carrier_ref: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[ShipmentLine]] = relationship(
        back_populates="shipment", order_by="ShipmentLine.line_no"
    )


class ShipmentLine(Base):
    __tablename__ = "shipment_line"
    __table_args__ = (
        UniqueConstraint("shipment_id", "line_no", name="uq_shipment_line_no"),
        CheckConstraint("qty > 0", name="ck_shipment_line_qty"),
        CheckConstraint(
            "state IN ('" + "','".join(SHIPMENT_LINE_STATES) + "')",
            name="ck_shipment_line_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(
        ForeignKey("shipment.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    binding_id: Mapped[int] = mapped_column(
        ForeignKey("staging_binding.id"), index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="draft")

    shipment: Mapped[Shipment] = relationship(back_populates="lines")


class PackingUnit(Base):
    """A shipping instance over exactly one HU (carton/pallet/box).

    Division of responsibility (P0005.2 §3.5): the HU owns the physical container and the
    stock; the packing unit owns the shipping lifecycle (open -> sealed -> shipped, plus
    unpacked/repacked/cancelled) and the traceability chain. Contents are never copied
    here - they are always read through the HU, so there is no second content ledger.
    """

    __tablename__ = "packing_unit"
    __table_args__ = (
        UniqueConstraint("code", name="uq_packing_unit_code"),
        CheckConstraint(
            "state IN ('" + "','".join(PACKING_UNIT_STATES) + "')",
            name="ck_packing_unit_state",
        ),
        Index("ix_packing_unit_state", "state"),
        Index("ix_packing_unit_shipment", "shipment_id"),
        Index(
            "uq_packing_unit_live_hu", "hu_id", unique=True,
            postgresql_where=text("state IN ('open', 'sealed') AND hu_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64))
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipment.id"))
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse.id"))
    packaging_spec_id: Mapped[int | None] = mapped_column(
        ForeignKey("packaging_spec.id")
    )
    state: Mapped[str] = mapped_column(String(16), default="open")
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sealed_by: Mapped[str | None] = mapped_column(String(64))
    repack_of_id: Mapped[int | None] = mapped_column(ForeignKey("packing_unit.id"))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StagingPackEvent(Base):
    """装箱和撤装的来源证明，数量事实仍以 Posting Core 两侧流水为准。"""

    __tablename__ = "staging_pack_event"
    __table_args__ = (
        CheckConstraint("kind IN ('load','unload')", name="ck_staging_pack_kind"),
        CheckConstraint("qty > 0 AND from_identity_id <> to_identity_id",
                        name="ck_staging_pack_transition"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    binding_id: Mapped[int] = mapped_column(ForeignKey("staging_binding.id"), index=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("outbound_allocation.id"))
    packing_unit_id: Mapped[int] = mapped_column(ForeignKey("packing_unit.id"), index=True)
    command_id: Mapped[int] = mapped_column(ForeignKey("posting_command.id"), unique=True)
    from_identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    to_identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    kind: Mapped[str] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    actor: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())



class FulfilmentNote(Base):
    """订单级原因与跟进历史。该行永不代替库存或发运事实。"""
    __tablename__ = "fulfilment_note"
    __table_args__ = (
        UniqueConstraint("order_id", "revision", name="uq_fulfilment_revision"),
        CheckConstraint("revision > 0", name="ck_fulfilment_revision"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("outbound_order.id"))
    revision: Mapped[int]
    reason: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboundDisposition(Base):
    """出库剩余意图的明确处理，原需求和发出历史不变。"""
    __tablename__ = "outbound_disposition"
    __table_args__ = (
        CheckConstraint("action IN ('stop','reopen','discard_plan','putback')", name="ck_outbound_disposition_action"),
        UniqueConstraint("order_id", "digest", name="uq_outbound_disposition_digest"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("outbound_order.id"), index=True)
    action: Mapped[str] = mapped_column(String(24))
    digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShipmentCheck(Base):
    """按发运单追加现场复核与实际装卸证据。"""
    __tablename__ = "shipment_check"
    __table_args__ = (
        UniqueConstraint("shipment_id", "revision", name="uq_shipment_check_revision"),
        CheckConstraint("revision > 0 AND action IN ('verify','load','unload')", name="ck_shipment_check_action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipment.id"))
    revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(12))
    actor: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    digest: Mapped[str] = mapped_column(String(64))
    observed: Mapped[list | None] = mapped_column(JSON)
    transport_ref: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(500))
