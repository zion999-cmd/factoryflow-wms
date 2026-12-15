"""单据下达审批，不签发或消费高风险操作令牌。"""
from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class ReviewRule(Base):
    __tablename__ = "review_rule"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "kind", name="uq_review_rule_scope"),
        CheckConstraint("version > 0", name="ck_review_rule_version"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    kind: Mapped[str] = mapped_column(String(24))
    version: Mapped[int]
    conditions: Mapped[dict] = mapped_column(JSON)
    role_ids: Mapped[list] = mapped_column(JSON)


class DocumentReview(Base):
    __tablename__ = "document_review"
    __table_args__ = (
        UniqueConstraint("kind", "document_id", "revision", name="uq_doc_review_revision"),
        Index("ix_doc_review_inbox", "warehouse_id", "owner_id", "state", "role_id"),
        CheckConstraint("revision > 0 AND step > 0", name="ck_doc_review_revision"),
        CheckConstraint("state IN ('pending','approved','rejected','withdrawn','invalidated','executed')",
                        name="ck_doc_review_state"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))
    kind: Mapped[str] = mapped_column(String(24))
    document_id: Mapped[int]
    document_no: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int]
    creator: Mapped[str] = mapped_column(String(64))
    applicant: Mapped[str] = mapped_column(String(64))
    rule_version: Mapped[int]
    snapshot: Mapped[dict] = mapped_column(JSON)
    digest: Mapped[str] = mapped_column(String(64))
    role_ids: Mapped[list] = mapped_column(JSON)
    step: Mapped[int]
    role_id: Mapped[int | None] = mapped_column(ForeignKey("app_role.id"))
    state: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewAction(Base):
    __tablename__ = "review_action"
    __table_args__ = (Index("ix_review_action_actor", "actor", "action"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("document_review.id"), index=True)
    step: Mapped[int]
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
