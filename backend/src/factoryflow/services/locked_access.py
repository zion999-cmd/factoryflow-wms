"""Validate real sessions and effective grants under the caller’s admin and warehouse locks."""

from datetime import datetime, timezone
from sqlalchemy import select
from factoryflow.identity import (
    AppPrincipal,
    UserSession,
    active_delegation,
    principal_permissions,
    principal_scopes,
)
from factoryflow.security import PermissionDenied, ScopeViolation


def require_current(db, context, rights, wh, owner):
    require_grants(db, context, rights, {wh}, {owner})


def require_grants(
    db, context, rights, warehouse_ids, owner_ids, *, restricted_service=False
):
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
            raise PermissionDenied("当前作业授权已变化。")
        if restricted_service and "*.global" in current:
            raise PermissionDenied("请使用明确限定范围的专用服务。")
        warehouses, owners = principal_scopes(db, actor)
        if "*.global" not in current and (
            not warehouse_ids <= warehouses or not owner_ids <= owners
        ):
            raise ScopeViolation()
        if name == code and not db.scalar(
            select(UserSession.id)
            .filter_by(
                session_id=context.session_id, principal_id=actor.id, revoked_at=None
            )
            .where(UserSession.expires_at > datetime.now(timezone.utc))
        ):
            raise PermissionDenied("会话已失效，请重新登录。")
