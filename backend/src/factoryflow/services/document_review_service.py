"""P0007 单据下达。每种单据保留自己的生命周期，签核不进行库存过账。"""
from datetime import timezone
from decimal import Decimal

from sqlalchemy import exists, func, select

from factoryflow.approvals import digest_scope
from factoryflow.audit.service import record_audit
from factoryflow.domain.document_review import DocumentReview as Review, ReviewAction, ReviewRule
from factoryflow.domain.errors import ConflictError, ValidationError
from factoryflow.domain.inbound import InboundOrder
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.models import Product, Warehouse
from factoryflow.domain.outbound import OutboundOrder
from factoryflow.domain.production import ProductionOrder
from factoryflow.identity import (
    AppOwnerScope, AppPrincipal, AppPrincipalRole, AppRole, AppRolePermission, AppWarehouseScope,
    principal_permissions, principal_scopes,
)
from factoryflow.security import PermissionDenied, ScopeViolation
from factoryflow.services.locks import acquire_admin_lock, acquire_scope_lock

TYPES = {"inbound": (InboundOrder, "draft"), "outbound": (OutboundOrder, "open"),
         "production": (ProductionOrder, "draft")}
LIVE = ("pending", "approved")


def _scope(scope, warehouse_id, owner_id):
    scope.assert_warehouse(warehouse_id)
    scope.assert_owner(owner_id)


def _author(session, actor, permission, warehouse, owner):
    person = session.scalar(select(AppPrincipal).where(
        AppPrincipal.code == actor, AppPrincipal.status == "active",
        AppPrincipal.kind == "user").execution_options(populate_existing=True))
    if not person:
        raise PermissionDenied("业务签核要求在职人员本人操作。")
    permissions = principal_permissions(session, person)
    if permission not in permissions:
        raise PermissionDenied("当前岗位没有所需权限。")
    warehouses, owners = principal_scopes(session, person)
    if "*.global" not in permissions and (warehouse not in warehouses or owner not in owners):
        raise ScopeViolation("当前人员权限范围已改变。")
    return person


def _lock(session, warehouse):
    session.flush()
    acquire_admin_lock(session)
    acquire_scope_lock(session, warehouse)
    session.expire_all()


def _review_query(kind, order):
    return select(Review).where(
        Review.kind == kind, Review.document_id == order.id, Review.owner_id == order.owner_id,
        Review.warehouse_id == order.warehouse_id).order_by(Review.revision.desc())


def _rule(session, kind, warehouse, owner):
    return session.scalar(select(ReviewRule).where(
        ReviewRule.kind == kind, ReviewRule.warehouse_id == warehouse, ReviewRule.owner_id == owner).execution_options(populate_existing=True))


def _snapshot(kind, order):
    if kind == "production":
        return {"document_no": order.order_no, "warehouse_id": order.warehouse_id, "owner_id": order.owner_id,
                "kind": kind, "note": order.note, "creator": order.created_by, "responsible": order.responsible,
                "location_id": order.location_id, "custody": order.custody, "priority": order.priority,
                "required_at": order.required_at.astimezone(timezone.utc).isoformat(), "version": order.version,
                "lines": [{"line_no": line.line_no, "product_id": line.product_id, "qty": format(line.qty, ".4f"),
                           "uom": line.uom} for line in sorted(order.lines, key=lambda item: item.line_no)]}
    fields = ("supplier_ref", "kind") if kind == "inbound" else ("customer_ref", "staging_location_id")
    # 兼容 0047 既有审批摘要。非默认承诺和优先级必须重新签核。
    commitment = {}
    if kind == "outbound" and (order.promised_at or order.priority != "normal"):
        commitment = {"priority": order.priority, "promised_at": (
            order.promised_at.astimezone(timezone.utc).isoformat() if order.promised_at else None)}
    if kind == "outbound" and order.dispatch_mode != "direct":
        commitment["dispatch_mode"] = order.dispatch_mode
    if order.partner_id is not None:
        commitment.update(partner_id=order.partner_id, partner=order.partner_snapshot)
    return {**commitment, "document_no": order.order_no, "warehouse_id": order.warehouse_id,
            "owner_id": order.owner_id, "kind": kind, "note": order.note,
            "creator": order.created_by, "responsible": order.responsible,
            **{field: getattr(order, field) for field in fields},
            "lines": [{"line_no": line.line_no, "product_id": line.product_id,
                       "qty": format(line.expected_qty if kind == "inbound" else line.qty, ".4f"),
                       "uom": line.uom, "lot_code": line.lot_code,
                       **({"min_remaining_days": line.min_remaining_days} if line.min_remaining_days else {})}
                      for line in sorted(order.lines, key=lambda item: item.line_no)]}


def _matches(conditions, snapshot):
    lines = snapshot["lines"]
    if len(lines) < conditions["min_lines"]:
        return False
    if "min_qty" not in conditions:
        return True
    return sum((Decimal(row["qty"]) for row in lines if row["uom"] == conditions["uom"]),
               Decimal(0)) >= Decimal(conditions["min_qty"])


def _facts(session, kind, order):
    snapshot = _snapshot(kind, order)
    rule = _rule(session, kind, order.warehouse_id, order.owner_id)
    required = bool(rule and rule.role_ids and _matches(rule.conditions, snapshot))
    return rule, required, snapshot, digest_scope(snapshot)


def _actor_type(session, actor):
    if actor == "system":
        return "system"
    kind = session.scalar(select(AppPrincipal.kind).where(AppPrincipal.code == actor))
    return "user" if kind == "user" else "service"


def _record(session, review, actor, action, note):
    session.add(ReviewAction(review_id=review.id, actor=actor, action=action, step=review.step,
                             note=note.strip()))
    record_audit(session, action="document_review." + action, entity_type="document_review",
                 entity_id=review.id, actor_id=actor, actor_type=_actor_type(session, actor), metadata={
                     "document": review.document_no, "kind": review.kind, "revision": review.revision,
                     "step": review.step, "state": review.state, "rule_version": review.rule_version,
                     "digest": review.digest, "note": note.strip()})


def _invalidate(session, review, actor, reason):
    review.state, review.role_id = "invalidated", None
    _record(session, review, actor, "invalidate", reason)


def _review_roles():
    return select(AppRolePermission.role_id).where(
        AppRolePermission.permission.in_(("approval.decide", "approval.read"))
    ).group_by(AppRolePermission.role_id).having(func.count(func.distinct(AppRolePermission.permission)) == 2)


def _role_members(session, role_id, warehouse, owner):
    grants = _review_roles()
    members = select(AppPrincipal.id, AppPrincipal.code).join(
        AppPrincipalRole, AppPrincipalRole.principal_id == AppPrincipal.id).join(
        AppRole, AppRole.id == AppPrincipalRole.role_id).where(
        AppRole.active.is_(True), AppRole.id == role_id, AppRole.id.in_(grants),
        AppPrincipal.kind == "user", AppPrincipal.status == "active")
    global_ids = select(AppPrincipalRole.principal_id).join(
        AppRole, AppPrincipalRole.role_id == AppRole.id).join(
        AppRolePermission, AppRolePermission.role_id == AppRole.id).where(
        AppRole.active.is_(True), AppRolePermission.permission == "*.global")
    covered = (AppPrincipal.id.in_(select(AppWarehouseScope.principal_id).where(
        AppWarehouseScope.warehouse_id == warehouse)) & AppPrincipal.id.in_(
            select(AppOwnerScope.principal_id).where(AppOwnerScope.owner_id == owner)))
    return {code for _, code in session.execute(members.where(
        covered | AppPrincipal.id.in_(global_ids)))}


def _route(session, roles, warehouse, owner, excluded):
    # 不能用同一人同时覆盖多级。最多五级，增广路径匹配避免穷举所有人员组合。
    choices = [_role_members(session, role, warehouse, owner) - excluded for role in roles]
    ensure_distinct(choices)


def ensure_distinct(choices):
    """验证每个必经席位均有不同的合格人员。"""
    assignment = {}

    def place(index, seen):
        for person in choices[index]:
            if person in seen:
                continue
            seen.add(person)
            if person not in assignment or place(assignment[person], seen):
                assignment[person] = index
                return True
        return False

    if not all(place(index, set()) for index in range(len(choices))):
        raise ConflictError("审批岗位缺少有权限的独立人员，请维护岗位、数据范围和审批人员。")


def _roles(session, role_ids):
    names = {r.id: r.name or r.code for r in session.scalars(
        select(AppRole).where(AppRole.id.in_(role_ids)))}
    return [names.get(role, "岗位已移除") for role in role_ids]


def _rulespec(rule):
    return dict(version=rule.version if rule else 0, role_ids=rule.role_ids if rule else [],
                conditions=rule.conditions if rule else {"min_lines": 1})


def configure(session, scope, actor, payload, *, apply=False):
    kind, warehouse, owner = (payload[key] for key in ("kind", "warehouse_id", "owner_id"))
    _scope(scope, warehouse, owner)
    if apply:
        _lock(session, warehouse)
    _author(session, actor, "config.manage", warehouse, owner)
    if not session.get(Warehouse, warehouse) or not session.get(Owner, owner):
        raise ScopeViolation("配置范围不可用。")
    rule = _rule(session, kind, warehouse, owner)
    current = _rulespec(rule)
    if not apply and payload["action"] == "read":
        roles = select(AppRole).where(
            AppRole.active.is_(True), AppRole.id.in_(_review_roles()))
        if payload.get("search"):
            roles = roles.where(AppRole.name.icontains(payload["search"], autoescape=True)
                                | AppRole.code.icontains(payload["search"], autoescape=True))
        total = session.scalar(select(func.count()).select_from(roles.subquery()))
        rows = session.scalars(roles.order_by(AppRole.code).offset(payload.get("offset", 0))
                               .limit(payload.get("limit", 25)))
        return {**current, "role_names": _roles(session, current["role_ids"]),
                "total": total, "roles": [{"id": r.id, "name": r.name or r.code} for r in rows]}
    role_ids = payload["role_ids"]
    conditions = {"min_lines": payload.get("min_lines", 1)}
    if "min_qty" in payload or "uom" in payload:
        if not payload.get("uom") or Decimal(payload.get("min_qty", "0")) <= 0:
            raise ValidationError("数量下限必须为正数并绑定单位。")
        if not session.scalar(select(Product.id).where(
                Product.uom == payload["uom"], (Product.owner_id == owner) | Product.owner_id.is_(None))):
            raise ValidationError("请选择本货主物料已使用的单位。")
        conditions.update(min_qty=payload["min_qty"], uom=payload["uom"])
    _route(session, role_ids, warehouse, owner, set())
    pending = session.scalars(select(Review).where(
        Review.kind == kind, Review.warehouse_id == warehouse, Review.owner_id == owner,
        Review.state.in_(LIVE)).order_by(Review.id)).all()
    model, state = TYPES[kind]
    orders = session.scalars(select(model).where(
        model.warehouse_id == warehouse, model.owner_id == owner,
        model.state == state).order_by(model.id)).all()
    docs = [(o.id, digest_scope(_snapshot(kind, o))) for o in orders]
    role_facts = [(role.id, role.version, role.active) for role in session.scalars(
        select(AppRole).where(AppRole.id.in_(role_ids)).order_by(AppRole.id))]
    proposed = dict(role_ids=role_ids, conditions=conditions)
    digest = digest_scope(dict(current=current, kind=kind, warehouse=warehouse, owner=owner,
                               proposed=proposed, docs=docs, roles=role_facts,
                               live=[(r.id, r.step, r.state, r.digest) for r in pending]))
    impact = {"documents": len(docs), "invalidations": len(pending),
              "requiring_review": sum(bool(role_ids) and _matches(conditions, _snapshot(kind, o))
                                      for o in orders)}
    if not apply:
        return {**impact, "digest": digest, "version": current["version"],
                "role_names": _roles(session, role_ids)}
    if payload["digest"] != digest or payload["version"] != current["version"]:
        raise ConflictError("规则或影响范围已有变化，请重新预览。")
    if not payload["reason"].strip():
        raise ValidationError("请填写规则变更原因。")
    if not rule:
        rule = ReviewRule(kind=kind, warehouse_id=warehouse, owner_id=owner)
        session.add(rule)
    rule.version, rule.conditions, rule.role_ids = current["version"] + 1, conditions, role_ids
    for item in pending:
        _invalidate(session, item, actor, "审批规则已更新，请重新送审。")
    session.flush()
    record_audit(session, action="document_review.rule_changed", entity_type="review_rule",
                 entity_id=rule.id, actor_id=actor, actor_type="user", metadata={
                     "before": current, "after": _rulespec(rule), "digest": digest,
                     "reason": payload["reason"], "impact": impact})
    return {**impact, "version": rule.version, "digest": digest}


def _document(session, scope, kind, document_id):
    order = session.get(TYPES[kind][0], document_id)
    if not order:
        raise ScopeViolation("单据不可用。")
    _scope(scope, order.warehouse_id, order.owner_id)
    return order


def _history(session, review):
    events = session.scalars(select(ReviewAction).where(
        ReviewAction.review_id == review.id).order_by(ReviewAction.id)).all()
    return [{"action": e.action, "actor": e.actor, "step": e.step,
             "note": e.note, "at": e.created_at.isoformat()} for e in events]


def _view(session, review):
    details = {}
    if review.kind == "production":
        from factoryflow.domain.models import Location
        location = session.get(Location, review.snapshot["location_id"])
        if not location or location.warehouse_id != review.warehouse_id:
            raise ScopeViolation("供料位置与送审范围不符。")
        details = {"location": location.code, "required_at": review.snapshot["required_at"],
                   "custody": review.snapshot["custody"], "order_version": review.snapshot["version"]}
    return {**details, "id": review.id, "kind": review.kind, "document_id": review.document_id,
            "document_no": review.document_no, "revision": review.revision,
            "rule_version": review.rule_version, "step": review.step, "state": review.state,
            "applicant": review.applicant, "creator": review.creator, "digest": review.digest,
            "role_names": _roles(session, review.role_ids), "history": _history(session, review),
            "partner": review.snapshot.get("partner"),
            "dispatch_mode": review.snapshot.get("dispatch_mode", "direct") if review.kind == "outbound" else None,
            "priority": review.snapshot.get("priority", "normal") if review.kind in ("outbound", "production") else None,
            "promised_at": review.snapshot.get("promised_at"),
            "created_at": review.created_at.isoformat()}


def by_document(session, scope, actor, kind, payload, *, write=False):
    order = _document(session, scope, kind, payload["document_id"])
    if write:
        warehouse = order.warehouse_id
        _lock(session, warehouse)
        order = _document(session, scope, kind, payload["document_id"])
        if order.warehouse_id != warehouse:
            raise ConflictError("单据仓库已更改。")
        _author(session, actor, kind + ".write", warehouse, order.owner_id)
    rule, required, snapshot, digest = _facts(session, kind, order)
    query = _review_query(kind, order)
    latest = session.scalar(query.limit(1))
    revision = latest.revision if latest else 0
    version = rule.version if rule else 0
    eligible = order.state == TYPES[kind][1]
    stale = bool(latest and latest.state in LIVE and (
        latest.digest != digest or latest.rule_version != version))
    if not write:
        return {"required": required and eligible, "digest": digest, "revision": revision, "rule_version": version,
                "state": "stale" if stale else (latest.state if latest else "unsubmitted"),
                "role_names": _roles(session, rule.role_ids) if required else [],
                "can_submit": bool(eligible and required and (
                    not latest or latest.state not in LIVE or stale)),
                "can_withdraw": bool(latest and eligible and latest.state == "pending"
                                     and latest.applicant == actor),
                "history": [_view(session, r) for r in session.scalars(query)]}
    if not eligible or not required:
        raise ConflictError("单据已下达或当前无需审批，请刷新。")
    if (payload["digest"], payload["revision"], payload["rule_version"]) != (digest, revision, version):
        raise ConflictError("所见单据或申请版本已改变，请刷新。")
    action = payload["action"]
    note = payload.get("note", "")
    if action == "submit":
        if not order.created_by or not order.responsible or order.responsible == "system":
            raise ConflictError("无制单责任人证据，无法确认职责分离。")
        if latest and latest.state in LIVE:
            if not stale:
                raise ConflictError("本版单据已送审或已批准。")
            _invalidate(session, latest, actor, "单据内容变化。")
        _route(session, rule.role_ids, warehouse, order.owner_id, {actor, order.responsible, order.created_by})
        latest = Review(kind=kind, document_id=order.id, warehouse_id=warehouse,
                        owner_id=order.owner_id, document_no=order.order_no, creator=order.responsible,
                        applicant=actor, revision=revision + 1, rule_version=version,
                        snapshot=snapshot, digest=digest, role_ids=rule.role_ids,
                        step=1, role_id=rule.role_ids[0], state="pending")
        session.add(latest)
        session.flush()
    elif not latest or latest.state != "pending" or latest.applicant != actor:
        raise PermissionDenied("只有申请人能对待审申请执行此操作。")
    elif action == "withdraw":
        latest.state, latest.role_id = "withdrawn", None
    _record(session, latest, actor, action, note)
    session.flush()
    return _view(session, latest)


def _inbox(session, scope, actor, view):
    query = select(Review)
    if not scope.is_global:
        query = query.where(Review.warehouse_id.in_(scope.warehouse_ids),
                            Review.owner_id.in_(scope.owner_ids))
    person = session.scalar(select(AppPrincipal).where(
        AppPrincipal.code == actor, AppPrincipal.kind == "user", AppPrincipal.status == "active"))
    if not person:
        raise PermissionDenied("请使用有效的本人账号。")
    if view == "mine":
        return query.where(Review.applicant == actor)
    acted = exists().where(ReviewAction.review_id == Review.id,
                           ReviewAction.actor == actor, ReviewAction.action.in_(("approve", "reject")))
    if view == "processed":
        return query.where(acted)
    roles = select(AppPrincipalRole.role_id).join(AppRole).where(
        AppPrincipalRole.principal_id == person.id, AppRole.active.is_(True),
        AppRole.id.in_(_review_roles()))
    return query.where(Review.state == "pending", Review.role_id.in_(roles),
                       Review.creator != actor, Review.applicant != actor,
                       Review.snapshot["creator"].as_string() != actor, ~acted)


def inbox(session, scope, actor, payload):
    query = _inbox(session, scope, actor, payload["view"])
    if payload.get("kind"):
        query = query.where(Review.kind == payload["kind"])
    if payload.get("search"):
        query = query.where(Review.document_no.icontains(payload["search"], autoescape=True))
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = []
    for review in session.scalars(query.order_by(Review.id.desc()).offset(
            payload.get("offset", 0)).limit(payload.get("limit", 25))):
        order = _document(session, scope, review.kind, review.document_id)
        if (order.owner_id, order.warehouse_id) != (review.owner_id, review.warehouse_id):
            raise ScopeViolation("单据归属与送审记录不符。")
        products = {r.id: r.sku for r in session.scalars(select(Product).where(
            Product.id.in_([line["product_id"] for line in review.snapshot["lines"]]),
            (Product.owner_id == review.owner_id) | Product.owner_id.is_(None)))}
        rows.append({**_view(session, review), "warehouse": session.get(Warehouse, review.warehouse_id).code,
                     "owner": session.get(Owner, review.owner_id).code,
                     "lines": [{**line, "sku": products.get(line["product_id"])}
                               for line in review.snapshot["lines"]]})
    return {"rows": rows, "total": total}


def decide(session, scope, actor, payload):
    key = payload["review_id"]
    review = session.get(Review, key)
    if not review:
        raise ScopeViolation("申请不可见。")
    warehouse = review.warehouse_id
    _scope(scope, warehouse, review.owner_id)
    _lock(session, warehouse)
    review = session.scalar(_inbox(session, scope, actor, "pending").where(Review.id == key))
    if not review or review.warehouse_id != warehouse:
        raise ScopeViolation("当前无可签核的申请。")
    _author(session, actor, "approval.decide", warehouse, review.owner_id)
    if payload["step"] != review.step or payload["digest"] != review.digest:
        raise ConflictError("审批步骤或内容已变化，请刷新待办。")
    order = _document(session, scope, review.kind, review.document_id)
    rule, required, _, digest = _facts(session, review.kind, order)
    if (not required or rule.version != review.rule_version or digest != review.digest
            or order.state != TYPES[review.kind][1]):
        raise ConflictError("单据或规则已变更，请重新送审。")
    note = payload["note"].strip()
    if not note:
        raise ValidationError("请填写审批意见。")
    action = payload["action"]
    last = review.step == len(review.role_ids)
    if action == "reject" or last:
        review.state = "rejected" if action == "reject" else "approved"
        review.role_id = None
    else:
        excluded = {review.applicant, review.creator, review.snapshot["creator"], actor}
        excluded.update(e["actor"] for e in _history(session, review) if e["action"] == "approve")
        _route(session, review.role_ids[review.step:], warehouse, review.owner_id, excluded)
    _record(session, review, actor, action, note)
    if review.state == "pending":
        review.step += 1
        review.role_id = review.role_ids[review.step - 1]
    session.flush()
    return _view(session, review)


def cancel_review(session, kind, order, actor, reason="原单据已取消。"):
    """调用方已持有仓库锁。终结未执行的签核，保留历史。"""
    review = session.scalar(_review_query(kind, order).limit(1).execution_options(populate_existing=True))
    if review and review.state in LIVE:
        _invalidate(session, review, actor, reason)


def guard_release(session, kind, order, actor, scope=None):
    """在原下达事务中验证审批。之后任何失败都回滚执行事件。"""
    warehouse, owner = order.warehouse_id, order.owner_id
    session.flush()
    acquire_scope_lock(session, warehouse)
    session.expire(order)
    if scope is not None:
        _scope(scope, order.warehouse_id, order.owner_id)
    if (warehouse, owner) != (order.warehouse_id, order.owner_id):
        raise ConflictError("单据范围已变化，请重新核实。")
    if order.state in ("shipped", "closed", "cancelled"):
        raise ConflictError("单据已结束，不可下达。")
    rule = _rule(session, kind, warehouse, owner)
    if not rule:
        return
    for line in order.lines:
        session.refresh(line)
    _, required, snapshot, digest = _facts(session, kind, order)
    review = session.scalar(_review_query(kind, order).limit(1).execution_options(populate_existing=True))
    if review and review.state == "executed":
        if kind == "outbound" and review.snapshot["staging_location_id"] is None:
            # 原意图未指定暂存位，派工时按授权补定，补分配仍比对原业务字段。
            digest = digest_scope({**snapshot, "staging_location_id": None})
        if review.digest != digest:
            raise ConflictError("已下达单据的业务意图已变更，须按原单处理。")
        return
    if kind == "outbound" and order.state != "open":
        return
    if not required:
        if review and review.state in LIVE:
            _invalidate(session, review, actor, "内容变更后无需审批，原审批失效。")
        return
    if not review or review.digest != digest or review.rule_version != rule.version:
        raise ConflictError("本版单据需要业务审批，请先送审。")
    if review.state != "approved":
        raise ConflictError("业务审批尚未通过，请在单据中查看进度。")
    review.state = "executed"
    _record(session, review, actor, "execute", {"inbound": "入库下达", "outbound": "出库分配", "production": "生产工单下达"}[kind])
    session.flush()
