"""Exact attribution only. Domain rows retain all business values."""

from datetime import datetime
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column
from factoryflow.db import Base


class BusinessOrigin(Base):
    __tablename__ = "business_origin"
    __table_args__ = (Index("ix_business_origin_command", "command_id"),)

    source: Mapped[str] = mapped_column(String(48), primary_key=True)
    row_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(16))
    delegated_by: Mapped[str | None] = mapped_column(String(64))
    capability_id: Mapped[str] = mapped_column(String(32))
    command_id: Mapped[int | None] = mapped_column(ForeignKey("api_command.id"))
    operation: Mapped[str | None] = mapped_column(String(64))
    roles: Mapped[list[str]] = mapped_column(ARRAY(Text))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
