"""Handling units, carriers and HU history.

Derived from Q7 Simple WMS (MIT, commit d0b1cbe) `api/wms/services/containers.py`
(`CAN_HOLD` matrix, `nest`/`unnest`, cycle detection, family move, content read
from the ledger) and `api/wms/models/documents.py:Container`.

Differences from Q7 (recorded in wms-reuse-provenance.md):
  * `hu_id` is a FK, not a free-text container code;
  * `hu_relation` records split/merge/repack/load/unload history (Q7 has only
    the current `parent_id`);
  * no authoritative `hu_content` table — content is derived from `stock_ledger`.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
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

#: Which HU type may contain which (Q7 `CAN_HOLD`, extended with IBC/cage).
CAN_HOLD: dict[str, tuple[str, ...]] = {
    "pallet": ("carton", "tote", "cage", "bin"),
    "cage": ("carton", "tote", "bin"),
    "ibc": (),
    "drum": (),
    "bin": (),
    "tote": (),
    "carton": (),
}

HU_STATUSES = ("empty", "loading", "sealed", "stored", "in_transit", "retired")

#: Relation kinds written to `hu_relation`.
HU_RELATION_KINDS = ("nest", "unnest", "split", "merge", "repack", "load", "unload")


class HandlingUnit(Base):
    __tablename__ = "handling_unit"
    __table_args__ = (
        UniqueConstraint("code", name="uq_hu_code"),
        CheckConstraint("parent_hu_id IS DISTINCT FROM id", name="ck_hu_no_self_parent"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), index=True)
    sscc: Mapped[str | None] = mapped_column(String(18), unique=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    hu_type: Mapped[str] = mapped_column(String(16), default="pallet", index=True)
    #: Master-data reference (P0005.2); the legacy text above is kept for traceability.
    hu_type_code: Mapped[str | None] = mapped_column(String(32), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"), index=True)
    parent_hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="empty", index=True)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    # --- P0005.3 physical facts --------------------------------------------
    tare_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    net_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    #: Digest of the content this measurement belongs to; a mismatch means it is stale.
    net_weight_digest: Mapped[str | None] = mapped_column(String(64))
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    carrier_id: Mapped[int | None] = mapped_column(ForeignKey("carrier.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    parent: Mapped[HandlingUnit | None] = relationship(
        remote_side=[id], back_populates="children"
    )
    children: Mapped[list[HandlingUnit]] = relationship(
        back_populates="parent", order_by="HandlingUnit.code"
    )


class HuRelation(Base):
    """Append-only HU history (split/merge/repack/load/unload/nest/unnest)."""

    __tablename__ = "hu_relation"
    __table_args__ = (Index("ix_hu_relation_pair", "from_hu_id", "to_hu_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    from_hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    to_hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"), index=True)
    identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_identity.id"), index=True
    )
    qty: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    uom: Mapped[str | None] = mapped_column(String(16))
    command_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    reason: Mapped[str | None] = mapped_column(String(255))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HuType(Base):
    """Master data for a物流单元 type: capacity, nesting and the mixing rule.

    The mixing policy is deliberately exclusive and explicit - there is no "cross owner"
    mode, because mixing owners on one pallet is a data-integrity defect, not a policy.
    """

    __tablename__ = "hu_type"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    mixing_policy: Mapped[str] = mapped_column(String(24), default="SINGLE_IDENTITY")
    max_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    capacity_l: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    #: The container itself: tare weight and outer dimensions (P0005.3 §3.2).
    tare_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    #: How much load this container can carry *on top of itself* (stacking).
    max_bearing_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    can_hold: Mapped[list | None] = mapped_column(JSON)
    allowed_carrier_types: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    #: Bumped by the guarded configuration write (P0007 review §1).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Carrier(Base):
    """A physical appliance (pallet body, cage, IBC rack), reusable across HUs."""

    __tablename__ = "carrier"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    carrier_type: Mapped[str] = mapped_column(String(16), default="pallet")
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    #: One carrier carries at most one top-level HU at a time.
    #: Equipment model (e.g. EPAL-1200x800); standard product data, not customer-specific.
    model: Mapped[str | None] = mapped_column(String(64))
    #: The appliance's own weight (a pallet, an IBC frame) - part of a load's gross weight.
    tare_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    #: What this appliance may carry: total gross, contained volume, and load on top.
    max_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    max_capacity_l: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    max_bearing_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    #: available -> occupied -> available (reusable); retired ends the lifecycle.
    carrier_status: Mapped[str] = mapped_column(String(16), default="available")
    current_hu_id: Mapped[int | None] = mapped_column(
        ForeignKey("handling_unit.id"), unique=True
    )
