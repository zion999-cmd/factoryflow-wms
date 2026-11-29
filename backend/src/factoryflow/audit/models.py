"""Business audit records (separate from operational logs).

Audit rows answer "who did what, to which entity, with what outcome". They are
NOT a replacement for ``StockLedger``: the ledger is the inventory source of
truth, the audit table records business actions around it.

Rows are append-only: a database trigger blocks UPDATE and DELETE.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base


class AuditEvent(Base):
    __tablename__ = "audit_event"
    __table_args__ = (
        Index("ix_audit_event_entity", "entity_type", "entity_id"),
        Index("ix_audit_event_correlation", "correlation_id"),
        Index("ix_audit_event_occurred_at", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    actor_type: Mapped[str] = mapped_column(String(32))  # user / service / system
    actor_id: Mapped[str] = mapped_column(String(64))

    action: Mapped[str] = mapped_column(String(64))

    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str] = mapped_column(String(64))

    correlation_id: Mapped[str | None] = mapped_column(String(64))

    outcome: Mapped[str] = mapped_column(String(16))  # success / failure / denied
    reason_code: Mapped[str | None] = mapped_column(String(64))

    #: already sanitized; never contains credentials or raw payloads
    sanitized_metadata: Mapped[dict] = mapped_column(JSONB, default=dict)
