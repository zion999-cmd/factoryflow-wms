"""Core domain models with vendor-neutral identifiers.

The stock ledger is append-only: a database trigger (created in the initial
migration) blocks UPDATE and DELETE. StockBalance is a materialised view that
is always rebuildable from StockLedger alone. A PostingCommand records one
idempotent business operation and may be linked by many ledger rows.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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


class Warehouse(Base):
    __tablename__ = "warehouse"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Location(Base):
    __tablename__ = "location"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_location_warehouse_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    # vendor-neutral kind: bulk / pickface / dock / line_side
    kind: Mapped[str] = mapped_column(String(32), default="bulk")

    warehouse: Mapped[Warehouse] = relationship()


class Product(Base):
    __tablename__ = "product"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    uom: Mapped[str] = mapped_column(String(16), default="EA")
    batch_tracked: Mapped[bool] = mapped_column(Boolean, default=False)


class PostingCommand(Base):
    """Idempotency record for one business operation.

    ``command_ref`` is the caller's unique operation key; ``payload_hash`` is a
    canonical hash of the request content. Replaying the same (ref, hash) is a
    no-op; the same ref with a different hash is a conflict.
    """

    __tablename__ = "posting_command"

    id: Mapped[int] = mapped_column(primary_key=True)
    command_ref: Mapped[str] = mapped_column(String(64), unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StockLedger(Base):
    """Every movement. Append-only: a DB trigger blocks UPDATE and DELETE."""

    __tablename__ = "stock_ledger"
    __table_args__ = (
        Index("ix_stock_ledger_key", "location_id", "product_id", "batch"),
        Index("ix_stock_ledger_product_at", "product_id", "at"),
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
    # receipt / putaway / move / pick / ship / adjust / count / transfer_in /
    # transfer_out / production_issue / production_receipt
    movement_type: Mapped[str] = mapped_column(String(32))
    # vendor-neutral references (no RCS/MES/ERP field names leak into core)
    task_ref: Mapped[str | None] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    note: Mapped[str | None] = mapped_column(String(500))

    command: Mapped[PostingCommand | None] = relationship()


class StockBalance(Base):
    """Materialised on-hand per location, product and batch. Rebuilt from the ledger."""

    __tablename__ = "stock_balance"
    __table_args__ = (
        UniqueConstraint(
            "location_id",
            "product_id",
            "batch",
            name="uq_stock_balance_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_stock_balance_product", "product_id", "warehouse_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"))
    batch: Mapped[str | None] = mapped_column(String(64))
    on_hand: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    reserved: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
