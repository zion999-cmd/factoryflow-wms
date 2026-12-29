"""敏感身份授权。与业务审批共用持久化请求、时效和一次性核销。"""
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from factoryflow.approvals import (
    ApprovalRequest, DatabaseApprovalVerifier, digest_scope, request_approval,
    record_decision, IDENTITY_REVIEW,
)
from factoryflow.audit.models import AuditEvent
from factoryflow.errors import ConflictError, ValidationError
from factoryflow.identity import (
    AppPrincipal, AppPrincipalRole, AppRole, UserSession, principal_permissions,
    principal_scopes, role_permissions,
)
from factoryflow.security import PermissionDenied
from factoryflow.services.locks import acquire_admin_lock

ADMIN = "admin.identity"
REVIEW = "admin.authorize"


def principal(db, code):
    user = db.scalar(select(AppPrincipal).where(AppPrincipal.code == code))
    if not user:
        raise HTTPException(404, "未找到账号")
    return user


def locked_person(db, context, allowed=(ADMIN,)):
    if context.delegation or context.principal.principal_type.value != "user":
        raise PermissionDenied("必须由本人操作")
    acquire_admin_lock(db)
    db.expire_all()
    user = principal(db, context.principal.principal_id)
    live = db.scalar(select(UserSession.id).where(
        UserSession.principal_id == user.id, UserSession.session_id == context.session_id,
        UserSession.revoked_at.is_(None), UserSession.expires_at > func.clock_timestamp()))
    held = principal_permissions(db, user)
    if (not live or user.status != "active" or user.kind != "user"
            or held != set(context.permissions) or not held.intersection(allowed)):
        raise PermissionDenied("授权已变化，请重新登录")
    return user.code


def sensitive(perms):
    # Even newly introduced, non-read permissions require review by default.
    return any(not p.endswith(".read") for p in perms)


def _snapshot(db, code):
    person = principal(db, code)
    wh, owners = principal_scopes(db, person)
    roles = db.execute(select(AppRole.code, AppRole.version, AppRole.active)
                       .join(AppPrincipalRole).where(AppPrincipalRole.principal_id == person.id)
                       .order_by(AppRole.code)).all()
    revision = db.scalar(select(func.max(AuditEvent.id)).where(
        AuditEvent.entity_type == "app_principal", AuditEvent.entity_id == code))
    return dict(code=code, kind=person.kind, status=person.status, delegator=person.delegator_code,
                permissions=sorted(principal_permissions(db, person)), warehouses=sorted(wh),
                owners=sorted(owners), roles=[list(r) for r in roles], revision=revision)


def _facts(db, actor, change):
    subjects = {change["target"]}
    role = None
    if "role" in change:
        r = db.scalar(select(AppRole).where(AppRole.code == change["role"]))
        if not r:
            raise HTTPException(404, "找不到岗位")
        role = dict(code=r.code, version=r.version, active=r.active, permissions=role_permissions(db, r))
        if change["action"] in ("edit", "enable"):
            subjects = set(db.scalars(select(AppPrincipal.code).join(AppPrincipalRole)
                                       .where(AppPrincipalRole.role_id == r.id)))
    if change["action"] == "delegate":
        subjects.add(change["delegator"])
    return dict(change=change, role=role, requester=_snapshot(db, actor),
                people=[_snapshot(db, code) for code in sorted(subjects)])


def _independent(db, reviewer, facts):
    person = principal(db, reviewer)
    if (person.kind != "user" or person.status != "active"
            or principal_permissions(db, person) != {REVIEW}
            or reviewer == facts["requester"]["code"]
            or any(reviewer in (p["code"], p["delegator"]) for p in facts["people"])):
        raise PermissionDenied("授权复核须由无利益关系的独立人员执行")


def _forbid_self(actor, people):
    if any(actor in (p["code"], p["delegator"]) for p in people):
        raise PermissionDenied("不得向本人或自己的代理授予权限")


def require(db, actor, action, target, **params):
    """Persist a pending request or consume one matching approval in the mutation transaction."""
    change = dict(action=action, target=target, **params)
    facts = _facts(db, actor, change)
    _forbid_self(actor, facts["people"])
    if not facts["people"]:
        return
    fingerprint = digest_scope(facts)
    row = db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.capability_id == IDENTITY_REVIEW, ApprovalRequest.requested_by == actor,
        ApprovalRequest.scope_digest == fingerprint, ApprovalRequest.status.in_(["requested", "approved"]),
        ApprovalRequest.expires_at > func.clock_timestamp()).order_by(ApprovalRequest.id.desc()).with_for_update())
    if row is None:
        row = request_approval(db, capability_id=IDENTITY_REVIEW, scope=facts,
                               requested_by=actor, approved_for=actor)
        # No identity change has been attempted. Preserve only the independent review request.
        db.commit()
    if row.status != "approved":
        raise HTTPException(409, "已送交独立授权复核，尚未变更。请在系统管理查看进度，通过后原申请人按原内容重新提交。")
    if row.scope != facts or row.approved_for != actor or not row.decided_by:
        raise ConflictError("授权依据已变化")
    _independent(db, row.decided_by, facts)
    verifier = DatabaseApprovalVerifier(db)
    verifier.consume(verifier.verify(row.approval_id, executor=actor), executor=actor)


def grant(db, actor, code, role):
    user = principal(db, code)
    if actor in (code, user.delegator_code):
        raise PermissionDenied("不得自授岗位")
    existing = db.scalar(select(AppPrincipalRole.id).where(
        AppPrincipalRole.principal_id == user.id, AppPrincipalRole.role_id == role.id))
    if existing:
        return
    perms = set(role_permissions(db, role))
    held = principal_permissions(db, user)
    _check_combination(user, held | perms)
    if sensitive(perms) or (sensitive(held) and perms - held):
        require(db, actor, "grant", code, role=role.code)


def _check_combination(person, perms):
    if REVIEW in perms and perms != {REVIEW}:
        raise ValidationError("独立授权复核人不得兼任其他岗位")
    if {REVIEW, ADMIN}.intersection(perms) and person.kind != "user":
        raise ValidationError("平台管理与授权复核只能由人员账号承担")


def exclude_own_role(db, actor, code):
    """Called under the administration lock, including for reductions and disable."""
    if db.scalar(select(AppPrincipalRole.role_id)
                 .join(AppPrincipal, AppPrincipal.id == AppPrincipalRole.principal_id)
                 .join(AppRole, AppRole.id == AppPrincipalRole.role_id)
                 .where(AppRole.code == code, AppPrincipal.code == actor)):
        raise PermissionDenied("不能修改本人持有的角色，请由其他管理员操作")


def edit(db, actor, code, version, *, proposed=None):
    role = db.scalar(select(AppRole).where(AppRole.code == code))
    if not role or version != role.version:
        raise ConflictError("角色版本已变化")
    old = set(role_permissions(db, role))
    if REVIEW in old or (proposed and REVIEW in proposed):
        raise PermissionDenied("使用独立的授权复核岗位，禁止更改其权限")
    new = old if proposed is None else proposed
    if (proposed is None and role.active) or (proposed is not None and not new - old):
        return
    holders = db.scalars(select(AppPrincipal).join(AppPrincipalRole)
                         .where(AppPrincipalRole.role_id == role.id)).all()
    if not holders:
        return
    for user in holders:
        if actor in (user.code, user.delegator_code):
            raise PermissionDenied("不能扩大本人已有角色权限")
        _check_combination(user, principal_permissions(db, user) | new)
    if sensitive(new) or any(sensitive(principal_permissions(db, u)) for u in holders):
        require(db, actor, "enable" if proposed is None else "edit", code,
                role=code, permissions=sorted(new))


def protect(db, actor, code, action):
    user = principal(db, code)
    if actor in (code, user.delegator_code):
        raise PermissionDenied("不能为本人或本人的代理重置凭据或提升权限")
    held = principal_permissions(db, user)
    if action == "reset" and user.kind != "user":
        raise ValidationError("只能重置人员账号口令")
    if sensitive(held):
        require(db, actor, action, code)


def scopes(db, actor, code, body):
    user = principal(db, code)
    wh, owners = principal_scopes(db, user)
    requested = set(body.warehouse_ids) if body.warehouse_ids is not None else wh
    partners = set(body.owner_ids) if body.owner_ids is not None else owners
    if requested - wh or partners - owners:
        if actor in (code, user.delegator_code):
            raise PermissionDenied("禁止扩大本人或本人代理的范围")
        if sensitive(principal_permissions(db, user)):
            require(db, actor, "scope", code, warehouses=sorted(requested), owners=sorted(partners))


def last_reviewer(db, *, code=None, role=None):
    candidates = db.scalars(select(AppPrincipal).join(AppPrincipalRole).where(
        AppPrincipal.kind == "user", AppPrincipal.status == "active",
        AppPrincipalRole.role_id.in_(_review_roles())).distinct())
    before = [u for u in candidates if principal_permissions(db, u) == {REVIEW}]
    if not before:
        return
    for user in before:
        if code and user.code != code:
            return
        if role and db.scalar(select(AppRole.id).join(AppPrincipalRole).where(
                AppPrincipalRole.principal_id == user.id, AppRole.active.is_(True),
                AppRole.code != role, AppRole.id.in_(_review_roles()))):
            return
    raise ConflictError("须保留至少一名独立授权复核人")


def _review_roles():
    from factoryflow.identity import AppRolePermission
    return select(AppRolePermission.role_id).where(AppRolePermission.permission == REVIEW)


def decide(db, context, approval_id, approve, note, **flow):
    actor = locked_person(db, context, (REVIEW,))
    row = db.scalar(select(ApprovalRequest).where(ApprovalRequest.approval_id == approval_id,
                    ApprovalRequest.capability_id == IDENTITY_REVIEW).with_for_update())
    if not row:
        raise HTTPException(404, "未找到授权复核")
    if row.status != "requested" or row.expires_at <= datetime.now(timezone.utc):
        raise ConflictError("复核已处理或过期")
    _independent(db, actor, row.scope)
    if approve:
        facts = _facts(db, row.requested_by, row.scope["change"])
        if (digest_scope(facts) != row.scope_digest or row.scope != facts
                or ADMIN not in facts["requester"]["permissions"]
                or facts["requester"]["status"] != "active"):
            raise ConflictError("人员、范围或角色已变化，请退回并重新提出申请")
    if not note or not note.strip() or len(note) > 200:
        raise ValidationError("请提供 1 到 200 字的复核意见")
    record_decision(db, row, actor, approve, note, row.requested_by, **flow)
    db.commit()
    return {"status": row.status}
