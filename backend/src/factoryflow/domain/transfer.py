"""Internal movement: transfer documents and in-transit protection (P0004.2-C).

Three ideas this module encodes, all of them from the approved design rather
than invented here:

**A transfer document asks for a movement; a task performs it.**
`TransferOrder`/`TransferLine` say "these 30 units should go from A to B".
`WarehouseTask`/`TaskLine` say "someone is doing it". Keeping them apart lets a
transfer be created, re-planned or cancelled without touching the work layer.

**In-transit protection is a record, not a balance bucket** — for movements
*inside* one warehouse (domain-model §6.4). The stock stays on the source
location and `TaskTransit(PENDING, quantity_source=FREE)` makes `allocatable`
drop, so nobody can promise the same units twice while they are being carried.
Cross-warehouse transfers are the other case: the custody changes, so the stock
is posted into a real `in_transit` bucket and **no** protection is applied —
that would count it twice (ADJ-4).

**`quantity_source` is mandatory and decides the arithmetic.**
`FREE` adds `protected_free`; `RESERVED` does not, because the units are already
deducted through `reserved`. Getting this wrong produces the classic defect where
100 on hand, 40 reserved and a 40-unit move leaves `allocatable = 20` instead of
60 — the same stock deducted twice.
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
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base

TRANSFER_KINDS = ("internal", "replenish", "cross_warehouse")
TRANSFER_STATES = ("draft", "open", "in_progress", "completed", "cancelled")
TRANSFER_LINE_STATES = ("open", "in_progress", "completed", "cancelled")

#: How the moved stock is protected while it is being carried (§6.4, ADJ-4).
#:
#: ``FREE``       free stock → adds ``protected_free`` (blocks new allocation)
#: ``RESERVED``   already-reserved stock → ``reserved`` moves with it, no extra
#: ``IN_TRANSIT`` cross-warehouse: stock has been posted into the in_transit
#:                bucket, so the source balance is already zero — never protected
TRANSIT_SOURCES = ("FREE", "RESERVED", "IN_TRANSIT")

TRANSIT_STATES = (
    "PENDING",
    "CONFIRMED_ARRIVAL",
    "RETURNED",
    "LOST",
    "CANCELLED",
    #: A human decided the units are gone and the loss was posted out of stock.
    "LOST_WRITTEN_OFF",
    #: The units were found again after a suspected loss; the movement continues.
    "RECOVERED",
    #: The remainder will not arrive and was accepted as a shortage.
    "SHORT",
)


class TransferOrder(Base):
    """The demand: move this stock from here to there."""

    __tablename__ = "transfer_order"
    __table_args__ = (
        UniqueConstraint("order_no", name="uq_transfer_order_no"),
        CheckConstraint(
            "kind IN ('" + "','".join(TRANSFER_KINDS) + "')", name="ck_transfer_order_kind"
        ),
        CheckConstraint(
            "state IN ('" + "','".join(TRANSFER_STATES) + "')",
            name="ck_transfer_order_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    #: Only set for `cross_warehouse`: at that point the custody changes and the
    #: stock must be visible in an `in_transit` bucket.
    to_warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse.id"))
    kind: Mapped[str] = mapped_column(String(24), default="internal", index=True)
    state: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    reason: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[TransferLine]] = relationship(
        back_populates="order", order_by="TransferLine.line_no"
    )


class TransferLine(Base):
    __tablename__ = "transfer_line"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_transfer_line_no"),
        CheckConstraint("qty > 0", name="ck_transfer_line_qty"),
        CheckConstraint(
            "state IN ('" + "','".join(TRANSFER_LINE_STATES) + "')",
            name="ck_transfer_line_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("transfer_order.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    from_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    to_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    state: Mapped[str] = mapped_column(String(16), default="open")

    order: Mapped[TransferOrder] = relationship(back_populates="lines")


class TaskTransit(Base):
    """One unit of "committed but not yet arrived" displacement (§6.4).

    Created when the task starts, closed when the movement is proven: arrival
    confirms it, cancellation returns it, and a loss needs a human decision plus
    a stock hold — never a timeout.
    """

    __tablename__ = "task_transit"
    __table_args__ = (
        # One protection record per (line, identity, source). A line may carry
        # reserved and free stock at the same time; keying by source keeps the
        # two deductions distinct and prevents protecting the same units twice.
        UniqueConstraint(
            "task_line_id",
            "identity_id",
            "quantity_source",
            name="uq_task_transit_line_identity_source",
        ),
        CheckConstraint("qty > 0", name="ck_task_transit_qty"),
        CheckConstraint(
            "quantity_source IN ('" + "','".join(TRANSIT_SOURCES) + "')",
            name="ck_task_transit_source",
        ),
        CheckConstraint(
            "state IN ('" + "','".join(TRANSIT_STATES) + "')",
            name="ck_task_transit_state",
        ),
        Index("ix_task_transit_source", "from_location_id", "identity_id", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_line_id: Mapped[int] = mapped_column(
        ForeignKey("task_line.id", ondelete="CASCADE"), index=True
    )
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    quantity_source: Mapped[str] = mapped_column(String(16))
    from_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    to_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    from_hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    to_hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    state: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Free-form pointer to the proof (scan, device feedback, photo id).
    evidence_ref: Mapped[str | None] = mapped_column(String(200))
    #: Why it ended the way it did — required for RETURNED / LOST / CANCELLED.
    close_reason: Mapped[str | None] = mapped_column(String(200))


class TransferVariance(Base):
    """What was expected at the destination versus what actually arrived.

    A partial arrival is a fact, not an error: the units that arrived are received, the
    shortage is recorded here with its business reason, and the remainder stays on the
    road until somebody accepts it as short or it arrives. Recording the gap is what makes
    "the order is closed but 3 units never came" an auditable statement instead of an
    arithmetic surprise.
    """

    __tablename__ = "transfer_variance"
    __table_args__ = (
        CheckConstraint("kind IN ('short_arrival','over_arrival')",
                        name="ck_transfer_variance_kind"),
        CheckConstraint("state IN ('open','accepted','closed')",
                        name="ck_transfer_variance_state"),
        Index("ix_transfer_variance_order", "order_id"),
        Index("ix_transfer_variance_state", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("transfer_order.id"), index=True
    )
    transfer_line_id: Mapped[int] = mapped_column(
        ForeignKey("transfer_line.id"), index=True
    )
    task_id: Mapped[int] = mapped_column(ForeignKey("warehouse_task.id"), index=True)
    task_line_id: Mapped[int] = mapped_column(ForeignKey("task_line.id"), index=True)
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    kind: Mapped[str] = mapped_column(String(24), default="short_arrival")
    expected_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    arrived_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    short_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="open", index=True)
    reason: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(500))
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
