"""Reservations, holds and rebuild runs (R00.2 F05/F06).

Two-level model:
    ReservationGroup       one demand line's allocation attempt (generation)
    ReservationAllocation  1..N per group, each pinned to one balance key

Reuse: the "rebuilt from open records" semantics and FEFO→FIFO ordering come
from Q7 `api/wms/services/reservations.py` (MIT, commit d0b1cbe). The clamping
`max(0, reserved - qty)` release and the "zero then rebuild" implementation are
explicitly NOT adopted (see ADJ-1 in wms-reuse-decisions.md).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base

GROUP_STATES = ("open", "partially_fulfilled", "fulfilled", "released", "expired")
ACTIVE_GROUP_STATES = ("open", "partially_fulfilled")
ALLOCATION_STATES = ("open", "fulfilled", "released")
HOLD_SCOPES = ("location", "identity", "hu", "batch")


class ReservationGroup(Base):
    """One allocation attempt for one demand line.

    Active-period uniqueness is enforced by a partial unique index
    (``uq_reservation_active_line``) so a cancelled attempt stays for history
    while a re-allocation gets ``generation + 1`` (F05).
    """

    __tablename__ = "reservation_group"
    __table_args__ = (
        UniqueConstraint(
            "source_type", "source_id", "source_line", "generation",
            name="uq_reservation_generation",
        ),
        Index(
            "uq_reservation_active_line",
            "source_type", "source_id", "source_line",
            unique=True,
            postgresql_where=text("state IN ('open','partially_fulfilled')"),
        ),
        CheckConstraint("generation >= 1", name="ck_reservation_generation"),
        CheckConstraint("total_qty > 0", name="ck_reservation_total_qty"),
        # INV-18: a group always balances. A partial allocation is a persisted
        # shortfall, never a transient attribute (P0004.1.1 §一).
        CheckConstraint(
            "allocated_qty >= 0 AND shortfall_qty >= 0 "
            "AND total_qty = allocated_qty + shortfall_qty",
            name="ck_reservation_quantities",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(64))
    source_line: Mapped[str] = mapped_column(String(32))
    generation: Mapped[int] = mapped_column(Integer, default=1)
    total_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Sum of the allocations actually held (persisted, not derived on the fly).
    allocated_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    #: Demand that could not be allocated. Persisted so the caller never has to
    #: read a transient attribute off the ORM object.
    shortfall_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="open", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    allocations: Mapped[list[ReservationAllocation]] = relationship(
        back_populates="group", order_by="ReservationAllocation.id"
    )


class ReservationAllocation(Base):
    """One concrete slice of a group, pinned to a single balance key."""

    __tablename__ = "reservation_allocation"
    __table_args__ = (
        UniqueConstraint(
            "group_id", "location_id", "identity_id", name="uq_allocation_balance_key"
        ),
        CheckConstraint("qty > 0", name="ck_allocation_qty"),
        CheckConstraint("fulfilled_qty >= 0", name="ck_allocation_fulfilled"),
        Index("ix_allocation_balance", "location_id", "identity_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("reservation_group.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    fulfilled_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    state: Mapped[str] = mapped_column(String(24), default="open", index=True)

    group: Mapped[ReservationGroup] = relationship(back_populates="allocations")

    @property
    def remaining(self) -> Decimal:
        return self.qty - self.fulfilled_qty


class ReservationCommand(Base):
    """Idempotency record for one reservation state change (F05)."""

    __tablename__ = "reservation_command"
    __table_args__ = (UniqueConstraint("command_ref", name="uq_reservation_command_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    group_id: Mapped[int] = mapped_column(ForeignKey("reservation_group.id"), index=True)
    allocation_id: Mapped[int | None] = mapped_column(
        ForeignKey("reservation_allocation.id")
    )
    result: Mapped[str] = mapped_column(String(32), default="ok")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StockHold(Base):
    """An independent freeze fact: why, by whom, for how long, on what scope."""

    __tablename__ = "stock_hold"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_hold_qty"),
        CheckConstraint(
            "scope IN ('location','identity','hu','batch')", name="ck_hold_scope"
        ),
        Index("ix_hold_scope", "scope", "scope_ref"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))
    scope_ref: Mapped[str] = mapped_column(String(64))
    #: Filled when the hold can be pinned to a balance key (preferred).
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"), index=True)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    #: Business intent: how much this hold asks to freeze.
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: Materialised truth: sum of the allocation rows (kept in step, verified).
    allocated_qty: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), default=Decimal(0)
    )
    uom: Mapped[str] = mapped_column(String(16))
    #: Set when this freeze belongs to a count scope (P0004.2-F E-2): a plan
    #: releases only the holds it created, never "every freeze at this location".
    count_scope_id: Mapped[int | None] = mapped_column(
        ForeignKey("count_scope.id"), index=True
    )
    reason_code: Mapped[str] = mapped_column(String(64))
    responsible: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StockHoldAllocation(Base):
    """The exact slice of a hold taken from one (location, identity) balance.

    Domain rule (P0004.1.1-R01.2 §1):
      * a hold's freeze is *materialised* here, never re-derived per read;
      * ``qty > 0`` and one row per balance key per hold;
      * quantities are never summed across different UOMs.
    """

    __tablename__ = "stock_hold_allocation"
    __table_args__ = (
        UniqueConstraint(
            "hold_id", "location_id", "identity_id", name="uq_hold_allocation_key"
        ),
        CheckConstraint("qty > 0", name="ck_hold_allocation_qty"),
        Index("ix_hold_allocation_balance", "location_id", "identity_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    hold_id: Mapped[int] = mapped_column(ForeignKey("stock_hold.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReservationRebuildRun(Base):
    """Evidence of one rebuild run, including aborted ones (F06)."""

    __tablename__ = "reservation_rebuild_run"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_rebuild_run_id"),
        CheckConstraint("mode IN ('dry_run','apply')", name="ck_rebuild_mode"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36))
    mode: Mapped[str] = mapped_column(String(16))
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse.id"))
    keys_checked: Mapped[int] = mapped_column(Integer, default=0)
    keys_changed: Mapped[int] = mapped_column(Integer, default=0)
    mismatch_count: Mapped[int] = mapped_column(Integer, default=0)
    threshold: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[str] = mapped_column(String(24), default="ok")
    aborted_reason: Mapped[str | None] = mapped_column(String(200))
    authorized_by: Mapped[str | None] = mapped_column(String(64))
    approve_count: Mapped[int | None] = mapped_column(Integer)
    #: Digest of the mismatch snapshot a human reviewed.
    snapshot_digest: Mapped[str | None] = mapped_column(String(64), index=True)
    #: The dry-run this apply was authorised against (§二 approval binding).
    approved_run_id: Mapped[str | None] = mapped_column(String(36))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
