"""Resolve the whole warehouse resource set before editing and again under lock."""

from sqlalchemy import select

from factoryflow.domain.masterdata import Aisle, Rack, Workstation, Zone
from factoryflow.domain.models import Location, Warehouse
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import AppPrincipal, principal_permissions, principal_scopes
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services.locks import (
    acquire_admin_lock,
    acquire_config_lock,
    acquire_scope_lock,
)

REQUIRED = {
    "create_aisle": ("warehouse_id", "code"),
    "create_rack": ("aisle_id", "code"),
    "create_workstation": ("warehouse_id", "code", "kind"),
    "place_location": ("location_id",),
    "set_physical": ("location_id",),
    "add_restriction": ("location_id", "restriction_kind"),
    "set_coordinates": ("location_id",),
    "set_zone_space": ("zone_id",),
    "set_active": ("warehouse_id", "entity", "code", "active"),
    "create_layout": ("warehouse_id", "version"),
    "activate_layout": ("warehouse_id", "version"),
    "set_distance": ("warehouse_id", "from_ref", "to_ref", "distance_m"),
    "distance": ("warehouse_id", "from_ref", "to_ref"),
    "euclidean": ("warehouse_id", "from_ref", "to_ref"),
}


def _warehouse(db, scope, data):
    action = data["action"]
    if any(k not in data for k in REQUIRED.get(action, ("warehouse_id",))):
        raise ValidationError("请补齐仓库和操作对象，启停须明确状态。")
    if action in ("create_aisle", "create_rack", "create_workstation") and not (
        0 < len(data["code"].strip()) <= 32
    ):
        raise ValidationError("资源编码须为 1 至 32 个字符。")
    places = set()
    if "warehouse_id" in data:
        places.add(data["warehouse_id"])
    locations = data.get("location_ids", [])
    if len(locations) != len(set(locations)):
        raise ValidationError("工位映射库位不能重复。")
    if "location_id" in data:
        locations = [*locations, data["location_id"]]
    if locations:
        rows = db.scalars(
            select(Location.warehouse_id).where(Location.id.in_(locations))
        ).all()
        if len(rows) != len(set(locations)):
            raise ScopeViolation("请核实所有库位。")
        places.update(rows)
    for key, cls in (("zone_id", Zone), ("aisle_id", Aisle)):
        if key in data:
            places.add(db.scalar(select(cls.warehouse_id).where(cls.id == data[key])))
    if "rack_id" in data:
        places.add(
            db.scalar(
                select(Aisle.warehouse_id).join(Rack).where(Rack.id == data["rack_id"])
            )
        )
    if None in places or len(places) != 1:
        raise ScopeViolation("作业对象必须属于同一授权仓库。")
    wh = places.pop()
    scope.assert_warehouse(wh)
    return wh


def check(db, scope, context, data):
    wh = _warehouse(db, scope, data)
    if data["action"] in {"model", "list", "distance", "euclidean"}:
        return
    if not context or context.delegation:
        raise PermissionDenied("仓库资源配置需要已认证的维护主体。")
    acquire_admin_lock(db)
    if data["action"] == "set_physical":
        acquire_config_lock(db)
    acquire_scope_lock(db, wh)
    db.expire_all()
    actor = db.scalar(
        select(AppPrincipal).where(
            AppPrincipal.code == context.principal.principal_id,
            AppPrincipal.status == "active",
        )
    )
    if not actor or "masterdata.write" not in principal_permissions(db, actor):
        raise PermissionDenied("当前主数据写权限已失效。")
    if (
        "*.global" not in principal_permissions(db, actor)
        and wh not in principal_scopes(db, actor)[0]
    ):
        raise ScopeViolation("仓库授权已变化。")
    if wh != _warehouse(db, scope, data) or not db.get(Warehouse, wh):
        raise ScopeViolation("仓库资源归属已变化。")
    if data["action"] == "set_distance":
        for prefix in ("from", "to"):
            kind = data.get(prefix + "_kind", "location")
            cls = {"location": Location, "zone": Zone, "workstation": Workstation}[kind]
            if not db.scalar(
                select(cls.id).where(
                    cls.warehouse_id == wh,
                    cls.code == data[prefix + "_ref"],
                    cls.active.is_(True),
                )
            ):
                raise ConflictError("距离起点与终点必须在本仓且启用。")
        from factoryflow.services import space_service
        from re import fullmatch

        if not fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,3})?", data["distance_m"]):
            raise ValidationError("请按米填写非负距离，最多三位小数。")
        if data.get("to_kind") == "workstation" or "expected_distance" in data:
            previous = space_service.distance(
                db,
                warehouse_id=wh,
                from_kind=data.get("from_kind", "location"),
                from_ref=data["from_ref"],
                to_kind=data.get("to_kind", "location"),
                to_ref=data["to_ref"],
            )
            if previous != data.get("expected_distance") and (
                previous["known"] or "expected_distance" in data
            ):
                raise ConflictError("工位距离已变化，请重新核对距离、类型和测量来源。")
