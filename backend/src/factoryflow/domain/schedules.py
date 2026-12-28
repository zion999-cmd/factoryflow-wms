"""Schedule policy and actual attempts. No parallel inventory or task state."""

from datetime import datetime
from sqlalchemy import (
    DateTime,
    String,
    ForeignKey,
    UniqueConstraint,
    Index,
    func,
    text,
    CheckConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from factoryflow.db import Base


class Schedule(Base):
    __tablename__ = "duty_schedule"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "kind", "source_id"),
        Index(
            "ix_duty_due",
            "worker_id",
            "due_at",
            "id",
            postgresql_where=text("state IN ('active','retry')"),
        ),
        CheckConstraint("version>0"),
        CheckConstraint("source_id>0"),
        CheckConstraint("failures>=0"),
        CheckConstraint("state IN ('active','paused','retry','attention')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    kind: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[int]
    worker_id: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    issuer_id: Mapped[int] = mapped_column(ForeignKey("app_principal.id"))
    settings: Mapped[dict] = mapped_column(JSONB)
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int]


class Record(Base):
    __tablename__ = "duty_record"
    __table_args__ = (
        UniqueConstraint("schedule_id", "version"),
        CheckConstraint("version>0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_id: Mapped[int] = mapped_column(ForeignKey("duty_schedule.id"))
    version: Mapped[int]
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    actor: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(24))
    evidence: Mapped[dict] = mapped_column(JSONB)
