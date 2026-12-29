"""Versioned statement rules, immutable imported evidence and independent decisions."""

from datetime import datetime
from sqlalchemy import (
    String,
    ForeignKey,
    DateTime,
    Text,
    CheckConstraint,
    UniqueConstraint,
    Index,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import mapped_column, Mapped
from factoryflow.db import Base
from factoryflow.domain.partner import Partner


class Stamped:
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class StatementRule(Stamped, Base):
    __tablename__ = "statement_rule"
    __table_args__ = (
        UniqueConstraint(
            "warehouse_id",
            "owner_id",
            "side",
            "partner_id",
            "title",
            "version",
            name="uq_statement_version",
        ),
        CheckConstraint("side in ('customer','supplier') AND version>0"),
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    partner_id: Mapped[int] = mapped_column(ForeignKey(Partner.id))
    side: Mapped[str] = mapped_column(String(12))
    title: Mapped[str] = mapped_column(String(80))
    version: Mapped[int]
    policy: Mapped[dict] = mapped_column(JSONB)
    party: Mapped[dict] = mapped_column(JSONB)


class StatementBatch(Stamped, Base):
    __tablename__ = "statement_batch"
    __table_args__ = (
        UniqueConstraint("rule_id", "digest", name="uq_statement_digest"),
        Index("ix_statement_batches", "rule_id", "at"),
    )
    rule_id: Mapped[int] = mapped_column(ForeignKey("statement_rule.id"))
    filename: Mapped[str] = mapped_column(String(120))
    digest: Mapped[str] = mapped_column(String(64))
    original: Mapped[str] = mapped_column(Text, deferred=True)
    evidence: Mapped[dict] = mapped_column(JSONB, deferred=True)
    summary: Mapped[dict] = mapped_column(JSONB)


class StatementReview(Stamped, Base):
    __tablename__ = "statement_review"
    __table_args__ = (
        UniqueConstraint("batch_id", name="uq_statement_review"),
        CheckConstraint("decision in ('confirmed','disputed')"),
    )
    batch_id: Mapped[int] = mapped_column(ForeignKey("statement_batch.id"))
    decision: Mapped[str] = mapped_column(String(16))
    opinion: Mapped[str] = mapped_column(String(512))
