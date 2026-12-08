"""Warehouse Designer design metadata (P0006.2).

These tables hold *working material* - canvas drafts, DXF underlays, Excel batches - and are
deliberately disconnected from stock, capacity and availability. A draft is not a location, and
an underlay is not a measurement. Business reads never touch them.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.domain.models import Base

DRAFT_KINDS = ("rack_grid", "floor_area", "bulk_edit", "excel", "dxf")
DRAFT_STATUSES = ("draft", "applied", "discarded")


class DesignDraft(Base):
    """A saved design payload, with the command that applied it (when it was applied)."""

    __tablename__ = "design_draft"
    __table_args__ = (
        CheckConstraint("kind IN ('" + "','".join(DRAFT_KINDS) + "')",
                        name="ck_design_draft_kind"),
        CheckConstraint("status IN ('" + "','".join(DRAFT_STATUSES) + "')",
                        name="ck_design_draft_status"),
        Index("ix_design_draft_warehouse", "warehouse_id", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120), default="")
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    applied_command_ref: Mapped[str | None] = mapped_column(String(64))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DesignBackground(Base):
    """A DXF underlay reduced to normalised geometry and its calibration."""

    __tablename__ = "design_background"
    __table_args__ = (
        CheckConstraint("kind IN ('dxf')", name="ck_design_background_kind"),
        Index("ix_design_background_warehouse", "warehouse_id", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    name: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(16), default="dxf")
    payload: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
