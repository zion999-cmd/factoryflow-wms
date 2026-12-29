"""Typed classifications. Never substitute a dictionary choice for operational evidence."""

from copy import deepcopy
from dataclasses import replace

# A specific action restricts a multi-purpose contract. None covers all its actions.
USES = {
    "CAP-IE-002": ("reason.freeze", "库存冻结", "freeze"),
    "CAP-IN-010": ("reason.receipt", "收货差异", None),
    "CAP-TASK-004": ("reason.exception", "任务异常", "exception"),
    "CAP-TASK-009": ("reason.cancel", "任务取消", None),
    "CAP-CNT-003": ("reason.count", "盘点差异", None),
    "CAP-RET-001": ("reason.return", "客户退货", None),
    "CAP-PROD-005": ("reason.production", "生产退料", "return"),
    "CAP-INC-003": ("reason.disposition", "异常判定", None),
}


def register(registry, contract):
    if contract.capability_id not in USES:
        return registry.register(contract)
    group, title, action = USES[contract.capability_id]
    source = deepcopy(contract.input_schema)
    target = deepcopy(contract.output_schema)
    fields = {
        "group": {"const": group},
        "code": {"type": "string", "minLength": 1, "maxLength": 64},
        "version": {"type": "integer", "minimum": 1},
    }
    ref = {
        "title": title + "原因分类",
        "description": "引用当前启用的企业定义，需主数据读取权及命令号。保留原始说明与证据。",
        "type": "object", "additionalProperties": False,
        "required": list(fields), "properties": fields,
    }
    if action:
        ref["x-action"] = action
    for form in source.get("oneOf", [source]):
        fixed = form["properties"].get("action", {}).get("const")
        if fixed is not None and fixed != action:
            continue
        form["properties"]["business_reason"] = ref
        if action:
            form.setdefault("allOf", []).append({
                "if": {"required": ["business_reason"]},
                "then": {"required": ["action"], "properties": {"action": {"const": action}}},
            })
    target["properties"]["business_reason"] = {
        **ref, "required": [*fields, "name"],
        "properties": {**fields, "name": {"type": "string", "minLength": 1}},
    }
    return registry.register(replace(contract, input_schema=source, output_schema=target))


def resolve(db, context, contract, payload):
    from sqlalchemy import select

    from factoryflow.domain.definitions import DefinitionItem
    from factoryflow.errors import ConflictError, ValidationError
    from factoryflow.security import PermissionDenied
    from factoryflow.services.locked_access import require_grants
    from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock

    if context is None or contract.capability_id not in USES:
        raise PermissionDenied("请使用有权读取业务原因的账号。")
    group, _, action = USES[contract.capability_id]
    ref = payload["business_reason"]
    if ref["group"] != group or (action and payload.get("action") != action):
        raise ValidationError("请选择适用于当前操作的原因分类。")
    required = {*contract.permissions, "masterdata.read"}
    context.require_permissions(required)
    if context.global_scope:
        required.add("*.global")
    acquire_admin_lock(db)
    acquire_config_lock(db)
    db.expire_all()
    item = db.scalar(
        select(DefinitionItem).filter_by(group_code=group, code=ref["code"])
        .with_for_update(read=True).execution_options(populate_existing=True)
    )
    require_grants(db, context, required, set(context.warehouse_ids), set(context.owner_ids))
    if not item or not item.active or item.version != ref["version"]:
        raise ConflictError("原因分类已变更、停用或不存在，请刷新后重新选择。")
    return dict(group=group, code=item.code, version=item.version, name=item.name)


def usage_rights(group):
    from factoryflow.errors import ValidationError
    from factoryflow.main import get_app_registry

    for key, (namespace, _, _) in USES.items():
        if group == namespace:
            return key, {"masterdata.read", *get_app_registry().get(key).permissions}
    raise ValidationError("请选择一类业务专用原因。")


def my_uses(db, context, payload, offset, limit):
    """Only the current principal and delegation. Filter original grants before count/page."""
    from sqlalchemy import and_, cast, func, or_, select
    from sqlalchemy.dialects.postgresql import JSONB

    from factoryflow.approvals import ApiCommand as C
    from factoryflow.errors import ValidationError
    from factoryflow.security import PermissionDenied
    from factoryflow.services.locked_access import require_grants

    group, code = payload.get("group"), payload.get("code")
    if not code:
        raise ValidationError("请选择业务原因。")
    if context is None:
        raise PermissionDenied("请使用本人账号读取。")
    key, rights = usage_rights(group)
    context.require_permissions(rights)
    wh, owners = sorted(context.warehouse_ids), sorted(context.owner_ids)
    require_grants(db, context, rights | ({"*.global"} if context.global_scope else set()),
                   set(wh), set(owners))
    delegated = context.delegation
    reason = C.result["business_reason"]
    stored = cast(C.required_permissions, JSONB)
    stmt = select(C.created_at, reason.label("reason")).where(
        C.principal_id == context.principal.principal_id,
        C.principal_type == context.principal.principal_type.value,
        C.delegated_by == getattr(delegated, "delegator_id", None),
        C.delegation_id == getattr(delegated, "delegation_id", None),
        C.capability_id == key, C.status == "succeeded",
        reason["group"].as_string() == group, reason["code"].as_string() == code,
        stored.contains(sorted(rights)), stored.contained_by(sorted(context.permissions)),
        func.json_typeof(C.warehouse_ids) == "array", func.json_typeof(C.owner_ids) == "array",
    )
    # A non-global command remains bound to its original explicit scopes.
    stmt = stmt.where(or_(
        and_(C.global_scope.is_(True), context.global_scope),
        and_(C.global_scope.is_(False), cast(C.warehouse_ids, JSONB).contained_by(wh),
             cast(C.owner_ids, JSONB).contained_by(owners)),
    ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(C.id.desc()).offset(offset).limit(limit))
    return dict(action="my_uses", group=group, code=code, total=total, offset=offset, limit=limit,
                rows=[dict(at=when.isoformat(), name=item["name"], version=item["version"])
                      for when, item in rows])
