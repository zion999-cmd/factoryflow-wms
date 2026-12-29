"""Owner/SKU preferences inside the existing legal putaway and sales allocation order."""

from sqlalchemy import select, func
from factoryflow.audit.security import audit_business
from factoryflow.domain.masterdata import StrategyConfig, Zone, Workstation
from factoryflow.domain.models import Product, Location
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.security import ScopeViolation
from factoryflow.services import space_service

KEYS = ("putaway_zone", "pick_zone")


def _stored(db, warehouse_id, owner_id, product_id):
    if owner_id is None:
        return None
    return db.scalar(
        select(StrategyConfig).filter_by(
            warehouse_id=warehouse_id,
            owner_id=owner_id,
            code=f"warehouse-route:{product_id}",
        )
    )


def preference(db, wh, owner, product, key, *, evidence=None):
    row = _stored(db, wh, owner, product)
    if not row or not row.enabled or not row.params.get(key):
        return None
    zone = db.get(Zone, row.params[key])
    if zone and zone.warehouse_id == wh and zone.active and zone.promisable:
        if evidence is not None:
            evidence.update(version=row.version, zone=zone.code)
        return zone
    return None


def view(db, ids, product_id):
    row = _stored(db, **ids, product_id=product_id)
    result = dict(
        **ids,
        product_id=product_id,
        sku=db.get(Product, product_id).sku,
        enabled=bool(row and row.enabled),
        version=row.version if row else 0,
    )
    for key in KEYS:
        value = row.params.get(key) if row else None
        z = db.get(Zone, value) if value else None
        if value and (not z or z.warehouse_id != ids["warehouse_id"]):
            raise ScopeViolation("路由区域归属需核实。")
        result[key] = (
            dict(id=z.id, code=z.code, active=z.active and z.promisable) if z else None
        )
    return result


def preview(db, ids, data):
    product_id = data["product_id"]
    row = _stored(db, **ids, product_id=product_id)
    before = view(db, ids, product_id)
    if before["version"] != data["expected_version"]:
        raise ConflictError("路由已由其他人更新，请刷新核对。")
    if not data["enabled"]:
        if not row or not row.enabled or any(k in data for k in KEYS):
            raise ValidationError("停用只针对当前有效路由，原区域保留。")
        params = dict(row.params)
    else:
        if not db.get(Product, product_id).active or not any(k in data for k in KEYS):
            raise ValidationError("请选择启用物料和至少一种优先区。")
        params = {}
        for key in KEYS:
            if key not in data:
                continue
            zone = db.get(Zone, data[key])
            if not zone or zone.warehouse_id != ids["warehouse_id"]:
                raise ScopeViolation("请选择本仓区域。")
            if not zone.active or not zone.promisable:
                raise ConflictError("请核实区域启用状态和可分配属性。")
            params[key] = zone.id
    after = dict(before, enabled=data["enabled"], version=before["version"] + 1)
    if data["enabled"]:
        for key in KEYS:
            zone = db.get(Zone, params[key]) if key in params else None
            after[key] = dict(id=zone.id, code=zone.code, active=True) if zone else None
    return before, after, params


def configure(db, ids, actor, data, *, proof=None):
    product_id = data["product_id"]
    before, after, params = preview(db, ids, data)
    row = _stored(db, **ids, product_id=product_id)
    if row is None:
        row = StrategyConfig(**ids, code=f"warehouse-route:{product_id}")
        db.add(row)
    row.params = params
    row.enabled = after["enabled"]
    row.version = after["version"]
    db.flush()
    result = view(db, ids, product_id)
    from factoryflow.services import strategy_evidence
    strategy_evidence.record(db, "route_history", ids, actor, {"previous": before, **(proof or {})},
                             result, product_id=product_id)
    audit_business(
        db,
        action="warehouse.route_changed",
        entity="strategy_config",
        entity_id=str(row.id),
        actor=actor,
        metadata={"before": before, "after": result, **(proof or {})},
    )
    return result


def stations(db, wh, data):
    stmt = select(Workstation).where(Workstation.warehouse_id == wh)
    if data.get("search"):
        stmt = stmt.where(Workstation.code.icontains(data["search"], autoescape=True))
    location = None
    if "location_id" in data:
        location = db.get(Location, data["location_id"])
        if not location or location.warehouse_id != wh:
            raise ScopeViolation("库位不属本仓。")
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = []
    for station in db.scalars(
        stmt.order_by(Workstation.code)
        .limit(data.get("limit", 10))
        .offset(data.get("offset", 0))
    ):
        distance = (
            space_service.distance(
                db,
                warehouse_id=wh,
                from_ref=location.code,
                to_kind="workstation",
                to_ref=station.code,
            )
            if location
            else None
        )
        rows.append(
            dict(
                code=station.code,
                name=station.name,
                kind=station.kind,
                active=station.active,
                distance=distance,
            )
        )
    return dict(rows=rows, total=total, location=location.code if location else None)
