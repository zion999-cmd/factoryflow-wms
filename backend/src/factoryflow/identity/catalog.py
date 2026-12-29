"""Read-only IAM explanations. Never used to issue grants."""

from factoryflow.identity.permissions import ROLE_TEMPLATES, permission_catalog


def variants(c):
    schema = c.input_schema
    for shape in schema.get("oneOf", [schema]):
        fields = {**schema.get("properties", {}), **shape.get("properties", {})}
        verb = fields.get("action", {})
        if verb and not ("const" in verb or "enum" in verb):
            raise ValueError(c.capability_id)
        for action in verb.get("enum", [verb.get("const")]):
            yield action, fields


def qualifications(key, action):
    from factoryflow.services import alert_service, integration_gateway, risk_facts

    from factoryflow.capabilities.business_reasons import USES, usage_rights

    if key in {"CAP-RPT-026","CAP-RPT-027","CAP-RPT-028"}:
        from factoryflow.services.statements.service import rights
        return {title:sorted(rights(action,side)) for title,side in (("客户","customer"),("供应商","supplier"))}
    if key in {"CAP-RPT-024","CAP-RPT-025"}:
        from factoryflow.services.report_library import rights, SOURCES, MANAGED
        result={d["title"]: sorted(rights(action,t)) for t,d in SOURCES.items() if action not in MANAGED or t!="review"}
        if action=="save":
            result["共享发布"]=("report.publish",)
        return result
    if key == "CAP-RPT-023" and action == "query":
        from factoryflow.services.report_sources import SOURCES
        return {d["title"]: tuple(p for p in d["permissions"] if p != "stock.read")
                for d in SOURCES.values() if len(d["permissions"]) > 1}
    if key == "CAP-AUD-003" and action == "events":
        from factoryflow.services.business_events import TOPICS
        return {label: extra for label, _, extra in TOPICS.values() if extra}
    if key == "CAP-DOC-004" and action == "handover":
        return {"收货核实": ("inbound.read",)}
    if key in {"CAP-DOC-005","CAP-DOC-006"} and (action or "").startswith("flow_"):
        return {"企业流程定义": ("*.global",)}
    if key in {"CAP-IN-006", "CAP-OUT-001"}:
        return {"关联业务伙伴": ("masterdata.read",)}
    if key == "CAP-RES-013":
        from factoryflow.services.strategy_evidence import EVENTS
        if action in EVENTS and EVENTS[action][1]:
            return {"关联业务明细": (EVENTS[action][1],)}
    if key == "CAP-CFG-007" and action in {"create", "update"}:
        return {"设置伙伴分类": ("masterdata.read",)}
    if key in {"CAP-CFG-008", "CAP-CFG-009"}:
        return {"共享字典及单位预览与提交": ("config.manage", "*.global")}
    if key in USES and USES[key][2] in (None, action):
        return {"引用企业原因分类": ("masterdata.read",)}
    if key == "CAP-CFG-002" and action == "set_requirement":
        return {"企业原因必选要求": ("*.global", "masterdata.read")}
    if key == "CAP-CFG-001" and action == "my_uses":
        return {title: usage_rights(group)[1] for group, title, _ in USES.values()}
    if key.startswith("CAP-SCH-"):
        from factoryflow.services.duty import rights, KINDS, REPORTS

        n = int(key[-1])
        return {
            ("限定服务" if n in (3, 4) else "本人") + kind: rights(
                n, dict(action=action, kind=kind)
            )
            for kind in KINDS
            if (n != 5 or kind == "cycle") and (n in (3,4) or kind not in REPORTS)
        }
    if key in {"CAP-KB-002", "CAP-KB-003", "CAP-AIM-001", "CAP-AIM-002", "CAP-AIM-003"}:
        return {"本人管理": ("*.global",)}
    if key == "CAP-AIM-004":
        return {"远程发送需另行授权及确认": ("copilot.remote",)}
    if key == "CAP-OPEN-001":
        return {"销售预占": ("outbound.read",)}
    if key == "CAP-OPEN-002":
        from factoryflow.services.opening import rights

        return {
            k: rights(dict(rows=[dict(order_no=order, freeze_ref=freeze)]))
            for k, order, freeze in (("人工冻结", "", "F"), ("销售预占", "O", ""))
        }
    if key == "CAP-IE-001":
        from factoryflow.services.replenishment_guard import rights

        return {"补货": rights(action)}
    if key == "CAP-OUT-014":
        from factoryflow.services.wave_access import required

        return {"波次": required(action)}
    if key.startswith("CAP-IGW-"):
        return {
            k: integration_gateway.required(dict(action=action, kind=k))
            for k in integration_gateway.SOURCE
        }
    if key.startswith("CAP-ALR-"):
        return {
            k: alert_service.required(dict(action=action, kind=k))
            for k in risk_facts.CATALOG
        }
    return {}


# Labels are presentation metadata, never a source of grantable permissions.
LABELS = {
    "*.global": "全部仓库与货主范围",
    "admin.identity": "账号与角色管理",
    "admin.authorize": "独立授权复核",
    "admin.model": "模型连接管理",
    "admin.knowledge": "产品知识发布",
    "approval.decide": "独立业务审批",
    "approval.read": "查看审批待办",
    "alert.read": "查看风险预警",
    "alert.handle": "分派和处理预警",
    "alert.configure": "维护预警规则",
    "alert.scan": "发起风险巡检",
    "carrier.type.manage": "维护载具类型",
    "carrier.write": "管理载具",
    "config.manage": "管理共享基础配置",
    "copilot.use": "使用助手和知识",
    "copilot.remote": "远程模型发送",
    "count.approve": "审批盘点差异",
    "count.execute": "执行现场盘点",
    "count.post": "盘点差异过账",
    "count.read": "查询盘点证据",
    "count.review": "复核盘点结果",
    "count.write": "管理盘点计划",
    "designer.read": "查看仓库布局",
    "designer.write": "维护仓库布局",
    "hu.type.manage": "维护容器类型",
    "hu.write": "管理实物容器",
    "inbound.decide": "收货差异判定",
    "inbound.decide.over_receipt": "判定超收",
    "inbound.read": "查询入库业务",
    "inbound.receive": "实际收货",
    "inbound.write": "管理入库单据",
    "incident.decide": "独立判定库存异常",
    "incident.read": "查看库存异常",
    "incident.write": "办理库存异常",
    "integration.configure": "配置集成规则",
    "integration.exchange": "外部系统交换消息",
    "integration.process": "处理集成消息",
    "integration.read": "查看集成状态",
    "kit.execute": "执行组拆套",
    "masterdata.read": "查询基础资料",
    "masterdata.write": "维护基础资料",
    "opening.post": "正式期初建账",
    "outbound.allocate": "分配出库库存",
    "outbound.cancel": "取消出库",
    "outbound.read": "查询出库",
    "outbound.reserve": "出库预占",
    "outbound.ship": "确认发运",
    "outbound.write": "管理出库单据",
    "production.close": "关闭生产需求",
    "production.read": "查询生产物流",
    "production.write": "办理生产物流",
    "return.quality": "退货质量判定",
    "return.read": "查询逆向物流",
    "return.receive": "退货收货",
    "return.scrap": "退货报废",
    "return.supplier": "采购退供",
    "return.write": "维护退货单据",
    "schedule.manage": "维护值守排程",
    "report.statement": "查看伙伴对账与差异",
    "report.import": "导入伙伴对账单",
    "report.verify": "独立复核对账结果",
    "report.design": "维护个人报表与生成文件",
    "report.publish": "发布仓库与货主共享报表",
    "schedule.read": "查询与预演值守",
    "schedule.run": "专用服务执行值守",
    "stock.read": "查询库存及流水",
    "stock.reconcile": "核对库存差异",
    "stock.reconcile.apply": "执行库存对账修复",
    "strategy.manage": "管理仓储策略",
    "task.compensate": "作业异常补偿",
    "task.execute": "执行现场任务",
    "task.post": "提交作业过账",
    "task.print": "打印作业标签",
    "task.read": "查看任务",
    "task.write": "组织作业任务",
}


def describe_actions():
    from factoryflow.api.capability_api import _registry
    from factoryflow.api.tool_policy import allowed_action, mode
    from factoryflow.security import ADMITTED_CAPABILITIES

    import json
    from importlib.resources import files

    entries = json.loads(files(__package__).joinpath("surfaces.json").read_text("utf-8"))
    for c in _registry().all():
        key = c.capability_id
        if key not in ADMITTED_CAPABILITIES:
            continue
        for action, fields in variants(c):
            conditions = qualifications(key, action)
            extra = {
                label: sorted(set(perms) - set(c.permissions))
                for label, perms in conditions.items()
            }
            policy = (
                mode(c)
                if allowed_action(key, dict(action=action, post=False))
                else "human"
            )
            service = key in {"CAP-IGW-001", "CAP-SCH-003", "CAP-SCH-004"}
            scope = [
                label
                for field, label in (("warehouse_id", "仓库"), ("owner_id", "货主"))
                if any(field in name for name in fields)
            ]
            yield dict(
                key=key,
                entries=entries[key],
                name=c.name,
                action=action,
                required=sorted(c.permissions),
                extra={label: v for label, v in extra.items() if v},
                scope="、".join(scope) or "按业务对象和账号核定",
                approval=list(c.approval_scope_fields),
                effect=c.side_effect_level,
                actor="专用服务" if service else "本人岗位",
                ai="human" if service else policy,
            )


def directory():
    from dataclasses import asdict
    from factoryflow.api.identity_review import sensitive

    rows = permission_catalog()
    for row in rows:
        code = row["code"]
        row["name"] = LABELS.get(code, row["description"])
        if row["description"] == code:
            row["description"] = row["name"]
        row["review"] = sensitive({code})
        if code.startswith("copilot."):
            row["area"] = "智能助手"
        if code.startswith(("kit.", "schedule.", "opening.")):
            row["area"] = {
                "kit": "组拆套",
                "schedule": "持续值守",
                "opening": "期初建账",
            }[code.split(".")[0]]
    return dict(
        count=len(rows),
        permissions=rows,
        templates=[asdict(t) for t in ROLE_TEMPLATES],
        actions=list(describe_actions()),
    )


def inspection(db, principal):
    from sqlalchemy import select
    from factoryflow.identity import (
        AppRole,
        AppRolePermission,
        AppPrincipalRole,
        effective_grants,
        Unauthenticated,
    )

    origins = {}
    for code, permission in db.execute(
        select(AppRole.code, AppRolePermission.permission)
        .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
        .join(AppPrincipalRole, AppPrincipalRole.role_id == AppRole.id)
        .where(AppPrincipalRole.principal_id == principal.id, AppRole.active.is_(True))
        .order_by(AppRole.code)
    ):
        origins.setdefault(permission, []).append(code)
    try:
        grants, wh, owners, delegation = effective_grants(db, principal)
    except Unauthenticated:
        return dict(
            origins=origins,
            permissions=[],
            warehouse_ids=[],
            owner_ids=[],
            delegator=None,
            restriction="账号停用或委托无效",
        )
    restriction = (
        "全局数据范围"
        if "*.global" in grants
        else ("仅限指定范围" if wh and owners else "未同时分配仓库与货主，业务访问受限")
    )
    return dict(
        origins=origins,
        permissions=sorted(grants),
        warehouse_ids=sorted(wh),
        owner_ids=sorted(owners),
        delegator=delegation.delegator_id if delegation else None,
        restriction=restriction,
    )


def history(db, role):
    from sqlalchemy import select
    from factoryflow.audit.models import AuditEvent

    rows = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == "app_role",
            AuditEvent.entity_id == role.code,
            AuditEvent.outcome == "success",
            AuditEvent.action.in_(
                (
                    "role.created",
                    "role.permissions_replaced",
                    "role.disabled",
                    "role.enabled",
                )
            ),
        )
        .order_by(AuditEvent.id.desc())
    )
    return [
        dict(
            action=r.action,
            actor=r.actor_id,
            at=r.occurred_at,
            version=r.sanitized_metadata.get("version"),
            name=r.sanitized_metadata.get("name"),
            permissions=r.sanitized_metadata.get("permissions"),
        )
        for r in rows
    ]


def validate_role_fields(code, name):
    """Check the DB limits and that a newly created code fits one URL segment."""
    from factoryflow.errors import ValidationError

    if code is not None and (not code.strip() or code in (".", "..")
                             or any(c in code for c in "/\\?#%") or not code.isprintable()):
        raise ValidationError("请使用非空角色编码，不能包含路径分隔符或网址保留字符")
    if name is not None and (len(name) > 120 or "\0" in name):
        raise ValidationError("角色名称最多 120 个字符，不能包含空字符")


def assigned_scope(db, role):
    """Explicit assignments, not effective access or a list of disclosed business objects."""
    from sqlalchemy import select, func
    from factoryflow.identity import AppWarehouseScope, AppOwnerScope, AppPrincipalRole

    def total(model, column):
        return db.scalar(select(func.count(column.distinct())).select_from(model)
                         .join(AppPrincipalRole, AppPrincipalRole.principal_id == model.principal_id)
                         .where(AppPrincipalRole.role_id == role.id))

    return dict(warehouses=total(AppWarehouseScope, AppWarehouseScope.warehouse_id),
                owners=total(AppOwnerScope, AppOwnerScope.owner_id))
