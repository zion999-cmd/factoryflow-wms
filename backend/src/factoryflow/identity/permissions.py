"""Permission catalog and role templates (P0007 foundation rules §2).

Before this module the product had two gaps the design calls out explicitly:

* a role could be given **any** permission string, including ones no contract declares and ones
  the admin did not hold — the catalog did not exist as a fact anywhere;
* the trial bootstrap granted the administrator and the *independent approver* the same full set
  (every capability permission), so "separation of duty" rested on process rather than on grants.

The catalog below is derived from the admitted capability registry plus the platform permissions
that are not tied to a single contract. It is therefore never a second hand-maintained list that
can drift from the contracts: if a contract declares a permission, it is assignable; if it does
not, the string is refused.
"""

from __future__ import annotations

from dataclasses import dataclass

from factoryflow.errors import ValidationError
from factoryflow.security import ADMITTED_CAPABILITIES

#: Permissions that are not declared by a single capability contract.
#:
#: `admin.identity`       platform administration (principals, roles, sessions, delegation)
#: `approval.decide`      the right to decide an approval (the subject is decided by its contract)
#: `approval.read`        see pending approvals whose whole scope this principal covers
#: `config.manage`        installation-level shared configuration (definitions, templates)
#: `masterdata.read`      read-only master data and the object pickers
#: `hu.type.manage`       shared handling-unit type configuration
#: `carrier.type.manage`  shared carrier-type classification
#: `*.global`             data scope marker; grants no action by itself
PLATFORM_PERMISSIONS: dict[str, str] = {
    "copilot.remote": "允许将限定范围的任务发送至已发布的远程模型",
    "admin.authorize": "独立复核敏感授权，不含业务审批或管理权",
    "admin.identity": "平台管理：主体、角色、会话与委托",
    "approval.decide": "审批决定",
    "approval.read": "审批待办查看",
    "report.import": "导入伙伴对账文件",
    "report.publish": "发布本范围共享报表",
    "config.manage": "共享基础配置与初始化模板",
    "masterdata.read": "主数据只读与业务对象选择",
    "hu.type.manage": "容器类型共享配置",
    "carrier.type.manage": "载具分类共享配置",
    "*.global": "全局数据范围（不授予业务动作）",
}

#: Business area each permission belongs to, for the console's permission picker.
_AREA_PREFIXES: tuple[tuple[str, str], ...] = (
    ("report.", "经营报表"),
    ("strategy.", "仓储策略"),
    ("alert.", "预警"),
    ("integration.", "集成"),
    ("admin.", "平台管理"),
    ("approval.", "审批"),
    ("config.", "基础配置"),
    ("masterdata.", "主数据"),
    ("designer.", "仓库设计"),
    ("inbound.", "入库"),
    ("outbound.", "出库"),
    ("incident.", "库存异常"),
    ("production.", "生产物流"),
    ("stock.", "库存"),
    ("count.", "盘点"),
    ("return.", "逆向物流"),
    ("task.", "任务"),
    ("hu.", "容器"),
    ("carrier.", "载具"),
)


def _area(permission: str) -> str:
    for prefix, name in _AREA_PREFIXES:
        if permission.startswith(prefix):
            return name
    return "其他"


def contract_permissions() -> frozenset[str]:
    """Every permission the admitted contracts declare (single source of truth)."""
    from factoryflow.capabilities.contracts import build_registry

    return frozenset(
        permission
        for contract in build_registry().all()
        if contract.capability_id in ADMITTED_CAPABILITIES
        for permission in contract.permissions
    )


_CATALOG: frozenset[str] | None = None


def known_permissions() -> frozenset[str]:
    """Assignable permission set: contract permissions plus non-contract platform permissions."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = frozenset(contract_permissions() | set(PLATFORM_PERMISSIONS))
    return _CATALOG


def clear_catalog_cache() -> None:
    """Tests build fresh registries; the cache must not outlive a registry change."""
    global _CATALOG
    _CATALOG = None


def permission_catalog() -> list[dict]:
    """The picker's data: code, business area, description. Sorted by area then code."""
    described = dict(PLATFORM_PERMISSIONS)
    out = [
        {"code": code, "area": _area(code),
         "description": described.get(code, _describe(code))}
        for code in sorted(known_permissions())
    ]
    out.sort(key=lambda row: (row["area"], row["code"]))
    return out


def _describe(permission: str) -> str:
    """A readable default; the console shows the code when no sentence exists."""
    return permission


def assert_known(permissions: set[str] | frozenset[str]) -> None:
    unknown = sorted(set(permissions) - known_permissions())
    if unknown:
        raise ValidationError(
            "unknown permission(s): " + ", ".join(unknown),
            details={"unknown": unknown, "known_count": len(known_permissions())})


#: Permissions that change an actor's own reach rather than a colleague's job. Granting one
#: requires holding it: role editing must never be a path to minting a new global administrator.
ESCALATION_PERMISSIONS: frozenset[str] = frozenset({"*.global", "admin.identity"})


def assert_can_grant(actor_permissions: set[str] | frozenset[str],
                     requested: set[str] | frozenset[str]) -> None:
    """Guard the permissions that could escalate the granter (rules §2.1).

    An administrator whose job is role management may hand out ordinary business permissions —
    that is what a role template is for, and the recipient still needs an explicit data range.
    What it may *not* do is grant a reach it does not itself have: `*.global` (see every
    warehouse and owner) or `admin.identity` (manage the platform).
    """
    from factoryflow.security import PermissionDenied

    escalating = sorted(set(requested) & ESCALATION_PERMISSIONS - set(actor_permissions))
    if escalating:
        raise PermissionDenied(
            "granting these permissions requires holding them: " + ", ".join(escalating))


@dataclass(frozen=True, slots=True)
class RoleTemplate:
    code: str
    name: str
    description: str
    permissions: tuple[str, ...]
    #: Whether the template may carry a global data scope. Only the platform administrator does.
    global_scope: bool = False


def _m() -> str:
    return "masterdata.read"


def _s() -> str:
    return "stock.read"


def _t() -> str:
    return "task.read"


#: Initial role templates (rules §2.3). They are starting points, not grants: no principal is
#: attached to them by seeding, and every template needs an explicit data range.
ROLE_TEMPLATES: tuple[RoleTemplate, ...] = (
    RoleTemplate("platform-admin", "平台管理员",
                 "身份、角色、会话与委托；不含业务写与审批",
                 ("admin.identity", "*.global", "masterdata.read"), global_scope=True),
    RoleTemplate("configuration-manager", "配置管理员",
                 "共享基础配置、模板与容器/载具分类",
                 ("config.manage", "masterdata.read", "masterdata.write", "hu.type.manage",
                  "carrier.type.manage", "hu.write")),
    RoleTemplate("masterdata-manager", "主数据管理员",
                 "物料、包装、单位等主数据维护",
                 ("masterdata.read", "masterdata.write", "stock.read")),
    RoleTemplate("warehouse-designer", "仓库设计员",
                 "仓库结构与库位设计",
                 ("masterdata.read", "designer.read", "designer.write", "masterdata.write",
                  "stock.read")),
    RoleTemplate("inbound-clerk", "收货员",
                 "到货、收货与上架作业",
                 ("masterdata.read", "inbound.read", "inbound.write", "inbound.receive",
                  "task.read")),
    RoleTemplate("outbound-planner", "出库计划员",
                 "出库需求、分配与预占",
                 ("masterdata.read", "stock.read", "outbound.read", "outbound.write",
                  "outbound.allocate", "outbound.reserve", "task.read", "task.write")),
    RoleTemplate("warehouse-operator", "仓管作业员",
                 "执行已分派的仓储任务",
                 ("masterdata.read", "task.read", "task.execute", "stock.read")),
    RoleTemplate("shipping-clerk", "发运员",
                 "复核、包装与发运",
                 ("masterdata.read", "stock.read", "task.read", "outbound.read",
                  "outbound.ship", "hu.write")),
    RoleTemplate("inventory-controller", "库存管理员",
                 "盘点计划、实盘与复核",
                 ("masterdata.read", "stock.read", "count.read", "count.write",
                  "count.review", "task.read")),
    RoleTemplate("quality-controller", "质量人员",
                 "待检、隔离与质量处置",
                 ("masterdata.read", "stock.read", "inbound.read", "return.read",
                  "return.quality")),
    RoleTemplate("independent-approver", "独立审批人",
                 "处理待办审批；不含业务写与平台管理",
                 ("approval.read", "approval.decide", "masterdata.read")),
    RoleTemplate("warehouse-supervisor", "仓库主管",
                 "仓库业务查看与任务管理",
                 ("masterdata.read", "stock.read", "task.read", "inbound.read",
                  "outbound.read", "count.read", "return.read", "task.write")),
    RoleTemplate("access-reviewer", "授权复核人", "独立核对敏感授权",
                 ("admin.authorize",)),
    RoleTemplate("strategy-manager", "策略管理员", "上架评分、ABC 分级与人工调整",
                 ("masterdata.read", "stock.read", "strategy.manage")),
    RoleTemplate("production-clerk", "生产物流员", "生产需求与执行",
                 ("masterdata.read", "stock.read", "task.read", "production.read", "production.write")),
    RoleTemplate("production-supervisor", "生产物流主管", "核实生产余量与关闭",
                 ("masterdata.read", "stock.read", "production.read", "production.close")),
    RoleTemplate("returns-clerk", "退货员", "客户退货与实收",
                 ("masterdata.read", "stock.read", "return.read", "return.receive", "return.write")),
    RoleTemplate("supplier-return", "退供专员", "供应商退货",
                 ("masterdata.read", "stock.read", "return.read", "return.supplier", "return.write")),
    RoleTemplate("incident-clerk", "异常处理员", "登记与调查",
                 ("masterdata.read", "stock.read", "incident.read", "incident.write")),
    RoleTemplate("incident-reviewer", "异常判定员", "独立判定异常",
                 ("masterdata.read", "stock.read", "incident.read", "incident.decide")),
    RoleTemplate("counter", "实盘员", "盲盘及复盘",
                 ("masterdata.read", "count.execute")),
    RoleTemplate("count-approver", "盘差审批人", "独立审批差异",
                 ("masterdata.read", "count.read", "count.approve")),
    RoleTemplate("count-posting", "盘差过账员", "已批准差异过账",
                 ("masterdata.read", "stock.read", "count.read", "count.post")),
    RoleTemplate("alert-coordinator", "预警协调员", "风险巡检与处置跟踪",
                 ("masterdata.read", "alert.read", "alert.scan", "alert.handle")),
    RoleTemplate("alert-manager", "预警配置员", "预警规则维护",
                 ("masterdata.read", "alert.read", "alert.configure")),
    RoleTemplate("integration-manager", "集成配置员", "路由和映射管理",
                 ("masterdata.read", "integration.read", "integration.configure")),
    RoleTemplate("integration-exchange", "集成通信", "对端交换消息",
                 ("integration.exchange",)),
    RoleTemplate("integration-operator", "集成操作员", "处理、重试与对账",
                 ("masterdata.read", "integration.read", "integration.process")),
    RoleTemplate("carrier-operator", "载具管理员", "载具台账与实物登记",
                 ("masterdata.read", "stock.read", "carrier.write")),
    RoleTemplate("receiving-reviewer", "收货差异复核员", "差异判定与超收申请",
                 ("masterdata.read", "inbound.read", "inbound.decide", "inbound.decide.over_receipt")),
    RoleTemplate("dispatch-recovery", "出库余量处理员", "取消及退拣组织，实物退拣另配执行过账",
                 ("masterdata.read", "stock.read", "outbound.read", "outbound.cancel")),
    RoleTemplate("scrap-requester", "报废经办人", "申请报废，须另人审批",
                 ("masterdata.read", "stock.read", "return.read", "return.scrap")),
    RoleTemplate("stock-reconciler", "库存对账员", "位置对账与预占重建预览",
                 ("masterdata.read", "stock.read", "stock.reconcile")),
    RoleTemplate("reservation-recovery", "预占恢复员", "执行预占重建",
                 ("masterdata.read", "stock.read", "stock.reconcile", "stock.reconcile.apply")),
    RoleTemplate("movement-recovery", "搬运补偿员", "已过账搬运的补偿",
                 ("masterdata.read", "stock.read", "task.read", "task.compensate")),
    RoleTemplate("movement-posting", "作业执行过账员", "现场执行及库存移动过账",
                 ("masterdata.read", "stock.read", "task.read", "task.execute", "task.post")),
    RoleTemplate("label-operator", "标签打印员", "打印与补打登记",
                 ("masterdata.read", "task.read", "task.print")),
    RoleTemplate("supply-analyst", "供需分析员", "跨单据核对物料保障",
                 ("masterdata.read", "task.read", "production.read", "inbound.read",
                  "outbound.read", "stock.read")),
    RoleTemplate("vas-planner", "增值计划员", "登记和取消同位增值任务",
                 ("task.read","stock.read","masterdata.read","task.write")),
    RoleTemplate("vas-operator", "增值作业员", "认领与现场作业，含容器转换",
                 ("task.read","stock.read","masterdata.read","task.execute","task.post","hu.write")),
    RoleTemplate("cycle-manager","周期盘点主管","核实盘点建议与整位冻结，实盘和差异审批另行分工",
                 ("masterdata.read","schedule.read","schedule.manage","stock.read","count.read","count.write","outbound.read")),
    RoleTemplate("cycle-service","盘点值守服务","按当前分级及短拣事实建议盘点，无开盘权限",
                 ("schedule.run","stock.read","count.read","outbound.read")),
    RoleTemplate("risk-scheduler", "巡检排程主管", "按预警主题补授来源读权，只排程已发布规则",
                 ("schedule.read","schedule.manage","masterdata.read","stock.read","alert.configure","alert.scan","alert.read")),
    RoleTemplate("risk-service", "巡检值守服务", "专用服务主体，按主题另授来源读权，不处理或解除风险",
                 ("schedule.run","alert.read","alert.scan","stock.read")),
    RoleTemplate("duty-manager", "补货值守主管", "限定仓库及货主，预览、发布和接管补货值守",
                 ("schedule.read","schedule.manage","masterdata.read","stock.read","task.read","task.write","strategy.manage")),
    RoleTemplate("duty-service", "补货值守服务", "仅用于独立服务主体，读取和执行已发布的到期票据",
                 ("schedule.run","stock.read","task.read","task.write")),
    RoleTemplate("knowledge-manager","产品知识发布附加授权","与全局平台管理员组合，核实公开资料适用性后发布",
                 ("admin.knowledge",)),
    RoleTemplate("model-manager", "模型发布附加授权", "与全局平台管理员组合使用，单独不授予系统和业务权限",
                 ("admin.model",)),
    RoleTemplate("model-user", "本地模型用户", "使用助手组织已获授权的业务", ("copilot.use",)),
    RoleTemplate("model-remote", "远程模型用户", "按已发布范围授权发送当前任务", ("copilot.use","copilot.remote")),
    RoleTemplate("opening-operator", "期初建账员", "核对旧账与凭证，申请并执行经独立批准的仓货主切换",
                 ("opening.post","stock.read","masterdata.read","approval.read")),
    RoleTemplate("kit-operator", "组套作业员", "申请转换、核实现场与追溯组合批次",
                 ("kit.execute","stock.read","masterdata.read","approval.read")),
    RoleTemplate("dock-planner", "越库计划员", "核对实收及供需绑定，解除另需出库余量处理权",
                 ("masterdata.read", "stock.read", "inbound.read", "outbound.read",
                  "outbound.allocate", "outbound.reserve", "task.read", "task.write")),
    RoleTemplate("statement-import", "对账经办员", "导入客户与供应商文件并核实差异",
                 ("report.statement","stock.read","masterdata.read","return.read","inbound.read","outbound.read","report.import")),
    RoleTemplate("statement-verify", "对账复核员", "独立核实客户和供应商对账单",
                 ("report.statement","stock.read","masterdata.read","return.read","inbound.read","outbound.read","report.verify")),
    RoleTemplate("statement-publish", "对账模板管理员", "配置双方编码与映射，具有报表共享发布权",
                 ("report.statement","stock.read","masterdata.read","return.read","inbound.read","outbound.read","report.publish")),
    RoleTemplate("report-designer", "报表设计员", "维护个人模板并生成本人的报表文件，按数据集另授业务读权",
                 ("stock.read","masterdata.read","report.design")),
    RoleTemplate("report-publisher", "共享报表发布员", "在指定仓库与货主发布模板，不授予访问他人文件的权限",
                 ("stock.read","masterdata.read","report.design","report.publish")),
    RoleTemplate("report-manager", "报表值守主管", "预演并安排本人模板的受控生成",
                 ("stock.read","masterdata.read","report.design","schedule.read","schedule.manage")),
    RoleTemplate("report-service", "报表值守服务", "限定仓库、货主与数据集执行已签发计划",
                 ("stock.read","schedule.run")),
    RoleTemplate("auditor", "审计员",
                 "只读查看业务事实",
                 ("masterdata.read", "stock.read", "task.read", "inbound.read",
                  "outbound.read", "count.read", "return.read")),
)

TEMPLATE_BY_CODE = {template.code: template for template in ROLE_TEMPLATES}


def assert_template_known(permissions: set[str] | frozenset[str]) -> None:
    """Templates must only reference permissions the product actually declares."""
    assert_known(permissions)


def seed_role_templates(session) -> list[str]:
    """Create the templates that are missing. Never touches an existing role.

    A deployed system keeps its own roles: seeding only inserts absent codes, so a customer who
    renamed or re-scoped a template is never overwritten (design §6, rules §2.2).
    """
    from sqlalchemy import select

    from factoryflow.identity import AppRole, create_role

    created: list[str] = []
    for template in ROLE_TEMPLATES:
        assert_template_known(template.permissions)
        existing = session.scalar(select(AppRole).where(AppRole.code == template.code))
        if existing is not None:
            continue
        # `is_admin` is deliberately left false: it is a display flag, never the source of a
        # data scope. The global range comes from the explicit `*.global` permission.
        create_role(session, code=template.code, name=template.name,
                    permissions=set(template.permissions))
        created.append(template.code)
    session.flush()
    return created
