"""Business partners: suppliers, customers and carriers as one addressable party
(P0007 foundation rules §3, partner design).

A partner is *not* an owner. Ownership decides who may hold stock; a partner is the other side
of a warehouse transaction (a supplier who delivers, a customer who receives, a carrier who
moves). One enterprise code per party, a fixed set of roles, and an explicit per-owner
authorisation: a partner with no owner link is a shared record that only enterprise
configuration may manage, never something a single-site account can browse.

The existing `supplier_ref` / `customer_ref` columns on documents stay exactly as they are. An
explicit P0009 binding lives separately, with the original partner facts on the order.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from factoryflow.db import Base

#: The roles a partner can play. Fixed by the program: a role decides which document design may
#: reference the party, so it is not a free-text label.
PARTNER_ROLES = ("SUPPLIER", "CUSTOMER", "CARRIER")


class Partner(Base):
    __tablename__ = "partner"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: Enterprise-wide: one code identifies one party across the deployment.
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)
    #: Bumped on every change; a write must present the version it saw.
    version: Mapped[int] = mapped_column(Integer, default=1)
    classification: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PartnerRole(Base):
    __tablename__ = "partner_role"
    __table_args__ = (UniqueConstraint("partner_id", "role", name="uq_partner_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(
        ForeignKey("partner.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))


class PartnerOwner(Base):
    """Which owner may use this partner.

    Non-empty by rule: a partner without an owner link is either enterprise-shared (managed by
    configuration) or not usable by a normal business account at all.
    """

    __tablename__ = "partner_owner"
    __table_args__ = (
        UniqueConstraint("partner_id", "owner_id", name="uq_partner_owner"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(
        ForeignKey("partner.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    active: Mapped[bool] = mapped_column(default=True)
