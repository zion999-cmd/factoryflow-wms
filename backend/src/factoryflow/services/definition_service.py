"""Definition catalog: one read surface for fixed vocabulary and customer categories
(P0007 foundation design §3, rules §1).

The design's rule is simple and load-bearing: **the program owns behaviour, the customer owns
labels**. Zone kinds, location kinds, mixing and access modes, quality states and HU mixing
policies switch validation and capacity logic, so they are published read-only from the domain
constants. Product categories and reason codes carry no behaviour, so they live in
`definition_item` and the customer maintains them with a stable code and an explicit version.

Nothing here invents a general rule engine: a group is registered in code (`GROUPS`), an item
is a row with a name, and a write is a checked row change with audit and a version guard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factoryflow.capabilities.business_reasons import USES
from factoryflow.domain.definitions import DefinitionGroup, DefinitionItem, DefinitionRevision
from factoryflow.services.equipment_service import POLICIES as HU_MIXING_POLICIES
from factoryflow.domain.masterdata import LOCATION_KINDS, QUALITY_STATUSES, ZONE_KINDS
from factoryflow.domain.models import Location
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.services import masterdata_service
from factoryflow.audit.security import audit_business

MAX_NAME = 120
MAX_DESCRIPTION = 400


@dataclass(frozen=True, slots=True)
class Item:
    code: str
    name: str
    description: str = ""
    sort_order: int = 0
    active: bool = True
    version: int = 1


@dataclass(frozen=True, slots=True)
class Group:
    """A namespace of codes.

    `fixed` groups are published from code; `configurable` groups are stored per customer.
    """

    code: str
    name: str
    kind: str
    description: str
    items: tuple[Item, ...] = field(default_factory=tuple)


def _fixed(code: str, name: str, description: str, pairs: tuple[tuple[str, str], ...]) -> Group:
    return Group(code=code, name=name, kind="fixed", description=description,
                 items=tuple(Item(code=item_code, name=item_name, sort_order=index)
                             for index, (item_code, item_name) in enumerate(pairs, start=1)))


#: The catalog. Adding a group here is a code change with a business reason — never a UI action.
GROUPS: tuple[Group, ...] = (
    _fixed(
        "zone.kind", "库区类型",
        "决定库区的功能角色；暂存、包装、在途、线边与退货区不可被订单承诺。",
        (
            ("bulk", "整托储存"), ("pickface", "拣选面"), ("packing", "包装区"),
            ("staging", "暂存区"), ("in_transit", "在途区"), ("overflow", "溢出区"),
            ("line_side", "线边区"), ("returns", "退货区"),
        ),
    ),
    _fixed(
        "location.kind", "库位类型（功能）",
        "库位的功能种类；收货只接受月台或暂存位，出货暂存必须落在非承诺区域。",
        tuple((kind, name) for kind, name in (
            ("shelf", "货架位"), ("rack", "货架"), ("floor", "地面位"), ("dock", "月台"),
            ("staging", "暂存位"), ("line_side", "线边位"), ("in_transit", "在途位"),
            ("quarantine", "待检位"), ("scrap", "报废位"), ("bulk", "地堆位"),
            ("pickface", "拣选面"),
        )),
    ),
    _fixed(
        "location.mixing", "库位混放规则",
        "同一库位允许存放的库存身份范围。",
        (("mixed", "允许混放"), ("single_sku", "单一物料"), ("single_batch", "单一批次")),
    ),
    _fixed(
        "location.access", "库位取货方式",
        "取货所需的作业方式，参与任务可达性判断。",
        (("ground", "地面取货"), ("step", "登高取货"), ("forklift", "叉车取货")),
    ),
    _fixed(
        "task.kind", "仓储作业类型", "按实际作业类型分派，现场确认和过账分别判定。",
        (("putaway", "上架"), ("transfer", "调拨"), ("pick", "拣货"), ("count", "盘点"),
         ("repack", "换装"), ("removal", "搬移"), ("replenish", "补货"),
         ("relocation", "移库"), ("production", "生产备料"), ("vas", "增值作业")),
    ),
    _fixed(
        "order.priority", "业务优先级", "适用于生产工单和出库单。紧急不改变库存资格、预占归属或审批要求。",
        (("normal", "普通"), ("urgent", "紧急")),
    ),
    _fixed(
        "quality.status", "库存质量状态",
        "库存当前的质量归属；与冻结（保护）是不同的事实。",
        (("AVAILABLE", "可用"), ("QUARANTINE", "待检"), ("BLOCKED", "质量冻结"),
         ("SCRAPPED", "报废")),
    ),
    _fixed(
        "hu.mixing_policy", "容器混装规则",
        "一个容器允许装入的库存身份范围；跨货主始终禁止。",
        (("SINGLE_IDENTITY", "单一库存身份"), ("SINGLE_PRODUCT", "单一物料"),
         ("MIXED_PRODUCT", "允许多种物料")),
    ),
    _fixed(
        "storage.mode", "库位存储模式",
        "固定库位绑定明确物料或分类，随机库位由系统推荐。",
        (("fixed", "固定库位"), ("random", "随机库位"), ("mixed", "混合模式")),
    ),
    Group(
        code="product.category", name="物料分类", kind="configurable",
        description="无固定业务行为的分类，可用于筛选与固定库位限制；不改变库存规则。",
    ),
    Group(
        code="reason", name="业务原因", kind="configurable",
        description="业务操作可选的原因代码；系统事件原因不可由用户维护。",
    ),
    Group("partner.category", "伙伴分类", "configurable",
          "为客户、供应商和承运商分组。业务资格仍由伙伴角色和货主关联决定。"),
    *(Group(code, name + "原因", "configurable",
            "仅供" + name + "归类。仍需按业务要求提供说明和现场证据。")
      for code, name, _ in USES.values()),
)

GROUP_BY_CODE = {group.code: group for group in GROUPS}
# Category retains its original import key. Fixed vocabulary is never importable.
DICTIONARIES = {
    ("category" if g.code == "product.category" else g.code): g.code
    for g in GROUPS if g.kind == "configurable"
}


def _assert_group(code: str) -> Group:
    group = GROUP_BY_CODE.get(code)
    if group is None:
        raise ValidationError(f"unknown definition group {code!r}",
                              details={"allowed": sorted(GROUP_BY_CODE)})
    return group


def _clean_name(value: Any, *, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"{field} is required")
    if len(text) > MAX_NAME:
        raise ValidationError(f"{field} must be at most {MAX_NAME} characters")
    return text


def _clean_description(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_DESCRIPTION:
        raise ValidationError(f"description must be at most {MAX_DESCRIPTION} characters")
    return text


def list_groups(session: Session) -> list[dict]:
    """Every group with how many items it currently offers."""
    stored = dict(session.execute(
        select(DefinitionItem.group_code, func.count()).group_by(DefinitionItem.group_code)
    ).all())
    out = []
    for group in GROUPS:
        count = len(group.items) if group.kind == "fixed" else stored.get(group.code, 0)
        out.append({"code": group.code, "name": group.name, "kind": group.kind,
                    "editable": group.kind == "configurable",
                    "description": group.description, "item_count": int(count)})
    return out


def _item_query(group_code: str, *, search: str | None, active: bool | None):
    stmt = select(DefinitionItem).where(DefinitionItem.group_code == group_code)
    if search:
        needle = f"%{search.strip()}%"
        stmt = stmt.where(DefinitionItem.code.ilike(needle) | DefinitionItem.name.ilike(needle))
    if active is not None:
        stmt = stmt.where(DefinitionItem.active.is_(active))
    return stmt


def list_items(session: Session, *, group: str, search: str | None = None,
               active: bool | None = None, offset: int = 0, limit: int = 50) -> dict:
    """Items of one group, paged. Fixed groups are filtered/paged in memory - they are code."""
    meta = _assert_group(group)
    if offset < 0 or limit < 1 or limit > 200:
        raise ValidationError("offset must be >= 0 and limit between 1 and 200")
    if meta.kind == "fixed":
        items = [item for item in meta.items
                 if (active is None or item.active is active)
                 and (not search or search.strip().lower() in
                      f"{item.code} {item.name}".lower())]
        rows = [_item_row(group, item, editable=False) for item in items]
        return {"group": group, "kind": meta.kind, "editable": False,
                "total": len(rows), "offset": offset, "limit": limit,
                "rows": rows[offset:offset + limit]}
    query = _item_query(group, search=search, active=active)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(query.order_by(DefinitionItem.sort_order, DefinitionItem.code)
                           .offset(offset).limit(limit))
    return {"group": group, "kind": meta.kind, "editable": True,
            "total": total, "offset": offset, "limit": limit,
            "rows": [_item_row(group, _as_item(row), editable=True) for row in rows]}


def _as_item(row: DefinitionItem) -> Item:
    return Item(code=row.code, name=row.name, description=row.description,
                sort_order=row.sort_order, active=row.active, version=row.version)


def _item_row(group: str, item: Item, *, editable: bool) -> dict:
    return {"group": group, "code": item.code, "name": item.name,
            "description": item.description, "sort_order": item.sort_order,
            "active": item.active, "version": item.version,
            "editable": editable, "source": "configurable" if editable else "system"}


def describe(session: Session, *, group: str, code: str) -> dict:
    meta = _assert_group(group)
    if meta.kind == "fixed":
        for item in meta.items:
            if item.code == code:
                return _item_row(group, item, editable=False)
        raise NotFoundError(f"unknown code {code!r} in group {group!r}")
    row = session.scalar(select(DefinitionItem).where(
        DefinitionItem.group_code == group, DefinitionItem.code == code))
    if row is None:
        raise NotFoundError(f"unknown code {code!r} in group {group!r}")
    return _item_row(group, _as_item(row), editable=True)


def _editable_group(session: Session, group: str) -> Group:
    meta = _assert_group(group)
    if meta.kind != "configurable":
        raise ValidationError(
            f"{group} is a system definition: its values are fixed by the application",
            details={"group": group, "reason": "fixed_group"})
    from factoryflow.services.locks import acquire_config_lock
    acquire_config_lock(session)
    if session.scalar(select(DefinitionGroup).where(DefinitionGroup.code == group)) is None:
        # Registered in code, materialised on first use so the group row carries its name.
        session.add(DefinitionGroup(code=group, name=meta.name, kind=meta.kind,
                                    description=meta.description))
        session.flush()
    return meta


def create_item(session: Session, *, group: str, code: str, name: str,
                description: str = "", sort_order: int = 0, actor: str) -> dict:
    _editable_group(session, group)
    code = str(code or "").strip()
    if not code or len(code) > 64:
        raise ValidationError("code is required and must be at most 64 characters")
    if not code.replace("_", "").replace("-", "").replace(".", "").isalnum():
        raise ValidationError("code may contain letters, digits, '_', '-' and '.'")
    if session.scalar(select(DefinitionItem).where(
            DefinitionItem.group_code == group, DefinitionItem.code == code)) is not None:
        raise ConflictError(f"code {code!r} already exists in group {group!r}")
    row = DefinitionItem(group_code=group, code=code,
                         name=_clean_name(name, field="name"),
                         description=_clean_description(description),
                         sort_order=int(sort_order or 0), active=True, version=1)
    session.add(row)
    try:
        session.flush()
    except IntegrityError as error:  # concurrent create of the same code
        raise ConflictError(f"code {code!r} already exists in group {group!r}") from error
    _remember(session, row, "create", actor)
    audit_business(session, action="definition.created", entity="definition_item",
                   entity_id=f"{group}:{code}", actor=actor,
                   metadata={"after": {"name": row.name, "active": True}})
    return _item_row(group, _as_item(row), editable=True)


def _item_for_update(session: Session, group: str, code: str,
                     expected_version: int | None) -> DefinitionItem:
    row = session.scalar(
        select(DefinitionItem)
        .where(DefinitionItem.group_code == group, DefinitionItem.code == code)
        .with_for_update().execution_options(populate_existing=True)
    )
    if row is None:
        raise NotFoundError(f"unknown code {code!r} in group {group!r}")
    if expected_version is not None and int(expected_version) != row.version:
        raise ConflictError(
            f"{group}:{code} has changed since version {expected_version}",
            details={"current_version": row.version})
    return row


def update_item(session: Session, *, group: str, code: str, expected_version: int,
                name: str | None = None, description: str | None = None,
                sort_order: int | None = None, actor: str) -> dict:
    _editable_group(session, group)
    row = _item_for_update(session, group, code, expected_version)
    before = {"name": row.name, "description": row.description,
              "sort_order": row.sort_order}
    if name is not None:
        row.name = _clean_name(name, field="name")
    if description is not None:
        row.description = _clean_description(description)
    if sort_order is not None:
        row.sort_order = int(sort_order)
    row.version += 1
    session.flush()
    _remember(session, row, "update", actor)
    audit_business(session, action="definition.updated", entity="definition_item",
                   entity_id=f"{group}:{code}", actor=actor,
                   metadata={"before": before,
                             "after": {"name": row.name, "description": row.description,
                                       "sort_order": row.sort_order}})
    return _item_row(group, _as_item(row), editable=True)


def set_active(session: Session, *, group: str, code: str, expected_version: int,
               active: bool, actor: str) -> dict:
    """Enable or disable a code. Disabling keeps history: it only stops new use."""
    _editable_group(session, group)
    row = _item_for_update(session, group, code, expected_version)
    if row.active is active:
        return _item_row(group, _as_item(row), editable=True)
    row.active = active
    row.version += 1
    session.flush()
    _remember(session, row, "enable" if active else "disable", actor)
    audit_business(session, action=f"definition.{(active and 'enabled') or 'disabled'}",
                   entity="definition_item", entity_id=f"{group}:{code}", actor=actor,
                   metadata={"before": {"active": not active}, "after": {"active": active}})
    return _item_row(group, _as_item(row), editable=True)


# --------------------------------------------------------------------------- code validation

def assert_code_usable(session: Session, *, group: str, code: str,
                       what: str | None = None) -> None:
    """Refuse a code that the catalog does not offer or that has been disabled.

    Business services call this when they accept a configurable code (a product category, a
    reason). Fixed vocabulary is validated by its own services against the domain constants;
    this helper is for the customer-maintained groups.
    """
    meta = _assert_group(group)
    label = what or group
    if meta.kind == "fixed":
        if not any(item.code == code for item in meta.items):
            raise ValidationError(f"unknown {label} {code!r}",
                                  details={"group": group, "reason": "unknown_code"})
        return
    row = session.scalar(select(DefinitionItem).where(
        DefinitionItem.group_code == group, DefinitionItem.code == code))
    if row is None:
        raise ValidationError(f"unknown {label} {code!r}",
                              details={"group": group, "reason": "unknown_code"})
    if not row.active:
        raise ValidationError(f"{label} {code!r} is disabled and cannot be used",
                              details={"group": group, "reason": "inactive_code"})


#: Fixed vocabularies the rest of the product validates against, exported so a caller does not
#: re-declare them (the design's "single authority" rule).
ZONE_KIND_CODES: tuple[str, ...] = ZONE_KINDS
LOCATION_KIND_CODES: tuple[str, ...] = tuple(item.code for item in GROUPS[1].items)
QUALITY_STATUS_CODES: tuple[str, ...] = QUALITY_STATUSES
HU_MIXING_CODES: tuple[str, ...] = HU_MIXING_POLICIES
MIXING_CODES: tuple[str, ...] = masterdata_service.MIXING_POLICIES
ACCESS_CODES: tuple[str, ...] = masterdata_service.ACCESS_MODES

#: One accepted set, owned by the domain module (rules §1.1).
LOCATION_KINDS_ACCEPTED: tuple[str, ...] = LOCATION_KINDS


def assert_location_kind(kind: str) -> str:
    """One validation for every write path that names a location kind."""
    value = str(kind or "").strip()
    if value not in LOCATION_KINDS_ACCEPTED:
        raise ValidationError(
            f"unknown location kind {value!r}",
            details={"allowed": list(LOCATION_KINDS_ACCEPTED)})
    return value


def _remember(session, item, operation, actor):
    session.add(DefinitionRevision(
        item_id=item.id, group_code=item.group_code, code=item.code,
        version=item.version, name=item.name, description=item.description,
        active=item.active, sort_order=item.sort_order, actor=actor, operation=operation,
    ))
    session.flush()


def evidence(session, *, scope, group, code, offset, limit):
    """Paged history plus present master-data references. No inferred historical bindings."""
    from factoryflow.domain.masterdata import LocationRestriction
    from factoryflow.domain.models import Product, Warehouse

    def page(stmt, order):
        count = session.scalar(select(func.count()).select_from(stmt.subquery()))
        return dict(total=count, rows=[dict(row) for row in session.execute(
            stmt.order_by(*order).offset(offset).limit(limit)
        ).mappings()])

    r = DefinitionRevision
    revisions = (select(r.version, r.operation, r.name, r.description, r.sort_order, r.active,
                        r.recorded_at)
                 .join(DefinitionItem, DefinitionItem.id == r.item_id)
                 .where(DefinitionItem.group_code == group, DefinitionItem.code == code,
                        r.group_code == group, r.code == code))
    result = dict(history=page(revisions, [r.version.desc()]))
    for row in result["history"]["rows"]:
        row["recorded_at"] = row["recorded_at"].isoformat()
    if group == "partner.category":
        from factoryflow.domain.partner import Partner
        from factoryflow.services import partner_service
        stmt = partner_service._filtered(scope, None, None, None, None).where(
            Partner.classification["code"].as_string() == code,
        ).with_only_columns(Partner.code, Partner.name, Partner.active, Partner.classification)
        result["partners"] = page(stmt, [Partner.code])
    if group == "product.category":
        products = select(Product.sku, Product.name).where(Product.category == code)
        locations = (
            select(Warehouse.code.label("warehouse"), Location.code, LocationRestriction.active)
            .select_from(Location).join(Warehouse, Location.warehouse_id == Warehouse.id)
            .join(LocationRestriction, LocationRestriction.location_id == Location.id)
            .where(LocationRestriction.kind == "product_category", LocationRestriction.ref_code == code)
        )
        if not scope.is_global:
            products = products.where(Product.owner_id.in_(scope.owner_ids))
            locations = locations.where(Location.warehouse_id.in_(scope.warehouse_ids))
        result.update(products=page(products, [Product.sku]),
                      locations=page(locations, [Warehouse.code, Location.code]))
    return result


def export_items(session, *, group: str, search=None, active=None):
    """One ordered query. Export the same filter, without a UI page limit."""
    meta = _assert_group(group)
    if meta.kind == "fixed":
        for item in meta.items:
            if active is not None and active != item.active:
                continue
            if search and search.strip().lower() not in f"{item.code} {item.name}".lower():
                continue
            yield _item_row(group, item, editable=False)
        return
    stmt = _item_query(group, search=search, active=active).order_by(
        DefinitionItem.sort_order, DefinitionItem.code)
    for row in session.scalars(stmt.execution_options(yield_per=500)):
        yield _item_row(group, _as_item(row), editable=True)
