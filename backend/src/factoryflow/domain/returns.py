"""Reverse logistics: customer returns, supplier returns, scrap (F).

Every object here is a **new document that references an old fact**. Nothing
rewrites history: a customer return points at the shipment line it came from, a
supplier return points at the receipt, a scrap points at an approval. Postings
are new ledger rows.

Returned goods land in quarantine by default — a customer returning goods is not
proof that they are sellable. Promotion to AVAILABLE is a separate, conserving
identity transition with its own audit trail.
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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factoryflow.db import Base

RETURN_STATES = ("draft", "open", "receiving", "received", "closed", "cancelled")
RETURN_LINE_STATES = ("open", "partially_received", "received", "closed", "cancelled")
RETURN_VARIANCE_KINDS = ("over_return", "damaged", "wrong_item")
REVERSE_KINDS = ("supplier_return", "scrap", "compensation")
REVERSE_STATES = ("draft", "approved", "posted", "rejected", "cancelled")


class ReturnOrder(Base):
    __tablename__ = "return_order"
    __table_args__ = (
        UniqueConstraint("order_no", name="uq_return_order_no"),
        CheckConstraint(
            "state IN ('" + "','".join(RETURN_STATES) + "')", name="ck_return_order_state"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), nullable=False)
    #: The shipment this return reverses. Never rewritten by the return.
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipment.id"), index=True)
    customer_ref: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[ReturnLine]] = relationship(
        back_populates="order", order_by="ReturnLine.line_no"
    )


class ReturnLine(Base):
    __tablename__ = "return_line"
    __table_args__ = (
        UniqueConstraint("order_id", "line_no", name="uq_return_line_no"),
        CheckConstraint("expected_qty > 0", name="ck_return_line_qty"),
        CheckConstraint("received_qty >= 0", name="ck_return_line_received"),
        CheckConstraint(
            "state IN ('" + "','".join(RETURN_LINE_STATES) + "')",
            name="ck_return_line_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("return_order.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), nullable=False)
    shipment_line_id: Mapped[int | None] = mapped_column(ForeignKey("shipment_line.id"))
    expected_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    received_qty: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=Decimal(0))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="open")

    order: Mapped[ReturnOrder] = relationship(back_populates="lines")


class ReturnReceipt(Base):
    __tablename__ = "return_receipt"
    __table_args__ = (UniqueConstraint("receipt_no", name="uq_return_receipt_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), index=True)
    return_order_id: Mapped[int] = mapped_column(ForeignKey("return_order.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    #: Where the goods were put down — normally a quarantine location.
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    state: Mapped[str] = mapped_column(String(16), default="received")
    #: Digest of the normalised receive request (F02): a replay must match it,
    #: otherwise the same receipt number is a different command.
    request_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReturnVariance(Base):
    """Damage / wrong item / over-return, recorded as evidence (no stock effect)."""

    __tablename__ = "return_variance"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_return_variance_qty"),
        CheckConstraint(
            "kind IN ('" + "','".join(RETURN_VARIANCE_KINDS) + "')",
            name="ck_return_variance_kind",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    return_receipt_id: Mapped[int] = mapped_column(
        ForeignKey("return_receipt.id"), index=True
    )
    return_line_id: Mapped[int] = mapped_column(ForeignKey("return_line.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    evidence_ref: Mapped[str | None] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReverseDocument(Base):
    """Supplier return / scrap / compensation: an outbound movement with a reason."""

    __tablename__ = "reverse_document"
    __table_args__ = (
        UniqueConstraint("doc_no", name="uq_reverse_document_no"),
        UniqueConstraint("command_ref", name="uq_reverse_document_cmd"),
        CheckConstraint(
            "kind IN ('" + "','".join(REVERSE_KINDS) + "')", name="ck_reverse_document_kind"
        ),
        CheckConstraint(
            "state IN ('" + "','".join(REVERSE_STATES) + "')",
            name="ck_reverse_document_state",
        ),
        CheckConstraint(
            "kind <> 'scrap' OR state IN ('draft','rejected','cancelled') "
            "OR approval_grant_id IS NOT NULL",
            name="ck_reverse_scrap_needs_grant",
        ),
        Index("ix_reverse_document_state", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    #: The original receipt this returns goods against (supplier returns).
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("receipt.id"))
    #: Free-form pointer to the original movement/command for traceability.
    source_ref: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    reason: Mapped[str | None] = mapped_column(String(200))
    approval_grant_id: Mapped[str | None] = mapped_column(String(64))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    command_ref: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list[ReverseLine]] = relationship(
        back_populates="document", order_by="ReverseLine.line_no"
    )


class ReverseLine(Base):
    __tablename__ = "reverse_line"
    __table_args__ = (
        UniqueConstraint("document_id", "line_no", name="uq_reverse_line_no"),
        CheckConstraint("qty > 0", name="ck_reverse_line_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("reverse_document.id", ondelete="CASCADE"), index=True
    )
    line_no: Mapped[int] = mapped_column(Integer)
    identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="draft")

    document: Mapped[ReverseDocument] = relationship(back_populates="lines")


class ReverseStep(Base):
    """不可变现场凭证。账面数量、质量和占用仍以原领域事实为准。"""
    __tablename__ = "reverse_step"
    __table_args__ = (
        CheckConstraint("(order_id is null) <> (document_id is null)", name="ck_reverse_step_parent"),
        CheckConstraint("qty is null or qty>0", name="ck_reverse_step_qty"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("return_order.id"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("reverse_document.id"), index=True)
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("return_receipt.id"))
    line_no: Mapped[int | None] = mapped_column(Integer)
    ledger_id: Mapped[int | None] = mapped_column(ForeignKey("stock_ledger.id"), index=True)
    allocation_id: Mapped[int | None] = mapped_column(ForeignKey("reservation_allocation.id"))
    quality_ref: Mapped[str | None] = mapped_column(String(64))
    block_id: Mapped[int | None] = mapped_column(ForeignKey("reverse_step.id"), unique=True)
    action: Mapped[str] = mapped_column(String(24))
    qty: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    actor: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[str] = mapped_column(String(200))
    command_ref: Mapped[str] = mapped_column(String(64), unique=True)
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
