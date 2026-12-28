"""Warehouse tasks: the executor-neutral work layer (P0004.2-B §2).

Why a task model at all, and why these four tables:

  * A **task** is what the warehouse asks someone to do. It is deliberately
    independent of *who* does it — a person, a forklift, an AGV — because the
    Core must not know the difference (D0004, R01 §6.5).
  * The **document** says what should happen, the **task** says what a worker is
    doing about it, the **ledger** says what stock actually moved. Keeping these
    three apart is what lets a task be confirmed on the floor and posted by the
    system minutes later, or cancelled after confirmation but before posting.
  * `confirmed` and `posted` are **two different facts** (R01 §6.1, CAP-TASK-003):
    `confirmed_at` records the operator's statement, `posted_at` records the
    stock movement. Nothing may collapse them into one status.

`TaskExecution` and `TaskEvidence` exist so a dispute can be answered later:
who claimed it, who scanned what, on which device, and with what proof.

Executors are recorded as free-text `assigned_to` / `device`, not foreign keys to
a worker table: identity management is the deployment's business, not the Core's.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base

#: Task kinds implemented so far.
TASK_KINDS = ("putaway", "transfer", "pick", "count", "repack", "removal",
              "replenish", "relocation", "production", "vas")

#: `created → assigned → in_progress → confirmed → posted → closed`.
#: `cancelled` is reachable from every state except `posted`/`closed`: once stock
#: has moved, the fix is a reversing movement, never a cancellation.
TASK_STATES = (
    "created",
    "assigned",
    "in_progress",
    #: Work interrupted and waiting — no stock facts are implied.
    "paused",
    #: Something went wrong on the floor; verification is required before any
    #: arrival or completion may be claimed (P0004.2-C: a timeout proves nothing).
    "exception",
    "confirmed",
    #: Some lines are posted, others are not (S-04c).
    "partially_posted",
    "posted",
    "closed",
    #: Given up on, possibly after compensation; never a way to undo history.
    "abandoned",
    "cancelled",
)
TASK_CANCELLABLE = ("created", "assigned", "in_progress", "paused", "exception", "confirmed")
TASK_OPEN = (
    "created",
    "assigned",
    "in_progress",
    "paused",
    "exception",
    "confirmed",
    "partially_posted",
)

LINE_STATES = ("pending", "in_progress", "confirmed", "posted", "cancelled")

EXECUTION_KINDS = ("assign", "start", "confirm", "retry", "cancel", "post", "close")

SHORT_REASONS = ("missing", "damage", "quality", "inaccessible", "other", "unknown")

EVIDENCE_KINDS = ("scan", "weight", "photo", "manual")


class WarehouseTask(Base):
    """A unit of warehouse work. Executor-neutral by design."""

    __tablename__ = "warehouse_task"
    __table_args__ = (
        UniqueConstraint("task_no", name="uq_warehouse_task_no"),
        CheckConstraint(
            "state IN ('" + "','".join(TASK_STATES) + "')", name="ck_warehouse_task_state"
        ),
        CheckConstraint(
            "kind IN ('" + "','".join(TASK_KINDS) + "')", name="ck_warehouse_task_kind"
        ),
        Index("ix_warehouse_task_open", "warehouse_id", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_no: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="putaway", index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    state: Mapped[str] = mapped_column(String(16), default="created", index=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    #: What asked for this work: `receipt` / `receipt_line` / `manual` …
    source_type: Mapped[str | None] = mapped_column(String(32))
    source_id: Mapped[str | None] = mapped_column(String(64))
    #: Executor, whatever it is. Free text on purpose (D0004).
    assigned_to: Mapped[str | None] = mapped_column(String(64))
    device: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    #: Structured instruction for the task (e.g. repack target code/type/spec). The note
    #: stays human text: execution must never parse it (P0005.2 final review).
    params: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The operator's statement. Deliberately distinct from `posted_at`.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The stock movement. Only a posted task may be closed.
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(200))
    #: State the task was in when it was cancelled (evidence of what was undone).
    cancelled_from_state: Mapped[str | None] = mapped_column(String(16))

    lines: Mapped[list[TaskLine]] = relationship(
        back_populates="task", order_by="TaskLine.line_no"
    )


class TaskLine(Base):
    """One movement the task asks for: this stock, from here, to (suggested) there."""

    __tablename__ = "task_line"
    __table_args__ = (
        UniqueConstraint("task_id", "line_no", name="uq_task_line_no"),
        CheckConstraint("qty > 0", name="ck_task_line_qty"),
        CheckConstraint(
            "state IN ('" + "','".join(LINE_STATES) + "')", name="ck_task_line_state"
        ),
        CheckConstraint("confirmed_qty >= 0", name="ck_task_line_confirmed"),
        CheckConstraint("posted_qty >= 0", name="ck_task_line_posted"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("warehouse_task.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    identity_id: Mapped[int] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    from_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    #: What the system recommends. Never overwritten by what the operator did.
    suggested_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    #: What the operator actually used. May differ; that difference is the point.
    actual_to_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    state: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    confirmed_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    posted_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    #: The receiving demand this putaway satisfies, when there is one.
    putaway_demand_id: Mapped[int | None] = mapped_column(
        ForeignKey("putaway_demand.id"), index=True
    )
    #: The transfer demand this movement satisfies, when there is one.
    transfer_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("transfer_line.id"), index=True
    )
    #: The outbound allocation (business plan) this pick line fulfils.
    outbound_allocation_id: Mapped[int | None] = mapped_column(
        ForeignKey("outbound_allocation.id"), index=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    task: Mapped[WarehouseTask] = relationship(back_populates="lines")


class TaskExecution(Base):
    """Append-only record of what happened to a line (assign/start/confirm/…)."""

    __tablename__ = "task_execution"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('" + "','".join(EXECUTION_KINDS) + "')",
            name="ck_task_execution_kind",
        ),
        CheckConstraint(
            "short_reason IS NULL OR (kind='confirm' AND short_reason IN ('"
            + "','".join(SHORT_REASONS) + "'))", name="ck_task_execution_short_reason"),
        Index("ix_task_execution_line", "task_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    short_reason: Mapped[str | None] = mapped_column(String(24))
    task_line_id: Mapped[int] = mapped_column(
        ForeignKey("task_line.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    device: Mapped[str | None] = mapped_column(String(64))
    qty: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    from_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    to_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    note: Mapped[str | None] = mapped_column(String(500))
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TaskEvidence(Base):
    """Proof attached to an execution: a scan, a weight, a photo pointer."""

    __tablename__ = "task_evidence"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('" + "','".join(EVIDENCE_KINDS) + "')", name="ck_task_evidence_kind"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[int] = mapped_column(
        ForeignKey("task_execution.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    #: The scanned code / weight / URI. Free text: proof formats are site data.
    value: Mapped[str] = mapped_column(String(200))
    actor: Mapped[str | None] = mapped_column(String(64))
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
