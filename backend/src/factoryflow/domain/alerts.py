"""预警单独留痕，无库存写入关系。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class Rule(Base):
    __tablename__ = "alert_rule"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    kind: Mapped[str] = mapped_column(String(32))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("product.id"))
    threshold: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    severity: Mapped[str] = mapped_column(String(16))
    recipient: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    enabled: Mapped[bool]
    version: Mapped[int]


class Alert(Base):
    __tablename__ = "business_alert"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("alert_rule.id"))
    source: Mapped[str] = mapped_column(String(96))
    evidence: Mapped[dict] = mapped_column(JSON)
    assignee: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    state: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Event(Base):
    __tablename__ = "alert_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("alert_rule.id"))
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("business_alert.id"))
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(240))
    evidence: Mapped[dict] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
