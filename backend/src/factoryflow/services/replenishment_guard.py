"""按补货策略和实际任务同时限域。列表先按仓库货主限定再计数。"""
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, or_, select

from factoryflow.domain.masterdata import Owner, ReplenishmentRule as Rule
from factoryflow.domain.models import InventoryIdentity, Location, Product
from factoryflow.domain.task import WarehouseTask as Task
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.services.locked_access import require_current
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.security.authorization import authorize_task
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock


def _rule(session, scope, key):
    rule = session.get(Rule, key) if key else None
    if rule is None:
        raise ScopeViolation("未找到可操作的补货策略。")
    scope.assert_warehouse(rule.warehouse_id)
    scope.assert_owner(rule.owner_id)
    return rule


def _numbers(payload):
    for field in ("qty", "min_level", "target_level", "safety_stock", "batch_qty"):
        if field not in payload:
            continue
        try:
            value = Decimal(payload[field])
            if (not value.is_finite() or value < 0 or value >= 10**16 or value.as_tuple().exponent < -4
                    or (not value and field in ("qty", "batch_qty", "target_level"))):
                raise InvalidOperation
        except InvalidOperation as exc:
            raise ValidationError("请核对水位、批量及数量，最多四位小数。") from exc


def _task(session, scope, rule, task):
    if (not task or task.warehouse_id != rule.warehouse_id or task.source_type != "replenishment_rule"
            or task.source_id != str(rule.id) or task.kind not in ("replenish", "relocation")):
        raise ScopeViolation("任务来源与补货策略不符。")
    authorize_task(session, scope, task)
    params = task.params or {}
    if len(task.lines) != 1:
        raise ScopeViolation("补货任务实物明细不完整。")
    line = task.lines[0]
    identity = session.get(InventoryIdentity, line.identity_id)
    back = task.kind == "relocation"
    source = rule.to_location_id if back else rule.from_location_id
    target = rule.from_location_id if back else rule.to_location_id
    if (not identity or identity.owner_id != rule.owner_id or identity.product_id != rule.product_id
            or line.product_id != rule.product_id or line.uom != rule.uom or identity.uom != line.uom
            or line.hu_id != identity.hu_id or (source and source != line.from_location_id)
            or line.suggested_location_id != target or target == line.from_location_id
            or params.get("rule_id") != rule.id or params.get("owner_id") != rule.owner_id
            or params.get("product_id") != rule.product_id or params.get("identity_id") != line.identity_id
            or params.get("from_location_id") != line.from_location_id
            or params.get("to_location_id") != target or params.get("uom") != line.uom
            or back != (params.get("direction") == "put_back")):
        raise ScopeViolation("任务实物或库位与补货策略不符。")
    return line


READ = ("task.read", "stock.read")
POST = (*READ, "task.execute", "task.post")


def rights(action, *, legacy=True):
    needed = {"task.write"} if legacy else set()
    if action in ("create_rule","set_rule_enabled"):
        needed.add("strategy.manage")
    if action == "confirm_task":
        needed.update(POST)
    if action in ("list_tasks","list_rules"):
        needed.update(READ)
    return needed


def subject(session, data):
    if data["action"] == "create_rule":
        return data["warehouse_id"], data["owner_id"]
    key = data.get("rule_id")
    if data["action"] in ("confirm_task","cancel_task","cancel_put_back"):
        task = session.get(Task, data["task_id"])
        key = task.params["rule_id"]
    rule = session.get(Rule,key)
    return rule.warehouse_id,rule.owner_id


def guard(session, scope, context, payload, *, legacy=True):
    action = payload["action"]
    needed = rights(action,legacy=legacy)
    context.require_permissions(needed)
    if action=="confirm_task" and (context.delegation or context.principal.principal_type.value!="user"):
        raise PermissionDenied("实物交接须由现场人员确认。")
    create = action == "create_rule"
    task_action = action in ("confirm_task", "cancel_task", "cancel_put_back")
    required = {
        "create_rule": ("warehouse_id", "owner_id", "product_id", "to_location_id", "min_level", "target_level"),
        "set_rule_enabled": ("enabled",), "return_to_reserve": ("qty",), "create_task": ("qty",),
    }
    if any(k not in payload for k in required.get(action, ())):
        raise ValidationError("请补全策略、数量和库位。")
    _numbers(payload)
    key = payload.get("rule_id")
    if task_action:
        task = session.get(Task, payload["task_id"]) if payload.get("task_id") else None
        if task is None or task.source_type != "replenishment_rule":
            raise ScopeViolation("未找到可操作的补货任务。")
        scope.assert_warehouse(task.warehouse_id)
        linked = (task.params or {}).get("rule_id")
        if type(linked) is not int or (key is not None and linked != key):
            raise ScopeViolation("任务与所选策略不符。")
        key = linked
    if create:
        wh, owner = payload["warehouse_id"], payload["owner_id"]
        scope.assert_warehouse(wh)
        scope.assert_owner(owner)
    else:
        rule = _rule(session, scope, key)
        wh, owner = rule.warehouse_id, rule.owner_id
    if payload.get("warehouse_id", wh) != wh or payload.get("owner_id", owner) != owner:
        raise ScopeViolation("所选范围与策略不一致。")
    if action != "list_tasks":
        acquire_admin_lock(session)
        acquire_scope_lock(session, wh)
        session.flush()
        session.expire_all()
        require_current(session,context,needed,wh,owner)
    if not create:
        rule = _rule(session, scope, key)
        if (rule.warehouse_id, rule.owner_id) != (wh, owner):
            raise ScopeViolation("策略范围已变化。")
        if task_action:
            task = session.get(Task, payload["task_id"])
            line = _task(session, scope, rule, task)
            if action == "confirm_task":
                if task.assigned_to and task.assigned_to != context.principal.principal_id:
                    raise PermissionDenied("请由已分派人员确认，交接须先办理改派。")
                if not legacy and (
                    payload["task_no"] != task.task_no or Decimal(payload["qty"]) != line.qty
                    or payload["source"] != _code(session,wh,line.from_location_id)
                    or payload["target"] != _code(session,wh,line.suggested_location_id)
                ):
                    raise ConflictError("交接任务、库位或数量已变化，请核实实物并刷新。")
        if action in ("list_tasks", "cancel_task", "cancel_put_back"):
            product = session.get(Product, rule.product_id)
            if product is None:
                raise ScopeViolation("策略物料不存在。")
            scope.assert_owner(product.owner_id)
            return rule
    product = session.get(Product, payload["product_id"] if create else rule.product_id)
    if not product or (create and product.owner_id not in (None, owner)):
        raise ScopeViolation("物料不属于该货主。")
    scope.assert_owner(product.owner_id)
    if not product.active and not (action == "set_rule_enabled" and not payload["enabled"]):
        raise ConflictError("物料已停用，请先核实。")
    if not product.decimals_allowed:
        for field in ("qty", "batch_qty", "target_level", "min_level", "safety_stock"):
            if field in payload and Decimal(payload[field]) % 1:
                raise ValidationError("该物料按整数件管理。")
    if create:
        if payload.get("uom", "EA") != product.uom:
            raise ValidationError("请按物料基本单位配置补货。")
        if payload.get("from_location_id") == payload["to_location_id"]:
            raise ValidationError("来源与目标库位不能相同。")
        locations = [payload.get("from_location_id"), payload["to_location_id"]]
    else:
        locations = [rule.from_location_id, rule.to_location_id]
    for location_id in locations:
        if location_id is None:
            continue
        location = session.get(Location, location_id)
        if not location or location.warehouse_id != wh:
            raise ScopeViolation("库位不属于该仓库。")
        if not location.active and action != "set_rule_enabled":
            raise ConflictError("请核对已停用的库位。")
    return None if create else rule


def _page(session, stmt, payload):
    total = session.scalar(select(func.count()).select_from(stmt.subquery()))
    if "limit" in payload or "offset" in payload:
        stmt = stmt.offset(payload.get("offset", 0)).limit(payload.get("limit", 25))
    return total, session.scalars(stmt).all()


def rules(session, scope, payload):
    wh = payload.get("warehouse_id")
    if not wh:
        raise ValidationError("请先选择仓库。")
    scope.assert_warehouse(wh)
    stmt = select(Rule).join(Product, Product.id == Rule.product_id).join(Owner, Owner.id == Rule.owner_id).where(
        Rule.warehouse_id == wh)
    if not scope.is_global:
        stmt = stmt.where(Rule.owner_id.in_(scope.owner_ids),
                          or_(Product.owner_id.is_(None), Product.owner_id.in_(scope.owner_ids)))
    if payload.get("owner_id"):
        scope.assert_owner(payload["owner_id"])
        stmt = stmt.where(Rule.owner_id == payload["owner_id"])
    if payload.get("rule_id"):
        stmt = stmt.where(Rule.id == payload["rule_id"])
    if payload.get("search"):
        term = payload["search"].strip()
        stmt = stmt.where(or_(Product.sku.icontains(term, autoescape=True),
                              Product.name.icontains(term, autoescape=True),
                              Owner.code.icontains(term, autoescape=True),
                              Rule.to_location_id.in_(select(Location.id).where(
                                  Location.warehouse_id == wh, Location.code.icontains(term, autoescape=True)))))
    total, selected = _page(session, stmt.order_by(Rule.id.desc()), payload)
    rows = []
    for rule in selected:
        rows.append(dict(id=rule.id, product_id=rule.product_id, sku=session.get(Product, rule.product_id).sku,
                         owner_code=session.get(Owner, rule.owner_id).code, uom=rule.uom,
                         to_location_id=rule.to_location_id, target=_code(session, wh, rule.to_location_id),
                         source=_code(session, wh, rule.from_location_id), enabled=rule.enabled,
                         min_level=str(rule.min_level), target_level=str(rule.target_level),
                         safety_stock=str(rule.safety_stock), batch_qty=str(rule.batch_qty) if rule.batch_qty else None))
    return dict(action="list_rules", rows=rows, total=total, task={})


def _code(session, wh, location_id):
    if location_id is None:
        return None
    loc = session.get(Location, location_id)
    if not loc or loc.warehouse_id != wh:
        raise ScopeViolation("库位不属于该仓库。")
    return loc.code


def tasks(session, scope, rule, payload):
    stmt = select(Task).where(Task.warehouse_id == rule.warehouse_id, Task.source_type == "replenishment_rule",
                              Task.source_id == str(rule.id)).order_by(Task.id.desc())
    total, selected = _page(session, stmt, payload)
    rows = []
    for task in selected:
        line = _task(session, scope, rule, task)
        rows.append(dict(task_id=task.id, task_no=task.task_no, kind=task.kind,
                         state=task.state, assigned_to=task.assigned_to, params=task.params, qty=str(line.qty), uom=line.uom,
                         source=_code(session, rule.warehouse_id, line.from_location_id),
                         target=_code(session, rule.warehouse_id, line.suggested_location_id)))
    return dict(action="list_tasks", rows=rows, total=total)
