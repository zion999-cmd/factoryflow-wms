"""Cycle counting: plan → task → result → variance → approval → adjustment (E).

The separation this module encodes is the whole point of the package:

  `count_result`     what the counter actually saw (never touches a balance)
  `count_variance`   the book-vs-counted difference, computed from a snapshot
  `count_adjustment` the *approved instruction* to move stock
  ledger             what moved, produced only by `post()`

A count result is evidence; a variance is a conclusion; an adjustment is a
decision; a ledger row is a fact. They are five different rows because merging
any two of them is how recounts get "cleaned up" into silence.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base

PLAN_STATES = (
    "draft",
    "open",
    "counting",
    "reviewed",
    "approved",
    "posted",
    "closed",
    "cancelled",
)
PLAN_METHODS = ("full", "zone", "location", "identity", "product")
#: How the plan's range was selected (resolved by the server, never by the client list alone).
PLAN_SCOPES = ("warehouse", "zone", "locations", "product")
#: Which locations inside the range are due: all, the occupied ones (cycle), or a bounded
#: sample of the occupied ones (spot). The freeze stays whole-location in every policy.
PLAN_POLICIES = ("full", "cycle", "spot")
SCOPE_STATES = ("active", "released")
RESULT_STATES = ("counted", "superseded")
ITEM_STATES = ("pending", "counted")
VARIANCE_STATES = ("open", "reviewed", "approved", "rejected", "closed", "superseded")
ADJUSTMENT_STATES = ("approved", "posted", "cancelled")


class CountPlan(Base):
    __tablename__ = "count_plan"
    __table_args__ = (
        UniqueConstraint("plan_no", name="uq_count_plan_no"),
        CheckConstraint(
            "state IN ('" + "','".join(PLAN_STATES) + "')", name="ck_count_plan_state"
        ),
        CheckConstraint(
            "method IN ('" + "','".join(PLAN_METHODS) + "')", name="ck_count_plan_method"
        ),
        CheckConstraint(
            "scope_kind IN ('" + "','".join(PLAN_SCOPES) + "')", name="ck_count_plan_scope_kind"
        ),
        CheckConstraint(
            "policy IN ('" + "','".join(PLAN_POLICIES) + "')", name="ck_count_plan_policy"
        ),
        CheckConstraint("sample_size IS NULL OR sample_size > 0", name="ck_count_plan_sample_size"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_no: Mapped[str] = mapped_column(String(64), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zone.id"))
    #: How the range was selected: warehouse / zone / locations / product.
    scope_kind: Mapped[str] = mapped_column(String(16), default="locations")
    #: Which locations of the range are due: full / cycle (occupied only) / spot (sample).
    policy: Mapped[str] = mapped_column(String(16), default="full")
    product_id: Mapped[int | None] = mapped_column(ForeignKey("product.id"))
    sample_size: Mapped[int | None] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(16), default="location")
    state: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    #: Absolute quantity difference above which a recount is required.
    review_threshold: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), default=Decimal(0)
    )
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery_issue: Mapped[str | None] = mapped_column(String(240))
    #: Who the supervisor gave the counting task to (a real principal code), when, and by whom.
    assigned_to: Mapped[str | None] = mapped_column(String(64))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_by: Mapped[str | None] = mapped_column(String(64))
    #: When the assigned counter took the task over.
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    scopes: Mapped[list[CountScope]] = relationship(
        back_populates="plan", order_by="CountScope.id"
    )
    items: Mapped[list[CountItem]] = relationship(
        back_populates="plan", order_by="CountItem.id"
    )


class CountScope(Base):
    """One (location, identity) area under count, with its freeze.

    The partial unique index on `location_id` where `state='active'` is the
    concurrency guarantee (S-19): two sessions cannot open overlapping plans for
    one location, and the loser is refused by PostgreSQL rather than by a
    check-then-insert race.
    """

    __tablename__ = "count_scope"
    __table_args__ = (
        CheckConstraint(
            "state IN ('" + "','".join(SCOPE_STATES) + "')", name="ck_count_scope_state"
        ),
        Index(
            "uq_count_scope_active_location",
            "location_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("count_plan.id", ondelete="CASCADE"), index=True
    )
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    state: Mapped[str] = mapped_column(String(16), default="active", index=True)
    #: The freeze that makes the area safe to count (existing StockHold).
    hold_id: Mapped[int | None] = mapped_column(ForeignKey("stock_hold.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    plan: Mapped[CountPlan] = relationship(back_populates="scopes")


class CountItem(Base):
    """One expected item the server determined for the plan's range.

    A whole-location count expects every stock identity physically booked in the scope
    location, plus - for a location with no booked stock - a single explicit
    "empty location check" row (`identity_id IS NULL`). An empty balance is never taken
    as evidence that the location was counted: the check itself is an item, and pending
    items block a normal close.
    """

    __tablename__ = "count_item"
    __table_args__ = (
        CheckConstraint("state IN ('" + "','".join(ITEM_STATES) + "')",
                        name="ck_count_item_state"),
        Index("uq_count_item_identity", "plan_id", "location_id", "identity_id",
              unique=True, postgresql_where=text("identity_id IS NOT NULL")),
        Index("uq_count_item_empty", "plan_id", "location_id",
              unique=True, postgresql_where=text("identity_id IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("count_plan.id", ondelete="CASCADE"), index=True)
    scope_id: Mapped[int] = mapped_column(ForeignKey("count_scope.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("product.id"))
    uom: Mapped[str | None] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    plan: Mapped[CountPlan] = relationship(back_populates="items")


class CountResult(Base):
    """What the counter saw. Never changes a balance."""

    __tablename__ = "count_result"
    __table_args__ = (
        UniqueConstraint("command_ref", name="uq_count_result_cmd"),
        Index("uq_count_empty_effective", "plan_id", "location_id", unique=True,
              postgresql_where=text("identity_id is null and state='counted'")),
        CheckConstraint("counted_qty >= 0", name="ck_count_result_qty"),
        CheckConstraint("book_qty >= 0", name="ck_count_result_book"),
        CheckConstraint(
            "state IN ('" + "','".join(RESULT_STATES) + "')",
            name="ck_count_result_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("count_plan.id"), index=True)
    scope_id: Mapped[int] = mapped_column(ForeignKey("count_scope.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    #: NULL only for the "empty location check" item: there is no stock identity to name.
    identity_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_identity.id"))
    #: The book quantity captured at counting time — the snapshot a variance uses.
    book_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    counted_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str | None] = mapped_column(String(16))
    #: 1 = first count, 2 = recount. Recounts never overwrite the first pass.
    round: Mapped[int] = mapped_column(Integer, default=1)
    counted_by: Mapped[str] = mapped_column(String(64), default="system")
    evidence_ref: Mapped[str | None] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16), default="counted", index=True)
    command_ref: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CountVariance(Base):
    __tablename__ = "count_variance"
    __table_args__ = (
        UniqueConstraint("count_result_id", name="uq_count_variance_result"),
        CheckConstraint(
            "state IN ('" + "','".join(VARIANCE_STATES) + "')",
            name="ck_count_variance_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("count_plan.id"), index=True)
    count_result_id: Mapped[int] = mapped_column(
        ForeignKey("count_result.id"), index=True
    )
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    book_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    counted_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    #: counted − book. Positive = found more, negative = short.
    delta: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_evidence: Mapped[str | None] = mapped_column(String(200))
    approval_grant_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CountAdjustment(Base):
    """The approved instruction to move stock. Posting is a separate step."""

    __tablename__ = "count_adjustment"
    __table_args__ = (
        UniqueConstraint("variance_id", name="uq_count_adjustment_variance"),
        UniqueConstraint("command_ref", name="uq_count_adjustment_cmd"),
        CheckConstraint("qty_delta <> 0", name="ck_count_adjustment_delta"),
        CheckConstraint(
            "state IN ('" + "','".join(ADJUSTMENT_STATES) + "')",
            name="ck_count_adjustment_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("count_plan.id"), index=True)
    variance_id: Mapped[int] = mapped_column(ForeignKey("count_variance.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    qty_delta: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="approved", index=True)
    approval_grant_id: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str] = mapped_column(String(64))
    command_ref: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
