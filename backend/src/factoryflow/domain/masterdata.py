"""Master data: site/zone/location structure, owner, uom, lot, serial, packaging.

Derived from Q7 Simple WMS (MIT, commit d0b1cbe) `api/wms/models/structure.py`
and `api/wms/models/product.py`, adapted to the FactoryFlow identity model
(D0007) and the R05 stack/nesting separation.

Reuse classification is recorded in `docs/research/wms-reuse-provenance.md`.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    text,
    JSON,
    Boolean,
    CheckConstraint,
    Date,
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

#: Zone kinds from the vendor-neutral vocabulary (Q7 `Zone.kind` superset).
ZONE_KINDS = (
    "bulk",
    "pickface",
    "packing",
    "staging",
    "in_transit",
    "overflow",
    "line_side",
    "returns",
)

#: Kinds that may never be promised to an order (Q7 `HELD_ZONE_KINDS`).
NON_PROMISABLE_ZONE_KINDS = frozenset(
    {"packing", "staging", "in_transit", "line_side", "returns"}
)

LOCATION_TYPES = (
    "shelf",
    "rack",
    "floor",
    "dock",
    "staging",
    "line_side",
    "in_transit",
    "quarantine",
    "scrap",
)

QUALITY_STATUSES = ("AVAILABLE", "QUARANTINE", "BLOCKED", "SCRAPPED")

#: Physical forms a location may declare, plus the functional kinds the receiving, shipping and
#: transfer paths validate against. This is the *one* authority every write path uses
#: (create/update/Designer/import): a value outside this set is refused instead of silently
#: becoming a bulk location.
LOCATION_KINDS = (
    "bulk",
    "pickface",
    "shelf",
    "rack",
    "floor",
    "dock",
    "staging",
    "line_side",
    "in_transit",
    "quarantine",
    "scrap",
)


class Site(Base):
    __tablename__ = "site"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Zone(Base):
    """A storage area. ``kind`` drives the ``promisable`` default (ADJ-7/F03)."""

    __tablename__ = "zone"
    __table_args__ = (UniqueConstraint("warehouse_id", "code", name="uq_zone_warehouse_code"),)
    #: Bumped by the guarded configuration write; a stale editor is refused (P0007 review §1).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(32), default="bulk")
    # --- P0005.4 space data
    x_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    y_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    z_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    #: Optional polygon (list of [x, y] metres) for floor blocks / areas.
    boundary: Mapped[list | None] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Explicit override of the kind-derived default. NULL = use the default.
    promisable_override: Mapped[bool | None] = mapped_column(Boolean)
    override_reason: Mapped[str | None] = mapped_column(String(200))
    override_approved_by: Mapped[str | None] = mapped_column(String(64))

    @property
    def default_promisable(self) -> bool:
        return self.kind not in NON_PROMISABLE_ZONE_KINDS

    @property
    def promisable(self) -> bool:
        if self.promisable_override is not None:
            return self.promisable_override
        return self.default_promisable

    def assert_override_allowed(self, value: bool) -> None:
        """`in_transit` can never be promised (would double-commit in-flight stock)."""
        if value and self.kind == "in_transit":
            raise ValueError("in_transit zone must never be promisable")


class LocationType(Base):
    """Location type with its default allocatability and capacity template."""

    __tablename__ = "location_type"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    #: Mirrors the historical `Location.kind` vocabulary.
    kind: Mapped[str] = mapped_column(String(32), default="shelf")
    allocatable: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class Owner(Base):
    __tablename__ = "owner"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Uom(Base):
    __tablename__ = "uom"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    decimals_allowed: Mapped[bool] = mapped_column(Boolean, default=False)

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class UomConversion(Base):
    """`1 from_uom = factor to_uom`. Must be exact; approximate chains are refused."""

    __tablename__ = "uom_conversion"
    __table_args__ = (
        UniqueConstraint("from_uom", "to_uom", name="uq_uom_conversion_pair"),
        CheckConstraint("factor > 0", name="ck_uom_conversion_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    from_uom: Mapped[str] = mapped_column(String(16), index=True)
    to_uom: Mapped[str] = mapped_column(String(16), index=True)
    factor: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    #: False = the pair is not an exact integer/terminating conversion
    exact: Mapped[bool] = mapped_column(Boolean, default=True)

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class PackagingSpec(Base):
    """How many base units one logistic unit carries (Q7 ProductBarcode.qty_per)."""

    __tablename__ = "packaging_spec"
    __table_args__ = (UniqueConstraint("product_id", "code", name="uq_packaging_product_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    qty_per: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    #: Packaging's own weight (carton, outer box) - part of a loaded HU's gross weight.
    tare_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class Lot(Base):
    """Batch master (Q7 `Batch`): expiry/manufactured/supplier lot + hold status."""

    __tablename__ = "lot"
    __table_args__ = (UniqueConstraint("product_id", "code", name="uq_lot_product_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    expiry_date: Mapped[date | None] = mapped_column(Date, index=True)
    manufactured_on: Mapped[date | None] = mapped_column(Date)
    supplier_lot: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(64))
    #: Batch-level block; quality *per identity* is authoritative (D0007/ADJ-2).
    batch_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class Serial(Base):
    """Serial number master (InvenTree `StockItem.serial` + conditional uniqueness)."""

    __tablename__ = "serial"
    __table_args__ = (
        UniqueConstraint("product_id", "serial_no", name="uq_serial_product_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    serial_no: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    #: Retire without deleting: history keeps its reference (P0005.2).
    active: Mapped[bool] = mapped_column(Boolean, default=True)

class StorageStack(Base):
    """Physical stacking of HUs in one location (R05) — unrelated to HU nesting."""

    __tablename__ = "storage_stack"
    __table_args__ = (
        UniqueConstraint("location_id", "code", name="uq_stack_location_code"),
        CheckConstraint("max_layers >= 1", name="ck_stack_layers"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    max_layers: Mapped[int] = mapped_column(Integer, default=2)
    max_total_weight: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    #: Which HU types may stand in this stack; empty/NULL = no extra restriction.
    allowed_hu_types: Mapped[list | None] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class StackPosition(Base):
    __tablename__ = "stack_position"
    __table_args__ = (
        UniqueConstraint("stack_id", "layer_no", "position_no", name="uq_stack_position"),
        CheckConstraint("layer_no >= 1", name="ck_stack_position_layer"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stack_id: Mapped[int] = mapped_column(ForeignKey("storage_stack.id"), index=True)
    layer_no: Mapped[int] = mapped_column(Integer)
    position_no: Mapped[int] = mapped_column(Integer, default=1)
    weight_limit: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    occupied_by_hu_id: Mapped[int | None] = mapped_column(
        ForeignKey("handling_unit.id"), index=True
    )
    #: DIRECT / BLOCKED_BY_ABOVE / BLOCKED_BY_FRONT / SHUTTLE_REQUIRED
    accessibility: Mapped[str] = mapped_column(String(24), default="DIRECT")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Aisle(Base):
    """An aisle inside a zone: the physical corridor racks stand in (P0005.3 §3.1)."""

    __tablename__ = "aisle"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_aisle_warehouse_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Rack(Base):
    """A rack inside an aisle; levels are counted from the floor (P0005.3 §3.1)."""

    __tablename__ = "rack"
    __table_args__ = (
        UniqueConstraint("aisle_id", "code", name="uq_rack_aisle_code"),
        CheckConstraint("levels IS NULL OR levels >= 1", name="ck_rack_levels"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    aisle_id: Mapped[int] = mapped_column(ForeignKey("aisle.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120), default="")
    levels: Mapped[int | None] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class LocationRestriction(Base):
    """What a location refuses even when the numbers fit (product / category / HU type)."""

    __tablename__ = "location_restriction"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('product','product_category','hu_type','owner')",
            name="ck_location_restriction_kind",
        ),
        UniqueConstraint("location_id", "kind", "ref_code",
                         name="uq_location_restriction"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    ref_code: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Workstation(Base):
    """A place where work happens, decoupled from where stock is stored (CAP-RES-003)."""

    __tablename__ = "workstation"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('receiving','putaway','picking','packing','staging','shipping')",
            name="ck_workstation_kind",
        ),
        UniqueConstraint("warehouse_id", "code", name="uq_workstation_warehouse_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(24))
    x_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    y_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class WorkstationLocation(Base):
    """Optional mapping: which physical locations a workstation works on."""

    __tablename__ = "workstation_location"

    workstation_id: Mapped[int] = mapped_column(
        ForeignKey("workstation.id"), primary_key=True, index=True
    )
    location_id: Mapped[int] = mapped_column(
        ForeignKey("location.id"), primary_key=True, index=True
    )


class WarehouseLayout(Base):
    """A version of a warehouse's layout; coordinates belong to a version (P0005.4)."""

    __tablename__ = "warehouse_layout"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "version", name="uq_layout_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LocationDistance(Base):
    """A distance between two resources, with the *kind* of distance stated."""

    __tablename__ = "location_distance"
    __table_args__ = (
        CheckConstraint("distance_kind IN ('geometric','travel','unknown')",
                        name="ck_distance_kind"),
        CheckConstraint("distance_m >= 0", name="ck_distance_non_negative"),
        UniqueConstraint("warehouse_id", "from_kind", "from_ref", "to_kind", "to_ref",
                         name="uq_distance_pair"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    from_kind: Mapped[str] = mapped_column(String(16))
    from_ref: Mapped[str] = mapped_column(String(64))
    to_kind: Mapped[str] = mapped_column(String(16))
    to_ref: Mapped[str] = mapped_column(String(64))
    distance_m: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    distance_kind: Mapped[str] = mapped_column(String(16), default="unknown")
    source: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AbcClass(Base):
    """ABC class of a product over a period, from real history, with manual override."""

    __tablename__ = "abc_class"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "owner_id", "product_id", "period_start",
                         "period_end", "basis", name="uq_abc_scope_period"),
        CheckConstraint("basis IN ('shipped_qty','pick_frequency')", name="ck_abc_basis"),
        CheckConstraint("auto_class IN ('A','B','C','UNCLASSIFIED')",
                        name="ck_abc_auto_class"),
        CheckConstraint(
            "manual_class IS NULL OR manual_class IN ('A','B','C','UNCLASSIFIED')",
            name="ck_abc_manual_class",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    period_start: Mapped[datetime] = mapped_column(Date)
    period_end: Mapped[datetime] = mapped_column(Date)
    basis: Mapped[str] = mapped_column(String(24))
    params: Mapped[dict | None] = mapped_column(JSON)
    metric_value: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    share: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    cumulative_share: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    auto_class: Mapped[str] = mapped_column(String(16))
    manual_class: Mapped[str | None] = mapped_column(String(16))
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StrategyConfig(Base):
    """A versioned, disable-able policy configuration (never an authority on stock)."""

    __tablename__ = "strategy_config"
    __table_args__ = (
        UniqueConstraint("code", "warehouse_id", "owner_id",
                         name="uq_strategy_config_scope"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), index=True)
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse.id"))
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"))
    params: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReplenishmentRule(Base):
    """Where a pickface is topped up from, and to which level (P0005.4 §3.4)."""

    __tablename__ = "replenishment_rule"
    __table_args__ = (
        CheckConstraint("target_level > min_level", name="ck_rule_levels"),
        CheckConstraint("min_level >= 0 AND safety_stock >= 0",
                        name="ck_rule_non_negative"),
        UniqueConstraint("warehouse_id", "owner_id", "product_id", "to_location_id",
                         name="uq_replenishment_rule"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    from_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    to_location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), index=True)
    min_level: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    target_level: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    safety_stock: Mapped[Decimal] = mapped_column(Numeric(20, 4), default=0)
    batch_qty: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Wave(Base):
    """A group of outbound orders picked together; never an inventory authority."""

    __tablename__ = "wave"
    __table_args__ = (
        CheckConstraint(
            "state IN ('draft','planned','released','picking','completed','cancelled')",
            name="ck_wave_state",
        ),
        UniqueConstraint("warehouse_id", "wave_no", name="uq_wave_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    wave_no: Mapped[str] = mapped_column(String(64))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    state: Mapped[str] = mapped_column(String(16), default="draft")
    params: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WaveOrder(Base):
    """Wave membership with history: a removed order keeps its row, with `removed_at`."""

    __tablename__ = "wave_order"
    __table_args__ = (
        Index("uq_wave_order_live", "order_id", unique=True,
              postgresql_where=text("removed_at IS NULL")),
    )

    wave_id: Mapped[int] = mapped_column(ForeignKey("wave.id"), primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("outbound_order.id"),
                                          primary_key=True, index=True)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StrategyRun(Base):
    """A recorded policy run: parameters, result summary and source."""

    __tablename__ = "strategy_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"))
    params: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(32), default="manual")
    actor: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class QualityTransition(Base):
    """An auditable quality-status conversion (P0005.5 §3.5)."""

    __tablename__ = "quality_transition"

    inspection: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("product.id"), index=True)
    from_identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"),
                                                  index=True)
    to_identity_id: Mapped[int] = mapped_column(ForeignKey("inventory_identity.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    qty: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    uom: Mapped[str] = mapped_column(String(16))
    source_type: Mapped[str | None] = mapped_column(String(32))
    source_id: Mapped[str | None] = mapped_column(String(64))
    approval_id: Mapped[str | None] = mapped_column(String(64))
    command_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    reason: Mapped[str | None] = mapped_column(String(255))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PositionMismatch(Base):
    """A persisted physical-position discrepancy with its diagnosis and resolution."""

    __tablename__ = "position_mismatch"
    __table_args__ = (
        CheckConstraint(
            "state IN ('open','verified','resolved','rejected')",
            name="ck_position_mismatch_state",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"), index=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("owner.id"), index=True)
    hu_id: Mapped[int | None] = mapped_column(ForeignKey("handling_unit.id"))
    identity_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_identity.id"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse_task.id"))
    expected_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    observed_location_id: Mapped[int | None] = mapped_column(ForeignKey("location.id"))
    kind: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), default="open")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    diagnosis: Mapped[dict | None] = mapped_column(JSON)
    resolution: Mapped[dict | None] = mapped_column(JSON)
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
