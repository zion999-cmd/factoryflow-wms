"""Core domain models with vendor-neutral identifiers.

The stock ledger is append-only: a database trigger (created in the initial
migration) blocks UPDATE and DELETE. StockBalance is a materialised view that
is always rebuildable from StockLedger alone. A PostingCommand records one
idempotent business operation and may be linked by many ledger rows.

P0004.1 (D0007) adds ``InventoryIdentity``: the 7-attribute immutable identity,
with the balance keyed by ``(location_id, identity_id)``. Legacy columns
(``product_id``/``batch``/``uom``) stay on ledger and balance as denormalised
mirrors during the M1–M4 transition and are removed in M5.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Integer,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base
from factoryflow.domain.masterdata import QUALITY_STATUSES


class Warehouse(Base):
    __tablename__ = "warehouse"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("site.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    #: Retire without deleting: history keeps its reference (P0005.2).
    #: Local layout origin and orientation for this building (P0005.4).
    origin_x_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    origin_y_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    rotation_deg: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class Location(Base):
    __tablename__ = "location"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_location_warehouse_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    # vendor-neutral kind: bulk / pickface / dock / line_side / staging / ...
    kind: Mapped[str] = mapped_column(String(32), default="bulk")
    # --- P0004.1 additions -------------------------------------------------
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zone.id"), index=True)
    location_type_id: Mapped[int | None] = mapped_column(
        ForeignKey("location_type.id"), index=True
    )
    barcode: Mapped[str | None] = mapped_column(String(128), unique=True)
    #: ground / step / forklift (Q7 `Location.access`)
    access: Mapped[str] = mapped_column(String(16), default="ground")
    #: mixed / single_sku / single_batch (Q7 `Location.mixing`)
    mixing: Mapped[str] = mapped_column(String(16), default="mixed")
    capacity: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    capacity_uom: Mapped[str | None] = mapped_column(String(16))
    max_weight: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    pick_sequence: Mapped[int] = mapped_column(Numeric(20, 0), default=0)
    #: Single-cell override for candidates; NULL = inherit from zone/type.
    allocatable_override: Mapped[bool | None] = mapped_column(Boolean)
    #: Bumped by the guarded configuration write (P0007 review §1).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # --- P0005.3 physical storage -----------------------------------------
    aisle_id: Mapped[int | None] = mapped_column(ForeignKey("aisle.id"), index=True)
    rack_id: Mapped[int | None] = mapped_column(ForeignKey("rack.id"), index=True)
    level_no: Mapped[int | None] = mapped_column(Integer)
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    max_volume_l: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    #: fixed / random / mixed - who may choose this location (P0005.3 §3.3).
    storage_mode: Mapped[str] = mapped_column(String(16), default="mixed")
    # --- P0005.4 space data (coordinates are additions, not a second location ledger)
    x_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    y_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    z_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    warehouse: Mapped[Warehouse] = relationship()
    zone = relationship("Zone")


class Product(Base):
    __tablename__ = "product"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    uom: Mapped[str] = mapped_column(String(16), default="EA")
    batch_tracked: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Physical facts per base unit; NULL means "unknown", never zero (P0005.3 §3.2).
    unit_net_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    #: Real master data used by product-category restrictions (P0005.3 rework).
    category: Mapped[str | None] = mapped_column(String(64), index=True)
    #: `single_piece` / `quantity` — how a serial-controlled product is handled (P0005.5).
    serial_policy: Mapped[str | None] = mapped_column(String(24))
    #: Every receipt of this product must land in inspection (P0005.5 checkpoint A).
    inspection_required: Mapped[bool] = mapped_column(Boolean, default=False)
    unit_volume_l: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    #: Bumped by the guarded configuration write (P0007 review §1).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # --- P0004.1 additions -------------------------------------------------
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"), index=True)
    decimals_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    serial_controlled: Mapped[bool] = mapped_column(Boolean, default=False)
    preferred_zone: Mapped[str | None] = mapped_column(String(32))
    pickface_min: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    pickface_max: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


#: Alias kept for callers that imported the historical name.
TrackingPolicy = Product


class PostingCommand(Base):
    """Idempotency record for one business operation."""

    __tablename__ = "posting_command"

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(64), unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    #: The command this one reverses, when it is a compensation (P0005.5 B, CAP-AUD-004).
    compensates_command_id: Mapped[int | None] = mapped_column(
        ForeignKey("posting_command.id"), index=True
    )
    #: The approval this command executed, when it needed one (CAP-INV-001 审批关联).
    approval_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class InventoryIdentity(Base):
    """The immutable 7-attribute stock identity (D0007).

    Any change (quality status, HU attribution, merge/split) is performed as a
    *conserving posting pair* ``-q @old / +q @new`` at the same location — never
    as an UPDATE of this row.
    """

    __tablename__ = "inventory_identity"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "product_id",
            "uom",
            "lot_id",
            "serial_id",
            "quality_status",
            "hu_id",
            name="uq_inventory_identity_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "quality_status IN ('" + "','".join(QUALITY_STATUSES) + "')",
            name="ck_identity_quality_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    uom: Mapped[str] = mapped_column(String(16))
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lot.id"), index=True)
    serial_id: Mapped[int | None] = mapped_column(ForeignKey("serial.id"), index=True)
    quality_status: Mapped[str] = mapped_column(String(16), default="AVAILABLE")
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    product = relationship("Product")
    lot = relationship("Lot")
    hu = relationship("HandlingUnit")


class StockLedger(Base):
    """Every movement. Append-only: a DB trigger blocks UPDATE and DELETE."""

    __tablename__ = "stock_ledger"
    __table_args__ = (
        Index("ix_stock_ledger_key", "location_id", "product_id", "batch"),
        Index("ix_stock_ledger_product_at", "product_id", "at"),
        Index("ix_stock_ledger_identity", "identity_id"),
        Index("ix_stock_ledger_hu", "hu_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    command_id: Mapped[int | None] = mapped_column(
        ForeignKey("posting_command.id"), index=True
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    batch: Mapped[str | None] = mapped_column(String(64))
    # signed: positive into this location, negative out of it
    qty_change: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    movement_type: Mapped[str] = mapped_column(String(32))
    task_ref: Mapped[str | None] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    note: Mapped[str | None] = mapped_column(String(500))
    # --- P0004.1 additions -------------------------------------------------
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"), index=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    command: Mapped[PostingCommand | None] = relationship()
    identity = relationship("InventoryIdentity")


class StockBalance(Base):
    """Materialised on-hand per (location, identity). Rebuilt from the ledger."""

    __tablename__ = "stock_balance"
    __table_args__ = (
        # The legacy (location, product, batch) uniqueness was replaced by
        # (location, identity) in P0004.1: two identities of the same product and
        # batch may legitimately coexist (different owner or quality status).
        # The legacy columns remain as denormalised mirrors until M5.
        UniqueConstraint(
            "location_id", "identity_id", name="uq_stock_balance_identity"
        ),
        Index("ix_stock_balance_legacy", "location_id", "product_id", "batch"),
        Index("ix_stock_balance_product", "product_id", "warehouse_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    batch: Mapped[str | None] = mapped_column(String(64))
    on_hand: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    reserved: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    held: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )

    identity = relationship("InventoryIdentity")
