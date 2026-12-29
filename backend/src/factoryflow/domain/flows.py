"""企业编排只绑定原审批和收货需求，不保存库存数量余额或批准凭证。"""

from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from factoryflow.db import Base


class FlowRevision(Base):
    __tablename__ = "flow_revision"
    __table_args__ = (
        UniqueConstraint("topic", "version", name="uq_flow_revision"),
        CheckConstraint(
            "version>0 and state in ('draft','published','retired')",
            name="ck_flow_revision",
        ),
        Index("ix_flow_publication", "topic", "state", "version"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    topic: Mapped[str] = mapped_column(String(24))
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(12))
    graph: Mapped[dict] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))
    basis: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(255))
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FlowRun(Base):
    __tablename__ = "flow_run"
    __table_args__ = (
        CheckConstraint(
            "(approval_id IS NULL) <> (demand_id IS NULL)", name="ck_flow_source"
        ),
        CheckConstraint("position >= 0 and version > 0", name="ck_flow_cursor"),
        Index("ix_flow_run_revision", "revision_id", "state"),
        Index("ix_flow_run_inbox", "warehouse_id", "owner_id", "state"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("flow_revision.id"))
    approval_id: Mapped[int | None] = mapped_column(
        ForeignKey("approval_request.id"), unique=True
    )
    demand_id: Mapped[int | None] = mapped_column(
        ForeignKey("putaway_demand.id"), unique=True
    )
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"))
    facts: Mapped[dict] = mapped_column(JSON)
    path: Mapped[list] = mapped_column(JSON)
    position: Mapped[int]
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    since: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FlowEvent(Base):
    __tablename__ = "flow_event"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_flow_event"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("flow_run.id"))
    seq: Mapped[int]
    node: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
