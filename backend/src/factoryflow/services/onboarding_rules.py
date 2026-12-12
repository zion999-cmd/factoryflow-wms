"""Impact evaluation for configuration changes (P0007 rules §4).

The rule the design insists on: a behaviour-carrying configuration change is evaluated against
**the facts that exist right now** — stock standing there, weight actually loaded, active tasks
that have not been posted — under the existing warehouse lock, and refused when the result would
be unsafe or simply unknown.

This module answers one question and never writes: *would this change be safe?* The caller
(config handler) computes the digest, asks again under the lock and applies the change through the
existing service.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from factoryflow.domain.hu import HandlingUnit, HuType
from factoryflow.domain.masterdata import LocationRestriction, LocationType, Zone
from factoryflow.domain.models import InventoryIdentity, Location, Product, StockBalance
from factoryflow.errors import NotFoundError, ValidationError
from factoryflow.security import PermissionDenied
from factoryflow.services import resource_service

OPEN_TASK_STATES = ("created", "assigned", "in_progress", "paused", "exception", "confirmed")

#: Fields a change may address, per entity. Anything else is refused rather than ignored.
#: Every field this module can evaluate. `config_guard.PROTECTED_CHANGES` is derived from it, so a
#: field that can be written is always a field that can be judged — and the reverse.
ALLOWED_CHANGES: dict[str, frozenset[str]] = {
    "location": frozenset({"capacity", "capacity_uom", "max_weight", "max_volume_l",
                           "length_cm", "width_cm", "height_cm", "mixing", "access",
                           "storage_mode", "location_type_id", "kind",
                           "allocatable_override"}),
    "zone": frozenset({"kind", "mixing", "name"}),
    "product": frozenset({"unit_net_weight_kg", "unit_volume_l", "category"}),
    "hu_type": frozenset({"mixing_policy", "can_hold", "max_weight_kg", "capacity_l",
                          "tare_weight_kg", "max_bearing_weight_kg", "length_cm", "width_cm",
                          "height_cm", "allowed_carrier_types", "status"}),
    "location_type": frozenset({"kind", "allocatable", "status"}),
}


def dec(value: Any, *, field: str, allow_none: bool = True) -> Decimal | None:
    if value is None or value == "":
        if allow_none:
            return None
        raise ValidationError(f"{field} is required")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValidationError(f"{field} must be a decimal number") from error
    if not number.is_finite():
        raise ValidationError(f"{field} must be a finite number, not NaN or infinity")
    if number <= 0:
        raise ValidationError(f"{field} must be greater than zero")
    return number


def _check(code: str, detail: str, *, fix: str | None = None) -> dict:
    return {"code": code, "detail": detail, "fix": fix}


def _active_tasks(session: Session, *, location_id: int | None = None,
                  zone_id: int | None = None,
                  location_ids: list[int] | None = None) -> list[str]:
    from factoryflow.domain.task import TaskLine, WarehouseTask

    stmt = (select(WarehouseTask.task_no)
            .join(TaskLine, TaskLine.task_id == WarehouseTask.id)
            .where(WarehouseTask.state.in_(OPEN_TASK_STATES)))
    # A task "touches" a location on either end: the stock standing there may be on its way in
    # (actual_to_location_id) or on its way out (from_location_id).
    if location_id is not None:
        stmt = stmt.where(or_(TaskLine.actual_to_location_id == location_id,
                              TaskLine.from_location_id == location_id,
                              TaskLine.suggested_location_id == location_id))
    if location_ids is not None:
        ids = sorted(set(int(value) for value in location_ids)) or [-1]
        stmt = stmt.where(or_(TaskLine.actual_to_location_id.in_(ids),
                              TaskLine.from_location_id.in_(ids),
                              TaskLine.suggested_location_id.in_(ids)))
    if zone_id is not None:
        # A task influences a zone on **either** end: the stock may be leaving that zone or
        # arriving in it. Checking only the destination missed "move out of the zone" and would
        # have let a zone kind change strand an open task (review §2).
        ends = or_(TaskLine.from_location_id.in_(
                       select(Location.id).where(Location.zone_id == zone_id)),
                   TaskLine.actual_to_location_id.in_(
                       select(Location.id).where(Location.zone_id == zone_id)),
                   # A planned destination is a commitment too: the task will move goods there.
                   TaskLine.suggested_location_id.in_(
                       select(Location.id).where(Location.zone_id == zone_id)))
        stmt = stmt.where(ends)
    return list(dict.fromkeys(session.scalars(stmt.order_by(WarehouseTask.id)).all()))


def _stock_summary(session: Session, *, location_ids: list[int]) -> dict:
    if not location_ids:
        return {"on_hand": Decimal(0), "products": 0, "lots": 0, "unknown_weight": False}
    row = session.execute(
        select(func.coalesce(func.sum(StockBalance.on_hand), 0),
               func.count(func.distinct(InventoryIdentity.product_id)),
               func.count(func.distinct(InventoryIdentity.lot_id)))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(StockBalance.location_id.in_(location_ids), StockBalance.on_hand > 0)).one()
    products = session.scalars(select(Product).where(Product.id.in_(
        select(InventoryIdentity.product_id).join(
            StockBalance, StockBalance.identity_id == InventoryIdentity.id).where(
            StockBalance.location_id.in_(location_ids), StockBalance.on_hand > 0)))).all()
    unknown_weight = any(row_product.unit_net_weight_kg is None for row_product in products)
    return {"on_hand": Decimal(str(row[0] or 0)), "products": int(row[1] or 0),
            "lots": int(row[2] or 0), "unknown_weight": unknown_weight}


def _load(session: Session, model, entity_id: int, scope, *, warehouse_scoped: bool):
    row = session.get(model, int(entity_id))
    if row is None:
        raise NotFoundError(f"unknown {model.__name__.lower()} {entity_id}")
    if not scope.is_global and warehouse_scoped:
        warehouse_id = getattr(row, "warehouse_id", None)
        if warehouse_id is not None and warehouse_id not in scope.warehouse_ids:
            raise PermissionDenied("object outside the authorised scope")
    return row


def evaluate_change(session: Session, *, scope, entity: str, entity_id: int,
                    changes: dict) -> dict:
    allowed_fields = ALLOWED_CHANGES.get(entity)
    if allowed_fields is None:
        raise ValidationError(f"impact evaluation is not defined for {entity!r}")
    unknown = sorted(set(changes) - allowed_fields)
    if unknown:
        raise ValidationError(
            f"unsupported change field(s) for {entity}: {', '.join(unknown)}",
            details={"allowed": sorted(allowed_fields)})
    if entity == "location":
        return _evaluate_location(session, scope=scope, entity_id=entity_id, changes=changes)
    if entity == "zone":
        return _evaluate_zone(session, scope=scope, entity_id=entity_id, changes=changes)
    if entity == "product":
        return _evaluate_product(session, scope=scope, entity_id=entity_id, changes=changes)
    if entity == "location_type":
        return _evaluate_location_type(session, scope=scope, entity_id=entity_id,
                                       changes=changes)
    return _evaluate_hu_type(session, scope=scope, entity_id=entity_id, changes=changes)


def _evaluate_location(session: Session, *, scope, entity_id: int, changes: dict) -> dict:
    location = _load(session, Location, entity_id, scope, warehouse_scoped=True)
    occupancy = resource_service.location_occupancy(session, location)
    if not scope.is_global:
        # The evaluation needs the *whole* occupancy to be safe; a scoped caller cannot be shown
        # other owners' quantities or task numbers, and must not be told a partial total is
        # complete. The change is refused until someone with full visibility previews it.
        foreign = session.execute(
            select(func.count()).select_from(StockBalance)
            .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
            .where(StockBalance.location_id == location.id, StockBalance.on_hand > 0,
                   InventoryIdentity.owner_id.notin_(sorted(scope.owner_ids) or [-1]))).scalar()
        if foreign:
            raise PermissionDenied(
                "this location holds stock of other owners; a full-impact preview needs a scope "
                "that covers them")
    tasks = _active_tasks(session, location_id=location.id)
    stock = _stock_summary(session, location_ids=[location.id])
    blockers: list[dict] = []
    warnings: list[dict] = []

    new_capacity = (None if "capacity" not in changes
                    else dec(changes["capacity"], field="capacity"))
    new_weight = (None if "max_weight" not in changes
                  else dec(changes["max_weight"], field="max_weight"))
    new_volume = (None if "max_volume_l" not in changes
                  else dec(changes["max_volume_l"], field="max_volume_l"))

    if "capacity" in changes:
        uom = changes.get("capacity_uom") or location.capacity_uom
        current = {key: Decimal(str(value)) for key, value in
                   (occupancy.get("quantity_by_uom") or {}).items()}
        if not uom:
            blockers.append(_check("capacity.unit_missing",
                                   "设置容量必须同时指定计量单位，否则数量无法比较",
                                   fix="选择容量单位"))
        elif uom in current and current[uom] > (new_capacity or Decimal(0)):
            blockers.append(_check(
                "capacity.below_stock",
                f"库位当前存放 {current[uom]} {uom}，超过新的容量 {new_capacity} {uom}",
                fix="先移走超出部分，或保留现有容量"))
        else:
            other = {key: value for key, value in current.items() if key != uom and value > 0}
            if other:
                blockers.append(_check(
                    "capacity.unit_mismatch",
                    "库位现有库存与新的容量单位不同，无法精确换算："
                    + "、".join(f"{value} {key}" for key, value in other.items()),
                    fix="先按同一单位整理库存"))

    if new_weight is not None:
        raw_weight = occupancy.get("occupied_weight_kg")
        loaded = None if raw_weight is None else Decimal(str(raw_weight))
        if loaded is None:
            if stock["on_hand"] > 0:
                blockers.append(_check(
                    "weight.unknown",
                    "库位现存货物缺少单位重量，无法证明新承重上限安全",
                    fix="先补齐物料单位重量，或保持现有承重设置"))
        elif loaded > new_weight:
            blockers.append(_check(
                "weight.below_load",
                f"库位现存货物约 {loaded} kg，超过新的承重上限 {new_weight} kg",
                fix="先移走超出部分，或保留现有承重"))

    if new_volume is not None:
        raw_volume = occupancy.get("occupied_volume_l")
        used = None if raw_volume is None else Decimal(str(raw_volume))
        if used is None and stock["on_hand"] > 0:
            blockers.append(_check("volume.unknown",
                                   "库位现存货物缺少体积数据，无法证明新容积安全"))
        elif used is not None and used > new_volume:
            blockers.append(_check("volume.below_load",
                                   f"库位现存占用约 {used} L，超过新容积 {new_volume} L"))

    if "mixing" in changes:
        mixing = str(changes["mixing"])
        if mixing not in ("mixed", "single_sku", "single_batch"):
            raise ValidationError(f"unknown mixing rule {mixing!r}")
        if mixing == "single_sku" and stock["products"] > 1:
            blockers.append(_check("mixing.multiple_products",
                                   f"库位现存 {stock['products']} 种物料，不能改为单一物料"))
        if mixing == "single_batch" and stock["lots"] > 1:
            blockers.append(_check("mixing.multiple_lots",
                                   f"库位现存 {stock['lots']} 个批次，不能改为单一批次"))

    if "access" in changes and str(changes["access"]) not in ("ground", "step", "forklift"):
        raise ValidationError(f"unknown access mode {changes['access']!r}")

    if "kind" in changes:
        kind = str(changes["kind"])
        from factoryflow.services.definition_service import assert_location_kind

        assert_location_kind(kind)
        if kind != (location.kind or "").lower() and (stock["on_hand"] > 0 or tasks):
            blockers.append(_check(
                "kind.in_use",
                "库位已有库存或未完成任务，不能直接改变功能类型",
                fix="先完成相关作业"))

    if tasks and ("capacity" in changes or "max_weight" in changes):
        warnings.append(_check("tasks.open",
                               f"仍有 {len(tasks)} 个未完成任务指向该库位：" + "、".join(tasks[:3])))

    return {
        "entity": "location", "id": location.id, "allowed": not blockers,
        "blockers": blockers, "warnings": warnings,
        "expected_version": int(getattr(location, "version", 0) or 0),
        "current": {"code": location.code, "kind": location.kind,
                    "capacity": None if location.capacity is None else str(location.capacity),
                    "capacity_uom": location.capacity_uom,
                    "max_weight": None if location.max_weight is None
                    else str(location.max_weight),
                    "mixing": location.mixing, "access": location.access,
                    "on_hand": str(stock["on_hand"]), "products": stock["products"],
                    "lots": stock["lots"], "open_tasks": tasks,
                    "occupancy_weight": occupancy.get("occupied_weight_kg")},
    }


def _evaluate_zone(session: Session, *, scope, entity_id: int, changes: dict) -> dict:
    zone = _load(session, Zone, entity_id, scope, warehouse_scoped=True)
    locations = session.scalars(select(Location).where(Location.zone_id == zone.id)).all()
    location_ids = [row.id for row in locations]
    stock = _stock_summary(session, location_ids=location_ids)
    tasks = _active_tasks(session, zone_id=zone.id)
    blockers: list[dict] = []

    if "kind" in changes:
        kind = str(changes["kind"])
        from factoryflow.domain.masterdata import NON_PROMISABLE_ZONE_KINDS, ZONE_KINDS

        if kind not in ZONE_KINDS:
            raise ValidationError(f"unknown zone kind {kind!r}",
                                  details={"allowed": list(ZONE_KINDS)})
        was_promisable = zone.promisable
        will_be_promisable = kind not in NON_PROMISABLE_ZONE_KINDS
        if was_promisable and not will_be_promisable and (stock["on_hand"] > 0 or tasks):
            blockers.append(_check(
                "zone.promisable_to_held",
                "库区中已有库存或未完成任务，改为不可承诺区域会让这些货无法继续分配",
                fix="先清空或完成相关作业"))
        if not was_promisable and will_be_promisable:
            blockers.append(_check(
                "zone.held_to_promisable",
                "暂存、在途、线边、退货区域不允许被订单承诺；这是库存安全硬约束",
                fix="保留原有类型，或新建一个独立的储存区"))

    if "mixing" in changes:
        mixing = str(changes["mixing"])
        if mixing not in ("mixed", "single_sku", "single_batch"):
            raise ValidationError(f"unknown mixing rule {mixing!r}")
        if mixing == "single_sku" and stock["products"] > 1:
            blockers.append(_check("mixing.multiple_products",
                                   f"库区现存 {stock['products']} 种物料"))
        if mixing == "single_batch" and stock["lots"] > 1:
            blockers.append(_check("mixing.multiple_lots",
                                   f"库区现存 {stock['lots']} 个批次"))

    return {"entity": "zone", "id": zone.id, "allowed": not blockers, "blockers": blockers,
            "warnings": [{"code": "zone.locations", "fix": None,
                          "detail": f"该库区有 {len(locations)} 个库位"}] if locations else [],
            "expected_version": int(getattr(zone, "version", 0) or 0),
            "current": {"code": zone.code, "kind": zone.kind, "promisable": zone.promisable,
                        "on_hand": str(stock["on_hand"]), "open_tasks": tasks}}


def _evaluate_product(session: Session, *, scope, entity_id: int, changes: dict) -> dict:
    product = _load(session, Product, entity_id, scope, warehouse_scoped=False)
    if not scope.is_global and product.owner_id is not None \
            and product.owner_id not in scope.owner_ids:
        raise PermissionDenied("product outside the authorised scope")

    new_weight = (None if "unit_net_weight_kg" not in changes
                  else dec(changes["unit_net_weight_kg"], field="unit_net_weight_kg"))
    new_volume = (None if "unit_volume_l" not in changes
                  else dec(changes["unit_volume_l"], field="unit_volume_l"))
    blockers: list[dict] = []
    warnings: list[dict] = []

    holdings = session.execute(
        select(StockBalance.location_id, func.sum(StockBalance.on_hand))
        .join(InventoryIdentity, InventoryIdentity.id == StockBalance.identity_id)
        .where(InventoryIdentity.product_id == product.id, StockBalance.on_hand > 0)
        .group_by(StockBalance.location_id)).all()

    for location_id, qty in holdings:
        location = session.get(Location, location_id)
        if location is None:
            continue
        occupancy = resource_service.location_occupancy(session, location)
        if new_weight is not None and location.max_weight is not None:
            raw_current = occupancy.get("occupied_weight_kg")
            current_weight = None if raw_current is None else Decimal(str(raw_current))
            if current_weight is None:
                blockers.append(_check(
                    "product.weight_unknown_other_stock",
                    f"库位 {location.code} 有无法计算重量的库存，不能判断新单位重量是否安全"))
            else:
                # The occupancy already contains this product at its *current* weight; replace
                # its share so the comparison is about the new fact, not double counting.
                delta = (new_weight - (product.unit_net_weight_kg or Decimal(0))) * Decimal(qty)
                projected = Decimal(str(current_weight)) + delta
                if projected > location.max_weight:
                    blockers.append(_check(
                        "product.weight_exceeds_location",
                        f"库位 {location.code} 承重上限 {location.max_weight} kg，"
                        f"按新单位重量将达 {projected} kg"))
        if new_volume is not None and location.capacity_uom in (None, "L") \
                and location.capacity is not None and new_volume is not None:
            raw_volume_current = occupancy.get("occupied_volume_l")
            current_volume = (None if raw_volume_current is None
                              else Decimal(str(raw_volume_current)))
            if current_volume is not None:
                delta = (new_volume - (product.unit_volume_l or Decimal(0))) * Decimal(qty)
                projected = Decimal(str(current_volume)) + delta
                if projected > location.capacity:
                    blockers.append(_check(
                        "product.volume_exceeds_location",
                        f"库位 {location.code} 容积 {location.capacity} L，"
                        f"按新单位体积将达 {projected} L"))

    if "category" in changes and changes["category"]:
        from factoryflow.services.definition_service import assert_code_usable

        assert_code_usable(session, group="product.category",
                           code=str(changes["category"]), what="物料分类")
        restrictions = session.execute(
            select(LocationRestriction, Location)
            .join(Location, Location.id == LocationRestriction.location_id)
            .where(LocationRestriction.kind == "product_category")).all()
        affected = [location.code for restriction, location in restrictions
                    if restriction.ref_code != str(changes["category"])
                    and location.id in [row[0] for row in holdings]]
        if affected:
            # A fixed location that only accepts another category would hold goods it forbids:
            # that is an illegal state, not a note (P0007 review §1).
            blockers.append(_check(
                "product.category_fixed_locations",
                "该物料现存于限定分类的固定库位：" + "、".join(sorted(set(affected))[:3]),
                fix="先把库存移出这些固定库位，或保留原分类"))

    return {"entity": "product", "id": product.id, "allowed": not blockers,
            "blockers": blockers, "warnings": warnings,
            "expected_version": int(getattr(product, "version", 0) or 0),
            "current": {"sku": product.sku,
                        "unit_net_weight_kg": None if product.unit_net_weight_kg is None
                        else str(product.unit_net_weight_kg),
                        "unit_volume_l": None if product.unit_volume_l is None
                        else str(product.unit_volume_l),
                        "category": getattr(product, "category", None),
                        "holdings": [{"location_id": row[0], "on_hand": str(row[1])}
                                     for row in holdings]}}


def _evaluate_location_type(session: Session, *, scope, entity_id: int,
                            changes: dict) -> dict:
    """A location type carries behaviour for every location that names it.

    Its kind must stay consistent with those locations, and a type that stops being allocatable
    or is retired cannot still hold stock or be the target of an open task.
    """
    location_type = session.get(LocationType, int(entity_id))
    if location_type is None:
        raise NotFoundError(f"unknown location type {entity_id}")
    query = select(Location).where(Location.location_type_id == location_type.id)
    if not scope.is_global:
        query = query.where(Location.warehouse_id.in_(sorted(scope.warehouse_ids) or [-1]))
    locations = session.scalars(query.order_by(Location.id)).all()
    location_ids = [row.id for row in locations]
    stock = _stock_summary(session, location_ids=location_ids)
    tasks = _active_tasks(session, location_ids=location_ids)
    blockers: list[dict] = []
    warnings: list[dict] = []

    if "kind" in changes:
        new_kind = str(changes["kind"])
        from factoryflow.services import masterdata_service

        masterdata_service.assert_location_kind(new_kind)
        mismatched = [row for row in locations if row.kind != new_kind]
        if mismatched:
            blockers.append(_check(
                "location_type.locations_mismatch",
                f"这些库位仍按 {mismatched[0].kind} 使用该类型：" +
                "、".join(sorted(row.code for row in mismatched)[:3]),
                fix="先把这些库位改成新类型或另建类型"))

    if str(changes.get("allocatable", True)) in ("False", "0", "false") and stock["on_hand"] > 0:
        blockers.append(_check(
            "location_type.not_allocatable_with_stock",
            f"该类型下仍有 {stock['on_hand']} 的库存",
            fix="先把库存移出这些库位"))
    if str(changes.get("status", "active")) == "disabled" and (stock["on_hand"] > 0 or tasks):
        blockers.append(_check(
            "location_type.in_use",
            f"该类型下仍有 {stock['on_hand']} 库存或 {len(tasks)} 个未完成任务",
            fix="先清空并完成相关任务"))

    return {"entity": "location_type", "id": location_type.id, "allowed": not blockers,
            "blockers": blockers, "warnings": warnings,
            "expected_version": int(getattr(location_type, "version", 0) or 0),
            "current": {"code": location_type.code, "kind": location_type.kind,
                        "allocatable": location_type.allocatable,
                        "active": location_type.active,
                        "locations": len(locations), "on_hand": str(stock["on_hand"])}}


def _evaluate_hu_type(session: Session, *, scope, entity_id: int, changes: dict) -> dict:
    hu_type = session.get(HuType, int(entity_id))
    if hu_type is None:
        raise NotFoundError(f"unknown handling unit type {entity_id}")
    blockers: list[dict] = []
    warnings: list[dict] = []

    hus = session.scalars(select(HandlingUnit).where(
        HandlingUnit.hu_type == hu_type.code)).all()
    if not scope.is_global:
        hus = [row for row in hus if row.warehouse_id in scope.warehouse_ids]

    if "mixing_policy" in changes:
        policy = str(changes["mixing_policy"])
        from factoryflow.services.equipment_service import POLICIES

        if policy not in POLICIES:
            raise ValidationError(f"unknown mixing policy {policy!r}",
                                  details={"allowed": list(POLICIES)})
        if policy == "SINGLE_IDENTITY":
            for hu in hus:
                products = session.execute(
                    select(func.count(func.distinct(InventoryIdentity.product_id)),
                           func.count(func.distinct(InventoryIdentity.lot_id)))
                    .join(StockBalance, StockBalance.identity_id == InventoryIdentity.id)
                    .where(InventoryIdentity.hu_id == hu.id,
                           StockBalance.on_hand > 0)).one()
                if int(products[0] or 0) > 1 or int(products[1] or 0) > 1:
                    blockers.append(_check(
                        "hu.mixing_in_use",
                        f"容器 {hu.code} 已装有多种物料或批次，不能改为单一库存身份",
                        fix="先清空该容器"))
                    break

    if str(changes.get("status", "active")) == "disabled":
        loaded = [hu for hu in hus if getattr(hu, "status", "active") == "active"]
        if loaded:
            blockers.append(_check(
                "hu.status_in_use",
                f"仍有 {len(loaded)} 个该类型的容器在使用中：" +
                "、".join(sorted(hu.code for hu in loaded)[:3]),
                fix="先停用或清空这些容器"))

    if "can_hold" in changes:
        allowed = changes["can_hold"]
        if allowed is None:
            raise ValidationError("can_hold must be a list; an empty list means nesting nothing")
        allowed_codes = {str(code) for code in allowed}
        children = session.scalars(select(HandlingUnit).where(
            HandlingUnit.parent_hu_id.in_([hu.id for hu in hus]))).all() if hus else []
        for child in children:
            if (child.hu_type or "") not in allowed_codes:
                blockers.append(_check(
                    "hu.children_not_allowed",
                    f"容器类型 {hu_type.code} 已嵌套 {child.code}（{child.hu_type}），"
                    "新的可容纳规则不允许它",
                    fix="先解除嵌套"))
                break

    return {"entity": "hu_type", "id": hu_type.id, "allowed": not blockers,
            "blockers": blockers, "warnings": warnings,
            "expected_version": int(getattr(hu_type, "version", 0) or 0),
            "current": {"code": hu_type.code, "mixing_policy": hu_type.mixing_policy,
                        "can_hold": hu_type.can_hold, "hus_in_scope": len(hus)}}
