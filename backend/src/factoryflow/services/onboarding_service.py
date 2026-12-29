"""Onboarding: initialisation templates, configuration checks, impact preview and bulk import
(P0007 foundation design §6, rules §4–5).

What this module is careful about:

* a template proposes **structure candidates** (functional zones with a real kind); it never
  creates shelves, capacities, stock or any other invented fact — the Designer still builds real
  locations, and the checks say plainly when a warehouse is not ready;
* an impact preview is computed from the current facts (stock standing there, weight actually
  loaded, active tasks) and returns a digest; the write is refused when the digest no longer
  matches, so a preview can never authorise a change against a different warehouse state;
* import is preview → apply with the same digest, all rows or none. Nothing writes stock.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import Owner, Uom, Zone
from factoryflow.domain.models import (
    InventoryIdentity,
    Location,
    Product,
    StockBalance,
    Warehouse,
)
from factoryflow.domain.partner import PARTNER_ROLES, Partner
from factoryflow.domain.definitions import DefinitionItem
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import definition_service, masterdata_service, partner_service
from factoryflow.services import resource_service, task_service


_DECIMAL_TEXT = re.compile(r"^-?\d+(\.\d+)?$")


def _canonical(value: Any) -> Any:
    """Render a value so the digest does not depend on how a number was loaded.

    The same quantity is `Decimal('800')` in memory and `Decimal('800.0000')` after a database
    round-trip (Numeric(20,4)). A digest over those raw strings would change merely because the
    guard re-read the row under its lock, which would make every preview unusable. Decimals are
    therefore normalised to one textual form.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (Decimal, int, float)):
        return str(Decimal(str(value)).normalize())
    if isinstance(value, str) and _DECIMAL_TEXT.match(value):
        return str(Decimal(value).normalize())
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    return value


def digest_of(payload: Any) -> str:
    blob = json.dumps(_canonical(payload), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _dec(value: Any, *, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValidationError(f"{field} must be a decimal number") from error
    if not number.is_finite():
        raise ValidationError(f"{field} must be a finite number")
    return number


# --------------------------------------------------------------------------- templates

@dataclass(frozen=True, slots=True)
class TemplateArea:
    code: str
    name: str
    kind: str
    description: str


@dataclass(frozen=True, slots=True)
class Template:
    code: str
    name: str
    description: str
    areas: tuple[TemplateArea, ...] = field(default_factory=tuple)


#: Functional areas only. `kind` is the existing zone vocabulary: nothing here invents behaviour.
TEMPLATES: tuple[Template, ...] = (
    Template(
        "flat-warehouse", "普通平面仓",
        "整托/地堆储存，收货与发运各用一个暂存区；库位在 Warehouse Designer 中绘制。",
        (
            TemplateArea("STORAGE", "储存区", "bulk", "整托与地堆存放"),
            TemplateArea("RECEIVING", "收货暂存区", "staging", "收货后等待上架"),
            TemplateArea("SHIPPING", "发运暂存区", "staging", "拣货后等待发运"),
        ),
    ),
    Template(
        "rack-warehouse", "货架仓",
        "货架储存加拣选面，适合多品项、按件拣货。",
        (
            TemplateArea("STORAGE", "储存区", "bulk", "整托存放"),
            TemplateArea("PICK", "拣选区", "pickface", "整箱拣货面"),
            TemplateArea("RECEIVING", "收货暂存区", "staging", "收货后等待上架"),
            TemplateArea("SHIPPING", "发运暂存区", "staging", "拣货后等待发运"),
        ),
    ),
    Template(
        "manufacturing-support", "制造配套仓",
        "储存、拣选与线边补给；线边区不可被订单承诺。",
        (
            TemplateArea("STORAGE", "储存区", "bulk", "原料存放"),
            TemplateArea("PICK", "拣选区", "pickface", "按需求拣选"),
            TemplateArea("RECEIVING", "收货暂存区", "staging", "收货后等待上架"),
            TemplateArea("SHIPPING", "发运暂存区", "staging", "拣货后等待发运"),
            TemplateArea("LINE_SIDE", "线边区", "line_side", "产线旁暂存"),
        ),
    ),
    Template(
        "process-plant", "流程制造",
        "按批次管理原料，预留待检暂存、称量交接和余料退回区域。批次和检验须在物料档案启用。",
        (
            TemplateArea("RECEIVING", "收货待检区", "staging", "收货后按物料检验策略处理"),
            TemplateArea("RAW", "批次原料区", "bulk", "按库位设置批次混放限制"),
            TemplateArea("FEED", "称量交接区", "line_side", "按实测重量交接"),
            TemplateArea("RETURNS", "余料退回区", "returns", "保留来源批次和容器"),
            TemplateArea("SHIPPING", "成品待发区", "staging", "已复核待发运"),
        ),
    ),
    Template(
        "discrete-plant", "离散制造",
        "组件储备、齐套备料和线边交接。按实际物料配置序列追溯及组套清单。",
        (
            TemplateArea("RECEIVING", "零件收货区", "staging", "核对采购与到货"),
            TemplateArea("STORAGE", "零部件储备区", "bulk", "补给拣选面"),
            TemplateArea("PICK", "备料拣选区", "pickface", "按工单拣选组件"),
            TemplateArea("LINE_SIDE", "线边交接区", "line_side", "与生产岗位交接"),
            TemplateArea("PACK", "成品包装区", "packing", "复核实际内容"),
            TemplateArea("SHIPPING", "发运暂存区", "staging", "装运交接"),
        ),
    ),
    Template(
        "mixed-warehouse", "综合仓储",
        "兼顾整托与散件，分离收发暂存与退货。按业务需要选择功能区。",
        (
            TemplateArea("RECEIVING", "收货区", "staging", "到货清点"),
            TemplateArea("STORAGE", "储存区", "bulk", "整托存放"),
            TemplateArea("PICK", "零拣区", "pickface", "按订单拣选"),
            TemplateArea("PACK", "复核包装区", "packing", "装箱及复核"),
            TemplateArea("RETURNS", "退货接收区", "returns", "退回待处置"),
            TemplateArea("SHIPPING", "待发区", "staging", "发运交接"),
        ),
    ),
)

TEMPLATE_BY_CODE = {template.code: template for template in TEMPLATES}


def list_templates() -> list[dict]:
    return [{"code": template.code, "name": template.name,
             "description": template.description,
             "areas": [{"code": area.code, "name": area.name, "kind": area.kind,
                        "description": area.description} for area in template.areas]}
            for template in TEMPLATES]


def _warehouse(session: Session, scope, warehouse_id: int) -> Warehouse:
    warehouse = session.get(Warehouse, int(warehouse_id))
    if warehouse is None or not (scope.is_global or warehouse.id in scope.warehouse_ids):
        raise NotFoundError(f"unknown warehouse {warehouse_id}")
    return warehouse


def preview_template(session: Session, *, scope, template_code: str, warehouse_id: int,
                     owner_id: int | None = None,
                     area_codes: list[str] | None = None, profile: dict | None = None) -> dict:
    template = TEMPLATE_BY_CODE.get(template_code)
    if template is None:
        raise ValidationError(f"unknown template {template_code!r}",
                              details={"allowed": sorted(TEMPLATE_BY_CODE)})
    warehouse = _warehouse(session, scope, warehouse_id)
    if owner_id is not None:
        # Template application is warehouse-wide. An owner filter never selects shared areas.
        scope.assert_owner(owner_id)
    if not warehouse.active:
        raise ConflictError("仓库已停用，请核实后再应用模板。")
    selected = set(area_codes) if area_codes is not None else {area.code for area in template.areas}
    if area_codes is not None and (len(selected) != len(area_codes)
                                  or selected - {a.code for a in template.areas}):
        raise ValidationError("功能区含重复或不属于当前模板的编号，请重新选择。")
    areas = [area for area in template.areas if area.code in selected]
    if not areas and profile is None:
        raise ValidationError("请至少选择一个功能区。")
    existing = {row.code: row for row in session.scalars(
        select(Zone).where(Zone.warehouse_id == warehouse.id)).all()}
    objects, conflicts = [], []
    for area in areas:
        current = existing.get(area.code)
        if current is not None and not current.active:
            conflicts.append({"area": area.code, "reason": "inactive_zone"})
            continue
        if current is not None and (current.kind or "").lower() != area.kind:
            conflicts.append({"area": area.code, "reason": "code_exists_with_other_kind",
                              "existing_kind": current.kind, "requested_kind": area.kind})
            continue
        objects.append({"entity": "zone", "warehouse_id": warehouse.id, "code": area.code,
                        "name": area.name, "kind": area.kind, "description": area.description,
                        "action": "exists" if current is not None else "create"})
    inputs = {"template_code": template.code, "warehouse_id": warehouse.id,
              "area_codes": [area.code for area in areas], "owner_id": None}
    if profile is not None:
        from factoryflow.services import site_profile
        inputs["profile"] = site_profile.preview(session, warehouse, template.code, profile)
        if inputs["profile"]["labels"]["invalid"]:
            conflicts.append({"area": "库位条码", "reason": "label_conflict"})
    return {"template": {"code": template.code, "name": template.name,
                         "version": _template_version(template)},
            "warehouse": {"id": warehouse.id, "code": warehouse.code, "name": warehouse.name},
            "objects": objects, "conflicts": conflicts,
            "digest": (digest_of(json.dumps([inputs, objects], sort_keys=True)) if profile is not None
                       else digest_of({"inputs": inputs, "objects": objects})),
            "inputs": inputs}


def _template_version(template: Template) -> int:
    """A template's shape is its version: changing an area is a different template."""
    return len(template.areas)


def apply_template(session: Session, *, scope, template_code: str, warehouse_id: int,
                   expected_digest: str, area_codes: list[str] | None,
                   actor: str, context=None, profile: dict | None = None) -> dict:
    from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock, acquire_scope_lock
    from factoryflow.services.locked_access import require_current

    session.flush()
    if context:
        acquire_admin_lock(session)
    acquire_config_lock(session)
    acquire_scope_lock(session, warehouse_id)
    session.expire_all()
    if context:
        require_current(session, context, {"masterdata.write", "config.manage", "*.global"},
                        warehouse_id, None)
    preview = preview_template(session, scope=scope, template_code=template_code,
                              warehouse_id=int(warehouse_id), area_codes=area_codes, profile=profile)
    if preview["conflicts"]:
        raise ConflictError("the template conflicts with the existing warehouse configuration",
                            details={"conflicts": preview["conflicts"]})
    if preview["digest"] != expected_digest:
        raise ConflictError("the warehouse configuration changed since the preview",
                            details={"current_digest": preview["digest"]})
    created = []
    for item in preview["objects"]:
        if item["action"] != "create":
            continue
        zone = masterdata_service.create_zone(
            session, warehouse_id=warehouse_id, code=item["code"], name=item["name"],
            kind=item["kind"])
        created.append({"code": zone.code, "kind": zone.kind, "id": zone.id})
    session.flush()
    published = {}
    if profile is not None:
        from factoryflow.services import site_profile
        published["profile"] = site_profile.publish(session, warehouse_id, preview["inputs"]["profile"], actor)
    audit_business(session, action="onboarding.template_applied", entity="warehouse",
                   entity_id=warehouse_id, actor=actor,
                   metadata={"template": template_code, **published,
                             "created": [item["code"] for item in created],
                             "digest": expected_digest})
    return {"warehouse_id": warehouse_id, "template": template_code, "created": created, **published,
            "skipped": [item["code"] for item in preview["objects"]
                        if item["action"] == "exists"]}


# --------------------------------------------------------------------------- configuration check

def _check(code: str, name: str, status: str, detail: str, *, fix: str | None = None) -> dict:
    return {"code": code, "name": name, "status": status, "detail": detail, "fix": fix}


def check_warehouse(session: Session, *, scope, warehouse_id: int, offset: int = 0, limit: int = 10,
                    owner_id: int | None = None) -> dict:
    """A traceable checklist: blocker / warning / unknown / not_applicable / pass.

    Scoped to the caller: owner and product counts cover only what the caller may see, and an
    empty owner scope is refused rather than answered with "everything" (RP-01 fail-closed).
    """
    if scope is not None and not scope.is_global and not scope.owner_ids:
        raise ScopeViolation(
            "a warehouse check needs an owner scope: without one the answer would be "
            "every owner's data")
    warehouse = _warehouse(session, scope, warehouse_id)
    checks: list[dict] = []

    checks.append(_check("warehouse.active", "仓库启用", "pass" if warehouse.active else "blocker",
                         "已启用" if warehouse.active else "仓库已停用",
                         fix=None if warehouse.active else "核实仓库启用状态"))
    zones = session.scalars(select(Zone).where(Zone.warehouse_id == warehouse.id, Zone.active.is_(True))).all()
    checks.append(_check(
        "warehouse.zones", "库区", "pass" if zones else "blocker",
        f"已配置 {len(zones)} 个库区" if zones else "仓库还没有库区",
        fix=None if zones else "使用初始化模板或主数据建立库区"))

    locations = session.scalars(select(Location).where(
        Location.warehouse_id == warehouse.id, Location.active.is_(True),
        Location.zone_id.is_(None) | Location.zone_id.in_([z.id for z in zones]))).all()
    checks.append(_check(
        "warehouse.locations", "库位", "pass" if locations else "blocker",
        f"已绘制 {len(locations)} 个库位" if locations else "仓库还没有库位",
        fix=None if locations else "在仓库设计器中绘制库位"))

    receivable = [row for row in locations if (row.kind or "").lower() in ("dock", "staging")]
    checks.append(_check(
        "flow.receiving", "收货落点", "pass" if receivable else "blocker",
        f"{len(receivable)} 个可收货库位" if receivable else "没有月台或暂存位，无法收货",
        fix=None if receivable else "建立月台（dock）或收货暂存位（staging）"))

    shipping = [row for row in locations
                if (row.kind or "").lower() in ("staging", "dock")]
    checks.append(_check(
        "flow.shipping", "发运落点", "pass" if shipping else "blocker",
        f"{len(shipping)} 个可暂存库位" if shipping else "没有可暂存的发运落点",
        fix=None if shipping else "建立发运暂存位（staging）"))

    allocatable = [row for row in locations if masterdata_service.location_is_allocatable(
        session, row)]
    checks.append(_check(
        "flow.storage", "可分配库位", "pass" if allocatable else "warning",
        f"{len(allocatable)} 个库位可作为上架目标",
        fix=None if allocatable else "为储存区建立可分配库位"))

    typed = [row for row in locations if row.location_type_id is not None]
    checks.append(_check(
        "location.types", "库位类型", "pass" if locations and len(typed) == len(locations)
        else ("warning" if typed else "not_applicable"),
        f"{len(typed)}/{len(locations)} 个库位声明了类型",
        fix=None if locations and len(typed) == len(locations)
        else "为库位绑定类型，便于容量与取货方式校验"))

    physical_known = [row for row in locations
                      if row.capacity is not None or row.max_weight is not None]
    checks.append(_check(
        "location.physical", "容量与承重", "pass" if physical_known else "unknown",
        f"{len(physical_known)}/{len(locations)} 个库位声明了容量或承重",
        fix=None if physical_known else "按现场实测补充容量与承重，未知不要填 0"))

    # The check answers for the caller's own scope: a warehouse-only account must not learn how
    # many owners or products exist elsewhere (review §3).
    if owner_id is not None:
        if not (scope.is_global or int(owner_id) in scope.owner_ids):
            raise PermissionDenied("owner outside the authorised scope")
        if session.get(Owner, int(owner_id)) is None:
            raise ValidationError("所选货主不存在。")
    owner_stmt = select(Owner).where(Owner.active.is_(True))
    if not scope.is_global:
        owner_stmt = owner_stmt.where(Owner.id.in_(scope.owner_ids))
    if owner_id is not None:
        owner_stmt = owner_stmt.where(Owner.id == int(owner_id))
    owners = list(session.scalars(owner_stmt.order_by(Owner.code)).all())
    owner_ids = [row.id for row in owners]
    product_stmt = select(Product).where(Product.active.is_(True), Product.owner_id.in_(owner_ids))
    checks.append(_check(
        "masterdata.owner", "货主", "pass" if owners else "blocker",
        f"已建立 {len(owners)} 个货主" if owners else "还没有货主",
        fix=None if owners else "在主数据中建立货主"))

    product_stmt = product_stmt.order_by(Product.sku)
    products = list(session.scalars(product_stmt).all())
    checks.append(_check(
        "masterdata.product", "物料", "pass" if products else "blocker",
        f"已建立 {len(products)} 个物料" if products else "还没有物料",
        fix=None if products else "在主数据中建立物料或批量导入"))

    units = set(session.scalars(select(Uom.code).where(Uom.active.is_(True))))
    missing_uom = [row.sku for row in products if row.uom not in units]
    checks.append(_check(
        "masterdata.uom", "计量单位", "blocker" if missing_uom else "pass",
        ("缺少单位定义：" + "、".join(sorted(missing_uom)[:5])) if missing_uom
        else "物料单位都有定义",
        fix="补充计量单位" if missing_uom else None))

    from factoryflow.services import site_profile
    profile = site_profile.current(session, warehouse.id)
    compatibility = site_profile.assess(warehouse.code, locations, profile["encoding"])
    checks.append(_check(
        "warehouse.labels", "设计器库位条码", "warning" if compatibility["invalid"] else
        ("pass" if locations else "unknown"),
        f"已检查 {len(locations)} 个库位，{compatibility['invalid']} 个不兼容",
        fix="核对编码或改用带仓库标识的标签" if compatibility["invalid"] else None))
    checks.extend(_staffing_checks(session, warehouse.id, owner_ids))

    blockers = [item for item in checks if item["status"] == "blocker"]
    return {"warehouse": {"id": warehouse.id, "code": warehouse.code,
                          "name": warehouse.name},
            "profile": profile,
            "profile_history": site_profile.timeline(session, warehouse.id, offset, limit),
            "checks": checks,
            "summary": {"blockers": len(blockers),
                        "warnings": len([c for c in checks if c["status"] == "warning"]),
                        "unknown": len([c for c in checks if c["status"] == "unknown"]),
                        "ready": not blockers}}


REQUIRED_POSTS = (
    ("post.receiving", "收货岗位", ("inbound.read", "inbound.receive"), "收货员"),
    ("post.dispatch", "上架派工", ("task.read","task.write"), "仓库主管"),
    ("post.putaway", "上架岗位", ("task.read","task.execute","task.post"), "作业执行过账员"),
    ("post.configuration", "配置维护岗位", ("masterdata.read","masterdata.write"), "主数据管理员"),
    ("post.approval", "独立审批岗位", ("approval.read","approval.decide"), "独立审批人"),
)


def _staffing_checks(session, warehouse_id, owner_ids):
    """Count coverage, never disclose identities to master-data readers."""
    from factoryflow.identity import AppPrincipal
    from factoryflow.services.task_roster import candidates_per_owner

    checks = []
    receivers = {}
    for key, label, permissions, template in REQUIRED_POSTS:
        people = {}
        if owner_ids:
            pairs = candidates_per_owner(warehouse_id, owner_ids, permissions).where(
                AppPrincipal.delegator_code.is_(None), AppPrincipal.password_hash.is_not(None))
            for owner, person in session.execute(pairs):
                people.setdefault(owner,set()).add(person)
        if key == "post.receiving":
            receivers = people
        if key == "post.approval":
            people = {oid: ids for oid,ids in people.items()
                      if receivers.get(oid) and len(ids | receivers[oid]) > 1}
        ok = bool(owner_ids) and len(people) == len(owner_ids)
        checks.append(_check(
            key,label,"pass" if ok else "blocker",
            f"本仓已覆盖 {len(people)}/{len(owner_ids)} 个启用货主",
            fix=None if ok else f"核对{template}的人员、角色和本仓货主范围" +
                ("，短收申请与审批须有不同人员" if key == "post.approval" else "")))
    return checks


# --------------------------------------------------------------------------- impact preview

def _stock_at_location(session: Session, location_id: int) -> dict:
    rows = session.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0),
               func.count(func.distinct(InventoryIdentity.product_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id == location_id, StockBalance.on_hand > 0)).one()
    return {"on_hand": Decimal(str(rows[0] or 0)), "products": int(rows[1] or 0)}


def _active_tasks_at(session: Session, location_id: int) -> list[str]:
    from factoryflow.domain.task import TaskLine, WarehouseTask

    open_states = tuple(task_service.TASK_OPEN_STATES) if hasattr(
        task_service, "TASK_OPEN_STATES") else (
        "created", "assigned", "in_progress", "paused", "exception", "confirmed")
    rows = session.scalars(
        select(WarehouseTask.task_no)
        .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
        .where(TaskLine.to_location_id == location_id,
               WarehouseTask.state.in_(open_states))
        .order_by(WarehouseTask.id)).all()
    return list(dict.fromkeys(rows))


def preview_change(session: Session, *, scope, entity: str, entity_id: int,
                   changes: dict) -> dict:
    """What a configuration change would do to the facts standing there now."""
    # One implementation of the protocol: the preview the operator sees and the digest the write
    # must repeat are produced by the same guard (P0007 review §1).
    from factoryflow.services import config_guard

    return config_guard.preview(session, scope=scope, entity=entity, entity_id=entity_id,
                                changes=changes)


# --------------------------------------------------------------------------- bulk import

DICTIONARIES = definition_service.DICTIONARIES
DATASETS = ("product", "partner", "uom", *DICTIONARIES)


def _normalise_rows(dataset: str, rows: list[dict]) -> list[dict]:
    if not isinstance(rows, list) or not rows:
        raise ValidationError("rows must be a non-empty array")
    if len(rows) > 500:
        raise ValidationError("at most 500 rows per import")
    out = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise ValidationError(f"row {index} is not an object")
        clean = {key: (None if value == "" else value) for key, value in row.items()}
        clean["_row"] = index
        out.append(clean)
    return out


#: Datasets whose rows are shared vocabulary, not owner-scoped master data.
SHARED_DATASETS = frozenset({"uom", *DICTIONARIES})


def _assert_dataset_authority(scope, permissions: set[str] | None, dataset: str) -> None:
    """Shared vocabulary needs configuration authority; owner data needs a scope that covers it."""
    if dataset in SHARED_DATASETS:
        if permissions is not None and "config.manage" not in permissions:
            raise PermissionDenied(f"importing {dataset} needs the config.manage permission")
        if scope is not None and not scope.is_global:
            raise PermissionDenied(f"importing {dataset} is a shared change: it needs a global "
                                   "data scope")


def preview_import(session: Session, *, scope, dataset: str, rows: list[dict],
                   actor: str, permissions: set[str] | None = None) -> dict:
    if dataset not in DATASETS:
        raise ValidationError(f"unknown dataset {dataset!r}",
                              details={"allowed": list(DATASETS)})
    _assert_dataset_authority(scope, permissions, dataset)
    clean = _normalise_rows(dataset, rows)
    result = _validate_rows(session, scope=scope, dataset=dataset, rows=clean)
    return {**result,
            "dataset": dataset,
            "digest": _import_digest(session, dataset=dataset, rows=clean,
                                     plan=result["rows"])}


def apply_import(session: Session, *, scope, dataset: str, rows: list[dict],
                 expected_digest: str, actor: str,
                 permissions: set[str] | None = None) -> dict:
    if dataset not in DATASETS:
        raise ValidationError(f"unknown dataset {dataset!r}")
    _assert_dataset_authority(scope, permissions, dataset)
    from factoryflow.services.locks import acquire_config_lock

    # One management lock for the whole batch, then the influence range in id order: either every
    # row is validated against the committed facts and applied, or nothing is.
    acquire_config_lock(session)
    clean = _normalise_rows(dataset, rows)
    if dataset == "product" and any(row.get("update") for row in clean):
        from factoryflow.services.locks import acquire_scope_lock
        for warehouse_id in session.scalars(select(Warehouse.id).order_by(Warehouse.id)):
            acquire_scope_lock(session, warehouse_id)
    session.flush()
    session.expire_all()
    result = _validate_rows(session, scope=scope, dataset=dataset, rows=clean)
    digest = _import_digest(session, dataset=dataset, rows=clean, plan=result["rows"])
    if digest != expected_digest:
        raise ConflictError("the import payload changed since the preview",
                            details={"current_digest": digest})
    if result["summary"]["invalid"] or result["summary"]["conflict"]:
        raise ValidationError("the batch has invalid or conflicting rows",
                              details={"rows": [row for row in result["rows"]
                                                if row["action"] in ("invalid", "conflict")]})
    created, updated = 0, 0
    for row in result["rows"]:
        if row["action"] == "create":
            _create_row(session, scope=scope, dataset=dataset, values=row["values"], actor=actor)
            created += 1
        elif row["action"] == "update":
            _update_row(session, scope=scope, dataset=dataset, values=row["values"],
                        actor=actor, impact=row.get("impact"))
            updated += 1
    session.flush()
    audit_business(session, action="masterdata.import_applied", entity=dataset,
                   entity_id=digest[:16], actor=actor,
                   metadata={"created": created, "updated": updated, "digest": digest})
    return {"dataset": dataset, "created": created, "updated": updated, "digest": digest}


def _import_digest(session: Session, *, dataset: str, rows: list[dict],
                   plan: list[dict]) -> str:
    """Bind the batch to the records it will touch and to their current versions.

    Hashing the input file alone would let a batch be applied after the target rows changed.
    """
    targets = []
    for item in plan:
        values = item.get("values") or {}
        code = str(values.get("code") or values.get("sku") or "")
        record = None
        if dataset == "product":
            record = session.scalar(select(Product).where(Product.sku == code))
        elif dataset == "partner":
            record = session.scalar(select(Partner).where(Partner.code == code))
        elif dataset == "uom":
            record = session.scalar(select(Uom).where(Uom.code == code))
        elif dataset in DICTIONARIES:
            record = session.scalar(select(DefinitionItem).filter_by(group_code=DICTIONARIES[dataset], code=code))
        targets.append({"impact": item.get("impact"), "row": item["row"], "action": item["action"], "code": code,
                        "id": getattr(record, "id", None),
                        "version": getattr(record, "version", None),
                        "name": getattr(record, "name", None)})
    # Identity fields are text. Decimal normalisation would collapse distinct SKUs such as 08 and 8.
    return digest_of({"batch": json.dumps([dataset, rows, targets], sort_keys=True, ensure_ascii=False)})


def _validate_rows(session: Session, *, scope, dataset: str, rows: list[dict]) -> dict:
    out = []
    counts = {"create": 0, "update": 0, "conflict": 0, "invalid": 0}
    seen: set[str] = set()
    for row in rows:
        values = {key: value for key, value in row.items() if not key.startswith("_")}
        try:
            verdict = _classify_row(session, scope=scope, dataset=dataset, values=values,
                                    seen=seen)
        except (ValidationError, PermissionDenied, NotFoundError) as error:
            verdict = {"action": "invalid", "reason": str(error)}
        except ConflictError as error:
            verdict = {"action": "conflict", "reason": str(error)}
        counts[verdict["action"]] = counts.get(verdict["action"], 0) + 1
        out.append({"row": row["_row"], **verdict})
    return {"rows": out, "summary": {**counts, "total": len(rows)}}


def _flag(value):
    if value is None:
        return False
    if str(value).strip().lower() in ("true", "1", "是"):
        return True
    if str(value).strip().lower() in ("false", "0", "否"):
        return False
    raise ValidationError("开关列请填写是或否。")


def _classify_row(session: Session, *, scope, dataset: str, values: dict,
                  seen: set[str]) -> dict:
    key = str(values.get("code") or values.get("sku") or "").strip()
    max_code, max_name = {"product": (64, 255), "partner": (64, 200),
                          "uom": (16, 64)}.get(dataset, (64, 120))
    if not key or len(key) > max_code:
        raise ValidationError(f"请填写不超过 {max_code} 字符的编码。")
    if len(str(values.get("name") or "")) > max_name:
        raise ValidationError(f"名称不能超过 {max_name} 字符。")
    if dataset in DICTIONARIES:
        if not key.replace("_", "").replace("-", "").replace(".", "").isalnum():
            raise ValidationError("分类编码只能包含文字、数字、下划线、短横线和点。")
        if set(values) - {"code", "name", "description", "update"}:
            raise ValidationError("字典导入仅支持编码、名称、说明及更新标记。")
        if values.get("name") is not None:
            definition_service._clean_name(values["name"], field="名称")
        definition_service._clean_description(values.get("description"))
    values["code"] = key
    for field in ("update", "batch_tracked", "serial_controlled", "decimals_allowed"):
        if field in values and values[field] is not None:
            values[field] = _flag(values[field])
    impact = None
    if key in seen:
        raise ValidationError(f"duplicate code {key!r} inside the file")
    seen.add(key)
    update = bool(values.get("update"))
    if dataset == "product":
        # Preview must be as strict as the write: an owner outside the caller's scope makes the
        # whole batch illegal instead of failing halfway through the apply.
        existing_product = session.scalar(select(Product).where(Product.sku == key))
        if existing_product is not None:
            _require_owner(session, scope, existing_product.owner_id)
            if values.get("owner_id") is not None and _require_owner(
                    session, scope, values["owner_id"]) != existing_product.owner_id:
                raise ValidationError("不能通过导入更换物料货主。")
            if update:
                for field in ("uom", "batch_tracked", "serial_controlled", "decimals_allowed"):
                    if values.get(field) is not None and values[field] != getattr(existing_product, field):
                        raise ValidationError("不可通过导入变更已有物料的单位或追踪规则。")
        else:
            _require_owner(session, scope, values.get("owner_id"))
            unit = session.scalar(select(Uom).filter_by(code=values.get("uom") or "EA"))
            if unit is None or not unit.active:
                raise ValidationError("单位未登记或已停用。")
            if values.get("serial_controlled") and (values.get("batch_tracked")
                                                   or values.get("decimals_allowed")):
                raise ValidationError("序列追踪不能与批次追踪或小数数量同时启用。")
        if values.get("category"):
            definition_service.assert_code_usable(
                session, group="product.category", code=str(values["category"]),
                what="物料分类")
        for field in ("unit_net_weight_kg", "unit_volume_l"):
            if values.get(field) is not None:
                number = _dec(values[field], field=field)
                if not 0 < number < 1_000_000 or number.normalize().as_tuple().exponent < -6:
                    raise ValidationError("净重和体积应为正数，整数和小数各最多六位。")
        changes = _product_changes(values)
        if update and existing_product is not None and changes:
            from factoryflow.services import config_guard
            if not scope.is_global:
                raise PermissionDenied("修改共享物理属性和分类需要全局范围。")
            preview = config_guard.preview(session, scope=scope, entity="product",
                                           entity_id=existing_product.id, changes=changes)
            if not preview["allowed"]:
                raise ValidationError("物料变更与库存或库位限制冲突，请先核对配置。")
            impact = preview["digest"]
    if dataset == "partner":
        roles = values.get("roles") or []
        if isinstance(roles, str):
            roles = [item.strip() for item in roles.split(",") if item.strip()]
        if not isinstance(roles, list) or not roles:
            raise ValidationError("a partner needs at least one role")
        unknown_roles = sorted({str(role).upper() for role in roles} - set(PARTNER_ROLES))
        if unknown_roles:
            raise ValidationError(f"unknown partner role(s): {', '.join(unknown_roles)}")
        owner_ids = values.get("linked_owner_ids") or []
        if isinstance(owner_ids, str):
            owner_ids = [item.strip() for item in owner_ids.split(",") if item.strip()]
        if not isinstance(owner_ids, list) or not owner_ids:
            raise ValidationError("伙伴至少需要一个货主。")
        values["linked_owner_ids"] = [_require_owner(session, scope, v) for v in owner_ids]
        values["roles"] = partner_service._clean_roles(roles)
    existing = None
    if dataset == "product":
        existing = session.scalar(select(Product).where(Product.sku == key))
    elif dataset == "partner":
        existing = session.scalar(select(Partner).where(Partner.code == key))
        if existing:
            links = partner_service._partner_owner_ids(session, existing.id)
            partner_service._assert_covers_links(scope, links)
            if not links and not scope.is_global:
                raise PermissionDenied("共享伙伴需要全局权限。")
            if update and (set(links) != set(values["linked_owner_ids"]) or
                           partner_service._row(session, existing, scope)["roles"] != values["roles"]):
                raise ValidationError("请在伙伴管理中修改角色或货主关联。")
    elif dataset == "uom":
        existing = session.scalar(select(Uom).where(Uom.code == key))
        if (existing and update and values.get("decimals_allowed") is not None
                and values["decimals_allowed"] != existing.decimals_allowed):
            raise ValidationError("不可通过导入变更已有单位的小数规则。")
    elif dataset in DICTIONARIES:
        existing = session.scalar(select(DefinitionItem).filter_by(
            group_code=DICTIONARIES[dataset], code=key))
    if existing is not None:
        if not update:
            raise ConflictError(f"{key} already exists")
        return {"action": "update", "values": values, "impact": impact,
                "record_id": getattr(existing, "id", None) or existing.get("id")}
    return {"action": "create", "values": values}


def _require_owner(session: Session, scope, owner_id: int | None) -> int:
    if not re.fullmatch(r"[0-9]{1,10}", str(owner_id)) or int(owner_id) > 2147483647:
        raise ValidationError("请选择有效货主。")
    if session.get(Owner, int(owner_id)) is None:
        raise ValidationError(f"unknown owner {owner_id}")
    if not (scope.is_global or int(owner_id) in scope.owner_ids):
        raise PermissionDenied("owner outside the authorised scope")
    return int(owner_id)


def _product_changes(values):
    return {k: values[k] for k in ("category", "unit_net_weight_kg", "unit_volume_l")
            if values.get(k) is not None}


def _create_row(session: Session, *, scope, dataset: str, values: dict, actor: str) -> None:
    if dataset == "product":
        owner_id = _require_owner(session, scope, values.get("owner_id"))
        category = values.get("category")
        if category:
            definition_service.assert_code_usable(
                session, group="product.category", code=str(category), what="物料分类")
        product = masterdata_service.create_product(
            session, sku=str(values["code"]), name=str(values.get("name") or values["code"]),
            uom=str(values.get("uom") or "EA"), owner_id=owner_id,
            batch_tracked=bool(values.get("batch_tracked")),
            serial_controlled=bool(values.get("serial_controlled")),
            decimals_allowed=bool(values.get("decimals_allowed")),
            unit_net_weight_kg=values.get("unit_net_weight_kg"),
            unit_volume_l=values.get("unit_volume_l"))
        if category:
            product.category = str(category)
        return
    if dataset == "partner":
        owner_ids = values.get("linked_owner_ids") or []
        if isinstance(owner_ids, str):
            owner_ids = [item.strip() for item in owner_ids.split(",") if item.strip()]
        roles = values.get("roles") or []
        if isinstance(roles, str):
            roles = [item.strip() for item in roles.split(",") if item.strip()]
        partner_service.create_partner(
            session, code=str(values["code"]), name=str(values.get("name") or values["code"]),
            roles=list(roles), owner_ids=[int(item) for item in owner_ids],
            actor=actor, scope=scope)
        return
    if dataset == "uom":
        masterdata_service.create_uom(
            session, code=str(values["code"]),
            name=str(values.get("name") or values["code"]),
            decimals_allowed=bool(values.get("decimals_allowed")))
        return
    if dataset in DICTIONARIES:
        definition_service.create_item(
            session, group=DICTIONARIES[dataset], code=str(values["code"]),
            name=str(values.get("name") or values["code"]),
            description=str(values.get("description") or ""), actor=actor)
        return
    raise ValidationError(f"unknown dataset {dataset!r}")


def _update_row(session: Session, *, scope, dataset: str, values: dict,
                actor: str, impact: str | None) -> None:
    key = str(values.get("code") or values.get("sku"))
    if dataset == "product":
        product = session.scalar(select(Product).where(Product.sku == key))
        if product is None:
            raise NotFoundError(f"unknown product {key!r}")
        changes = _product_changes(values)
        if changes:
            from factoryflow.services import config_guard
            config_guard.apply_change(session, scope=scope, entity="product", entity_id=product.id,
                                      changes=changes, actor=actor, expected_digest=impact,
                                      expected_version=product.version)
        if values.get("name"):
            product.name = str(values["name"])
            if not changes:
                product.version += 1
        return
    if dataset == "partner":
        partner = session.scalar(select(Partner).where(Partner.code == key))
        if partner is None:
            raise NotFoundError(f"unknown partner {key!r}")
        partner_service.update_partner(
            session, scope=scope, partner_id=partner.id, expected_version=partner.version,
            name=values.get("name"), roles=None, actor=actor)
        return
    if dataset == "uom":
        uom = session.scalar(select(Uom).where(Uom.code == key))
        if uom is None:
            raise NotFoundError(f"unknown unit {key!r}")
        if values.get("name"):
            uom.name = str(values["name"])
        return
    if dataset in DICTIONARIES:
        row = definition_service.describe(session, group=DICTIONARIES[dataset], code=key)
        definition_service.update_item(
            session, group=DICTIONARIES[dataset], code=key,
            expected_version=int(row["version"]), name=values.get("name"),
            description=values.get("description"), actor=actor)
        return
    raise ValidationError(f"unknown dataset {dataset!r}")


# --------------------------------------------------------------------------- export helper

def export_rows(session: Session, *, scope, dataset: str) -> list[dict]:
    """The whole authorised filter result, not the page on screen."""
    if dataset == "product":
        stmt = select(Product)
        if not scope.is_global:
            stmt = stmt.where(Product.owner_id.in_(sorted(scope.owner_ids) or [-1]))
        return [{"code": row.sku, "name": row.name, "uom": row.uom, "owner_id": row.owner_id,
                 "category": getattr(row, "category", None),
                 "unit_net_weight_kg": None if row.unit_net_weight_kg is None
                 else str(row.unit_net_weight_kg),
                 "unit_volume_l": None if row.unit_volume_l is None
                 else str(row.unit_volume_l)}
                for row in session.scalars(stmt.order_by(Product.sku)).all()]
    if dataset == "partner":
        return partner_service.export_partners(session, scope=scope)
    if dataset == "uom":
        return [{"code": row.code, "name": row.name,
                 "decimals_allowed": row.decimals_allowed}
                for row in session.scalars(select(Uom).order_by(Uom.code)).all()]
    if dataset in DICTIONARIES:
        return list(definition_service.export_items(session, group=DICTIONARIES[dataset]))
    raise ValidationError(f"unknown dataset {dataset!r}")
