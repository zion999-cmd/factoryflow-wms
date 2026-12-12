"""Standard master-data seed (P0004.2-A intake D-5).

Product-wide defaults, applied **idempotently**: existing rows are never updated
and never overwritten, so a deployed warehouse keeps its own configuration
(intake D-5: "不自行改写已部署仓库的业务配置").

Two existing vocabularies are seeded because the receiving code depends on them:

``location_type``  physical spot kinds — a dock to receive onto, a staging area,
                   storage, quality and scrap. ``kind`` mirrors the historical
                   ``location.kind`` column the receiving service validates.
``uom``            the recognised unit codes. The posting engine compares a line
                   UOM against ``product.uom`` and refuses mixed arithmetic
                   (``UomMismatch``); the seed supplies codes only, never
                   assignments, and no conversion factor is invented.

**Where the intake wording needed correcting (reported, not silently changed):**

D-5 asked to "增加 LINE_SIDE、RETURNS、IN_TRANSIT，并正确区分库位类型与库区种类".
In this data model those three are **zone kinds**, not location types:
``NON_PROMISABLE_ZONE_KINDS`` already contains ``line_side``, ``returns`` and
``in_transit`` (plus ``staging`` and ``packing``). Seeding them as
``location_type`` rows would blur exactly the distinction the instruction asks
to preserve — a line-side bin still has a physical *form* (shelf / pick face)
while its functional role comes from the zone it sits in. So:

  * ``LOCATION_TYPES`` covers physical forms only;
  * ``ZONE_KINDS`` publishes the functional vocabulary, cross-checked against
    ``NON_PROMISABLE_ZONE_KINDS`` so the two can never drift apart;
  * zones themselves are **not** seeded: a zone belongs to a warehouse, which is
    site data, not a product default.

Deliberately **not** seeded: warehouses, zones, locations, owners, products.
Inventing those would make `make seed` change a customer's master data.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from factoryflow.domain.masterdata import NON_PROMISABLE_ZONE_KINDS, LocationType, Uom


@dataclass(frozen=True, slots=True)
class _LocationTypeSeed:
    code: str
    name: str
    #: Mirrors `location.kind`; the inbound service accepts DOCK_KINDS for receipts.
    kind: str
    allocatable: bool


#: Physical spot kinds, ordered by their role in the material flow.
LOCATION_TYPES: tuple[_LocationTypeSeed, ...] = (
    _LocationTypeSeed("DOCK", "收货月台", "dock", False),
    _LocationTypeSeed("STAGE", "暂存/发货区", "staging", False),
    _LocationTypeSeed("SHELF", "货架库位", "shelf", True),
    _LocationTypeSeed("BULK", "整托/地堆区", "bulk", True),
    _LocationTypeSeed("PICKFACE", "拣选面", "pickface", True),
    _LocationTypeSeed("QUARANTINE", "待检/隔离区", "quarantine", False),
    _LocationTypeSeed("SCRAP", "报废区", "scrap", False),
)

#: Functional zone vocabulary (distinct from the physical `location_type` kind).
#: Published here so callers stop guessing; validated against the domain constant.
ZONE_KINDS: tuple[str, ...] = (
    "bulk",
    "pickface",
    "staging",
    "packing",
    "line_side",
    "returns",
    "in_transit",
)

#: Unit codes only. The posting engine never converts between them.
UOMS: tuple[tuple[str, str, bool], ...] = (
    ("EA", "件", False),
    ("KG", "千克", True),
    ("L", "升", True),
    ("M", "米", True),
    ("BOX", "箱", False),
    ("PLT", "托", False),
)

assert set(NON_PROMISABLE_ZONE_KINDS) <= set(ZONE_KINDS), (
    "ZONE_KINDS must contain every non-promisable zone kind"
)


def seed_location_types(session: Session) -> list[str]:
    """Insert missing location types. Returns the codes actually created."""
    created: list[str] = []
    for seed in LOCATION_TYPES:
        if session.scalar(select(LocationType).where(LocationType.code == seed.code)):
            continue
        session.add(
            LocationType(
                code=seed.code,
                name=seed.name,
                kind=seed.kind,
                allocatable=seed.allocatable,
            )
        )
        created.append(seed.code)
    session.flush()
    return created


def seed_uoms(session: Session) -> list[str]:
    """Insert missing unit codes. Never modifies an existing unit."""
    created: list[str] = []
    for code, name, decimals in UOMS:
        if session.scalar(select(Uom).where(Uom.code == code)):
            continue
        session.add(Uom(code=code, name=name, decimals_allowed=decimals))
        created.append(code)
    session.flush()
    return created


#: Initial catalogue of the two maintainable groups. Codes are stable; a customer renames or
#: disables them, and re-running the seed never overwrites an existing row (design §6.1).
PRODUCT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("RAW", "原材料"),
    ("PACKAGING", "包材"),
    ("SEMI_FINISHED", "半成品"),
    ("FINISHED", "成品"),
    ("SPARE_PART", "备品备件"),
    ("OTHER", "其他"),
)

REASONS: tuple[tuple[str, str, str], ...] = (
    ("RECEIPT_VARIANCE", "收货差异", "实收与预期不一致"),
    ("SHORT_PICK", "短拣", "拣货数量不足"),
    ("CANCEL", "取消", "业务取消"),
    ("COUNT_VARIANCE", "盘点差异", "实盘与账面不一致"),
    ("HOLD", "冻结", "库存保护"),
    ("RELEASE_HOLD", "解除冻结", "恢复可用"),
    ("DAMAGE", "损毁", "搬运或存放损毁"),
    ("LOSS", "损耗", "自然或不明损耗"),
    ("SCRAP", "报废", "经批准报废"),
    ("RETURN", "退货", "客户或供应商退货"),
    ("QUALITY_TRANSITION", "质量转换", "质量状态变更"),
    ("TASK_EXCEPTION", "任务异常", "作业无法按计划完成"),
)


def seed_definitions(session: Session) -> dict[str, list[str]]:
    """Insert the initial maintainable codes. Existing rows (and customer edits) are untouched."""
    from factoryflow.domain.definitions import DefinitionGroup, DefinitionItem
    from factoryflow.services import definition_service

    created: dict[str, list[str]] = {"product.category": [], "reason": []}
    for group in definition_service.GROUPS:
        if group.kind != "configurable":
            continue
        if session.scalar(select(DefinitionGroup).where(
                DefinitionGroup.code == group.code)) is None:
            session.add(DefinitionGroup(code=group.code, name=group.name, kind=group.kind,
                                        description=group.description))
            session.flush()
    for index, (code, name) in enumerate(PRODUCT_CATEGORIES, start=1):
        if session.scalar(select(DefinitionItem).where(
                DefinitionItem.group_code == "product.category",
                DefinitionItem.code == code)) is None:
            session.add(DefinitionItem(group_code="product.category", code=code, name=name,
                                       sort_order=index, active=True, version=1))
            created["product.category"].append(code)
    for index, (code, name, description) in enumerate(REASONS, start=1):
        if session.scalar(select(DefinitionItem).where(
                DefinitionItem.group_code == "reason",
                DefinitionItem.code == code)) is None:
            session.add(DefinitionItem(group_code="reason", code=code, name=name,
                                       description=description, sort_order=index,
                                       active=True, version=1))
            created["reason"].append(code)
    session.flush()
    return created


def seed_role_templates(session: Session) -> list[str]:
    """Create missing role templates. Never modifies an existing role."""
    from factoryflow.identity.permissions import seed_role_templates as _seed

    return _seed(session)


def seed_all(session: Session) -> dict[str, list[str]]:
    """Idempotent entry point used by `make seed` and by tests.

    Installation-level only: vocabulary, maintainable categories and the role templates a
    customer starts from. No warehouse, product, stock or account is invented here.
    """
    return {
        "location_types": seed_location_types(session),
        "uoms": seed_uoms(session),
        "role_templates": seed_role_templates(session),
        "definitions": seed_definitions(session),
    }
