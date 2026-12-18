"""工单物料需求。单据意图与实际备料、消耗、完工分开。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base


class ProductionOrder(Base):
    __tablename__ = "production_order"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "order_no", name="uq_production_reference"),
        CheckConstraint("state IN ('draft','released','cancelled','closed')", name="ck_production_state"),
        CheckConstraint("priority IN ('normal','urgent')", name="ck_production_priority"),
        CheckConstraint("custody IN ('wms','mes')", name="ck_production_custody"),
        CheckConstraint("version > 0", name="ck_production_version"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    order_no: Mapped[str] = mapped_column(String(64))
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    priority: Mapped[str] = mapped_column(String(12))
    custody: Mapped[str] = mapped_column(String(8))
    required_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(64))
    responsible: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    lines: Mapped[list["ProductionLine"]] = relationship(
        order_by="ProductionLine.line_no", back_populates="order", cascade="all, delete-orphan")


class ProductionLine(Base):
    __tablename__ = "production_line"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id", name="uq_production_product"),
        UniqueConstraint("order_id", "line_no", name="uq_production_line"),
        CheckConstraint("qty > 0 AND line_no > 0", name="ck_production_quantity"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("production_order.id"))
    line_no: Mapped[int]
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    order: Mapped[ProductionOrder] = relationship(back_populates="lines")


class ProductionEvent(Base):
    """一份备料任务的历次实作。issued_qty 是本次出账量，余额和流水仍由 Posting Core 管理。"""
    __tablename__ = "production_event"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "event_no", name="uq_production_event"),
        CheckConstraint("qty > 0 AND issued_qty >= 0 AND issued_qty <= qty", name="ck_production_event_qty"),
        CheckConstraint("action IN ('prepare','withdraw','deliver','handover','consume','return')",
                        name="ck_production_action"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    line_id: Mapped[int] = mapped_column(ForeignKey("production_line.id"), index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("reservation_group.id"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("warehouse_task.id"), index=True)
    action: Mapped[str] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    issued_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    event_no: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(200))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductionNotice(Base):
    """完工或制造退回通知。一份现场凭据只生成一张可分批实收的入库单。"""
    __tablename__ = "production_notice"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "reference", name="uq_production_notice"),
        CheckConstraint("(kind = 'finished' AND task_id IS NULL) OR "
                        "(kind IN ('unused','defect') AND task_id IS NOT NULL)", name="ck_production_notice_kind"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    order_id: Mapped[int] = mapped_column(ForeignKey("production_order.id"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse_task.id"), index=True)
    inbound_id: Mapped[int] = mapped_column(ForeignKey("inbound_order.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductionDisposition(Base):
    __tablename__ = "production_disposition"
    __table_args__ = (
        UniqueConstraint("order_id", "action", name="uq_production_disposition"),
        CheckConstraint("action IN ('stop','cancel','close') AND version > 0",
                        name="ck_production_disposition"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("production_order.id"))
    action: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(240))
    digest: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
