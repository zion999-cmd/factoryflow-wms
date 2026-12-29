"""Resolve a warehouse policy preview from current facts; never publish from a workflow node."""

from sqlalchemy import select

from factoryflow.approvals import digest_scope
from factoryflow.domain.flows import FlowRun
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Product, Warehouse
from factoryflow.errors import ConflictError
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services import flow_rules, slotting_service as slot, warehouse_route
from factoryflow.services.locked_access import require_current
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

BIND = (
    "warehouse_id",
    "owner_id",
    "action",
    "expected_version",
    "rule_version",
    "impact_digest",
    "impact",
)


def active_version(db):
    rev = flow_rules.latest(db, "strategy", published=True)
    return rev.version if rev else 0


def lock_change(db, ctx, data):
    from factoryflow.capabilities.strategy import WRITE

    if not ctx or ctx.delegation or ctx.principal.principal_type.value != "user":
        raise PermissionDenied("策略变更须由本人操作。")
    wh, owner = data["warehouse_id"], data["owner_id"]
    ctx.narrow_warehouses({wh})
    ctx.narrow_owners({owner})
    acquire_admin_lock(db)
    acquire_scope_lock(db, wh)
    db.flush()
    db.expire_all()
    require_current(db, ctx, set(WRITE), wh, owner)


def preview(db, data, version):
    ids = {k: data[k] for k in ("warehouse_id", "owner_id")}
    wh = db.get(Warehouse, ids["warehouse_id"])
    owner = db.get(Owner, ids["owner_id"])
    if not wh or not wh.active or not owner or not owner.active:
        raise ConflictError("请核实仓库和货主是否可用。")
    if data["action"] == "set_route":
        product = db.get(Product, data["product_id"])
        if not product or product.owner_id not in (None, owner.id):
            raise ScopeViolation("请核实物料归属。")
        before, after, _ = warehouse_route.preview(db, ids, data)
    else:
        current = slot.config_of(db, **ids)
        before = {k: current[k] for k in ("enabled", "weights", "version")}
        if (before["version"] or 0) != data["expected_version"]:
            raise ConflictError("上架策略已变化，请重新读取后提交。")
        after = dict(
            version=data["expected_version"] + 1,
            enabled=data.get("enabled", before["enabled"] if before["version"] else True),
            weights={**before["weights"], **data.get("weights", {})},
        )
    change = {k: v for k, v in data.items() if k not in ("impact_digest", "rule_version")}
    impact = dict(
        before=before,
        after=after,
        warehouse=wh.code,
        owner=owner.code,
        action=data["action"],
        rule_version=version,
    )
    return dict(
        impact=impact,
        rule_version=version,
        impact_digest=digest_scope(dict(change=change, impact=impact)),
    )


def subject(db, data):
    version = data.get("rule_version")
    if not version:
        raise ConflictError("请先预览已启用的策略审批规则。")
    proof = preview(db, data, version)
    if proof["impact_digest"] != data.get("impact_digest"):
        raise ConflictError("策略目标或影响已变化，请重新预览并申请。")
    return {k: proof[k] if k in proof else data[k] for k in BIND}


def require_approval(db, ctx, data, token):
    """Called by the trusted client before its normal ApprovalGrant verification."""
    from factoryflow.approvals import ApprovalRequest
    from factoryflow.domain.flows import FlowRevision

    lock_change(db, ctx, data)
    current = active_version(db)
    if token is None:
        if current or data.get("rule_version"):
            raise ConflictError("请按当前仓储策略流程申请独立审批后再发布。")
        if (
            "impact_digest" in data
            and preview(db, data, 0)["impact_digest"] != data["impact_digest"]
        ):
            raise ConflictError("影响预览已变化，请重新核实。")
        return False
    # An existing request keeps its pinned graph even after a later change or retirement.
    row = db.scalar(
        select(ApprovalRequest)
        .join(FlowRun, FlowRun.approval_id == ApprovalRequest.id)
        .join(FlowRevision, FlowRevision.id == FlowRun.revision_id)
        .where(
            ApprovalRequest.approval_id == token.token,
            ApprovalRequest.capability_id == "CAP-RES-015",
            ApprovalRequest.approved_for == ctx.principal.principal_id,
            ApprovalRequest.requested_by == ctx.principal.principal_id,
            FlowRevision.topic == "strategy",
            FlowRevision.version == data.get("rule_version"),
        )
    )
    if not row or row.scope_digest != digest_scope(row.scope) or row.scope != subject(db, data):
        raise ConflictError("审批凭证与本次策略变更不符，请核对原申请。")
    return True
