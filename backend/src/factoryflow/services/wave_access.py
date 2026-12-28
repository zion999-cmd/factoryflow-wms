"""Resolve wave ownership before touching members, including command replay."""

from datetime import datetime, timezone
from sqlalchemy import select
from factoryflow.domain.masterdata import Owner, Wave, WaveOrder, Zone
from factoryflow.domain.models import Location, Warehouse
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.errors import ValidationError
from factoryflow.identity import (
    AppPrincipal,
    UserSession,
    active_delegation,
    principal_permissions,
    principal_scopes,
)
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import authorize_outbound_resources
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

READS = {"history", "preview", "progress", "zone_tasks", "work_groups"}


def required(action):
    base = {"outbound.write", "outbound.read"}
    if action in {"progress","zone_tasks","work_groups"}:
        base.add("task.read")
    return base | {
        "release": {"outbound.allocate", "outbound.reserve", "task.write"},
        "generate_zone_tasks": {"task.write"},
        "cancel": {"outbound.cancel", "outbound.reserve", "task.write"},
    }.get(action, set())


def _target(db, scope, data):
    if data["action"] in ("create", "auto_group"):
        if (
            not data.get("wave_no", "").strip()
            or not data.get("warehouse_id")
            or not data.get("owner_id")
            or "wave_id" in data
        ):
            raise ValidationError("请填写波次号、仓库与货主。")
        wh, owner = data["warehouse_id"], data["owner_id"]
    else:
        if not data.get("wave_id"):
            raise ValidationError("请先选定波次。")
        wave = db.get(Wave, data["wave_id"])
        if wave is None:
            raise ScopeViolation()
        wh, owner = wave.warehouse_id, wave.owner_id
        if data.get("warehouse_id", wh) != wh or data.get("owner_id", owner) != owner:
            raise ScopeViolation()
    scope.assert_warehouse(wh)
    scope.assert_owner(owner)
    return wh, owner


def _current(db, context, rights, wh, owner):
    # Re-check both ends of a delegated command after waiting, never widen the snapshot.
    code = context.principal.principal_id
    actors = [code]
    delegated = context.delegation
    if delegated:
        grant = active_delegation(db, agent_code=code)
        if not grant or (grant.id, grant.delegator_code) != (
            delegated.delegation_id,
            delegated.delegator_id,
        ):
            raise PermissionDenied("当前委托已变化。")
        actors.append(delegated.delegator_id)
    for name in actors:
        actor = db.scalar(select(AppPrincipal).filter_by(code=name, status="active"))
        if not actor or not rights <= (current := principal_permissions(db, actor)):
            raise PermissionDenied("当前出库或派工授权已变化。")
        warehouses, owners = principal_scopes(db, actor)
        if "*.global" not in current and (wh not in warehouses or owner not in owners):
            raise ScopeViolation()
        if name == code and not db.scalar(
            select(UserSession.id)
            .filter_by(
                session_id=context.session_id, principal_id=actor.id, revoked_at=None
            )
            .where(UserSession.expires_at > datetime.now(timezone.utc))
        ):
            raise PermissionDenied("会话已失效，请重新登录。")


def check(db, scope, context, data):
    action = data["action"]
    rights = required(action)
    context.require_permissions(rights)
    wh, owner = _target(db, scope, data)
    if action not in READS:
        acquire_admin_lock(db)
        acquire_scope_lock(db, wh)
        db.expire_all()
        _current(db, context, rights, wh, owner)
        if _target(db, scope, data) != (wh, owner):
            raise ScopeViolation()
    if not db.get(Warehouse, wh) or not db.get(Owner, owner):
        raise ScopeViolation()
    if action == "release" and not data.get("staging_location_id"):
        raise ValidationError("请选择出库暂存位。")
    if "staging_location_id" in data:
        stage = db.get(Location, data["staging_location_id"])
        if not stage or stage.warehouse_id != wh:
            raise ScopeViolation()
    params = data.get("params", {})
    if set(params) - {"limit", "zone_ids"} or params and action != "auto_group":
        raise ValidationError("自动分组仅支持数量上限和库区。")
    zones = params.get("zone_ids", [])
    if not isinstance(zones, list) or any(type(z) is not int for z in zones):
        raise ValidationError("请核对库区。")
    for z in set(zones + ([data["zone_id"]] if "zone_id" in data else [])):
        zone = db.get(Zone, z)
        if not zone or zone.warehouse_id != wh:
            raise ScopeViolation()
    ids = data.get("order_ids", [])
    if action == "add_orders" and (not ids or len(ids) != len(set(ids))):
        raise ValidationError("请选择不同的出库需求。")
    if action == "remove_order" and not data.get("order_id"):
        raise ValidationError("请选择要移出的出库需求。")
    targets = set(ids)
    if "order_id" in data:
        targets.add(data["order_id"])
    if "wave_id" in data:
        targets.update(
            db.scalars(select(WaveOrder.order_id).filter_by(wave_id=data["wave_id"]))
        )
    for oid in sorted(targets):
        order = db.get(OutboundOrder, oid)
        if not order or (order.warehouse_id, order.owner_id) != (wh, owner):
            raise ScopeViolation()
        if action in ("release", "cancel", "generate_zone_tasks"):
            authorize_outbound_resources(db, scope, order_id=oid)
