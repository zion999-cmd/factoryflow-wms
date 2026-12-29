"""Only designs and run evidence. No replicated inventory quantities."""

from datetime import datetime
from sqlalchemy import (
    DateTime,
    String,
    ForeignKey,
    UniqueConstraint,
    Index,
    CheckConstraint,
    func,
    LargeBinary,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from factoryflow.db import Base


class ReportRevision(Base):
    __tablename__ = "report_revision"
    __table_args__ = (
        UniqueConstraint(
            "warehouse_id",
            "owner_id",
            "topic",
            "author",
            "title",
            "version",
            name="uq_report_edition",
        ),
        CheckConstraint("version>0 AND days BETWEEN 1 AND 3660"),
        Index("ix_report_library", "warehouse_id", "owner_id", "topic", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    author: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(80))
    version: Mapped[int]
    days: Mapped[int]
    shared: Mapped[bool]
    archived: Mapped[bool]
    design: Mapped[dict] = mapped_column(JSONB)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReportRun(Base):
    __tablename__ = "report_run"
    __table_args__ = (
        UniqueConstraint("schedule_id", "ticket", name="uq_report_run_ticket"),
        CheckConstraint("format in ('csv','xlsx')"),
        Index("ix_report_run_by_actor", "revision_id", "actor", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("report_revision.id"))
    schedule_id: Mapped[int | None] = mapped_column(ForeignKey("duty_schedule.id"))
    ticket: Mapped[int | None]
    actor: Mapped[str] = mapped_column(String(64))
    worker: Mapped[str | None] = mapped_column(String(64))
    format: Mapped[str] = mapped_column(String(4))
    evidence: Mapped[dict] = mapped_column(JSONB)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
