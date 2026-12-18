"""库存异常管理事实。数量保护来自原冻结，核销来自原逆向单。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class StockIncident(Base):
    __tablename__ = "stock_incident"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "reference", name="uq_incident_reference"),
        CheckConstraint("state IN ('open','investigated','restore','scrap','recovered','posted','disposed','closed','repack','repacked')"
                        " AND version > 0 AND qty > 0", name="ck_incident_state"),
        CheckConstraint("(state IN ('scrap','posted','disposed') AND scrap_no IS NOT NULL) OR "
                        "(state = 'closed') OR (state NOT IN ('scrap','posted','disposed') AND scrap_no IS NULL)",
                        name="ck_incident_scrap"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    hold_id: Mapped[int] = mapped_column(ForeignKey("stock_hold.id"), unique=True)
    reference: Mapped[str] = mapped_column(String(64))
    stage: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(32))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    facts: Mapped[dict] = mapped_column(JSON)
    reporter: Mapped[str] = mapped_column(String(64))
    responsible: Mapped[str] = mapped_column(String(64))
    scrap_no: Mapped[str | None] = mapped_column(String(64), unique=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("reverse_document.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentAction(Base):
    __tablename__ = "incident_action"
    __table_args__ = (UniqueConstraint("incident_id", "version", name="uq_incident_action"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("stock_incident.id"))
    version: Mapped[int]
    action: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(240))
    evidence: Mapped[str] = mapped_column(String(120))
    scrap_no: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentRepack(Base):
    __tablename__ = "incident_repack"
    incident_id: Mapped[int] = mapped_column(ForeignKey("stock_incident.id"), primary_key=True)
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    command_id: Mapped[int] = mapped_column(ForeignKey("posting_command.id"), unique=True)
    container: Mapped[str] = mapped_column(String(64))
