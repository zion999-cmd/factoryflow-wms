"""按真实任务范围查找和复核执行人，不创建第二套人员或设备主数据。"""
from sqlalchemy import func, select

from factoryflow.domain.models import InventoryIdentity, Location
from factoryflow.domain.task import WarehouseTask
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import (
    AppOwnerScope, AppPrincipal, AppPrincipalRole, AppRole, AppRolePermission, AppWarehouseScope,
)
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import authorize_task
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock


def _dimensions(db, task, scope):
    authorize_task(db, scope, task)
    owners = {db.get(InventoryIdentity, line.identity_id).owner_id for line in task.lines}
    warehouses = {task.warehouse_id}
    for line in task.lines:
        for lid in (line.from_location_id, line.suggested_location_id, line.actual_to_location_id):
            if lid:
                warehouses.add(db.get(Location, lid).warehouse_id)
    if not owners or None in owners:
        raise ScopeViolation("任务实物归属未核清。")
    return warehouses, owners


def _grant(permission):
    return AppPrincipal.id.in_(select(AppPrincipalRole.principal_id)
            .join(AppRole, AppRole.id == AppPrincipalRole.role_id)
            .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
            .where(AppRole.active.is_(True), AppRolePermission.permission == permission))

def candidates_per_owner(warehouse, owners, required):
    """Authorised pairs for a set of owners, without requiring one person for all owners."""
    from factoryflow.domain.masterdata import Owner
    from sqlalchemy import true
    local = select(AppOwnerScope.id).where(
        AppOwnerScope.owner_id == Owner.id, AppOwnerScope.principal_id == AppPrincipal.id).exists()
    return (_allowed({warehouse}, set(), required)
            .with_only_columns(Owner.id,AppPrincipal.id)
            .select_from(AppPrincipal).join(Owner,true())
            .where(Owner.id.in_(owners), _grant("*.global") | local))


def _allowed(warehouses, owners, required):
    scope = [AppPrincipal.id.in_(select(AppWarehouseScope.principal_id).where(
        AppWarehouseScope.warehouse_id == wh)) for wh in warehouses]
    scope.extend(AppPrincipal.id.in_(select(AppOwnerScope.principal_id).where(
        AppOwnerScope.owner_id == owner)) for owner in owners)
    from sqlalchemy import and_
    return select(AppPrincipal.id, AppPrincipal.code, AppPrincipal.display_name).where(
        AppPrincipal.kind == "user", AppPrincipal.status == "active",
        AppPrincipal.locked_until.is_(None) | (AppPrincipal.locked_until <= func.now()),
        *(_grant(permission) for permission in required), _grant("*.global") | and_(*scope))


def _people(task, dimensions):
    permissions = {"task.execute", "task.read"}
    if task.kind == "pick":
        permissions.add("task.post")
    return _allowed(*dimensions, permissions)


def page(db, scope, context, data):
    if not context or not {"task.write", "task.execute"}.intersection(context.permissions):
        raise PermissionDenied("需要任务分派或接管权限。")
    task = db.get(WarehouseTask, data["task_id"])
    if not task or task.kind == "production":
        raise ScopeViolation("请选择可分派的仓储任务。")
    q = _people(task, _dimensions(db, task, scope))
    term = data.get("search", "").strip()
    if term:
        q = q.where(AppPrincipal.code.icontains(term, autoescape=True)
                    | AppPrincipal.display_name.icontains(term, autoescape=True))
    if "account_id" in data:
        q = q.where(AppPrincipal.id == data["account_id"])
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.execute(q.order_by(AppPrincipal.code).offset(data.get("offset", 0)).limit(data.get("limit", 20)))
    return {"rows": [{"id": i, "code": code, "name": name} for i, code, name in rows], "total": total}


def validate(db, scope, task, context, payload, *, takeover):
    """The code stays the D0004 execution label. An account binding is checked independently."""
    key = "to_actor" if takeover else "assignee"
    code = (payload.get(key) or "").strip()
    if not code or code != payload.get(key):
        raise ValidationError("请核对执行人标识。")
    before = _dimensions(db, task, scope)
    db.flush()
    acquire_admin_lock(db)
    for wh in sorted(before[0]):
        acquire_scope_lock(db, wh)
    db.expire_all()
    if before != _dimensions(db, task, scope) or task.kind == "production":
        raise ConflictError("任务范围已改变，请重新核对。")
    person_id = payload.get("account_id")
    if context and not context.delegation and context.principal.principal_type.value == "user" and (
            context.principal.issuer != "static-token"):
        required = {"task.execute" if takeover else "task.write"}
        if person_id:
            required.add("task.read")
        if not db.execute(_allowed(*before, required).where(
                AppPrincipal.code == context.principal.principal_id)).first():
            raise PermissionDenied("岗位权限或数据范围已变化。")
    if takeover and payload.get("from_actor") and payload["from_actor"] != task.assigned_to:
        raise ConflictError("任务已交接，请刷新当前执行人。")
    if person_id:
        if "expected_assignee" not in payload or task.assigned_to != payload["expected_assignee"]:
            raise ConflictError("原执行人已变化，请重新核对。")
        if takeover and not (payload.get("reason") or "").strip():
            raise ValidationError("请填写现场交接原因。")
        if not takeover and task.state not in ("created", "assigned"):
            raise ConflictError("已开始任务请办理人工接管。")
    # Named accounts cannot be passed as unchecked external identifiers.
    if person_id or db.scalar(select(AppPrincipal.id).where(
            AppPrincipal.kind == "user", AppPrincipal.code == code)):
        q = _people(task, before).where(AppPrincipal.code == code)
        if person_id:
            q = q.where(AppPrincipal.id == person_id)
        if not db.execute(q).first():
            raise ScopeViolation("执行人不可用或无法覆盖整单，请重新选择。")
