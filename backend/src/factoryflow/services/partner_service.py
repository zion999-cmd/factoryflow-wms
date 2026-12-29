"""Business partners (P0007 foundation rules §3, partner design).

A partner is the other side of a warehouse transaction. It is deliberately *not* an owner:
`owner` decides who may hold stock, `partner` records who delivers, receives or carries it. One
enterprise code identifies one party; roles are a fixed vocabulary; and each owner link is an
explicit authorisation, so a partner never leaks across owners by accident.

Scope rules implemented here (rules §3):

* a caller sees a partner only through an owner link inside its own owner scope, or as a global
  administrator;
* attaching an owner link requires the caller to hold that owner — a limited account cannot pull
  a partner into a scope it does not already have, nor widen a partner's reach;
* detaching the last owner link is refused: a partner with no owner is enterprise-shared and
  must be managed deliberately, not by quietly removing the last link;
* reducing a shared partner's owner set requires either global authority or a link set the
  caller covers completely, so a single-site account cannot orphan the other owners.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from factoryflow.audit.security import audit_business
from factoryflow.domain.masterdata import Owner
from factoryflow.domain.partner import PARTNER_ROLES, Partner, PartnerOwner, PartnerRole
from factoryflow.errors import ConflictError, NotFoundError, ValidationError
from factoryflow.security import PermissionDenied

MAX_LIMIT = 100
DEFAULT_LIMIT = 30


def _scope_owners(scope) -> list[int] | None:
    """`None` means the caller is global; otherwise the owners it may act for."""
    if scope is None or getattr(scope, "is_global", False):
        return None
    return sorted(scope.owner_ids)


def _partner_owner_ids(session: Session, partner_id: int) -> list[int]:
    return sorted(session.scalars(
        select(PartnerOwner.owner_id).where(PartnerOwner.partner_id == partner_id, PartnerOwner.active.is_(True))).all())


def _visible(session: Session, scope, partner_id: int) -> bool:
    owners = _scope_owners(scope)
    if owners is None:
        return True
    links = _partner_owner_ids(session, partner_id)
    return bool(set(links) & set(owners))


def _load(session: Session, scope, partner_id: int) -> Partner:
    partner = session.get(Partner, partner_id)
    if partner is None or not _visible(session, scope, partner.id):
        # Absent and out-of-scope are answered identically: a probe must not learn that another
        # owner's partner exists (rules §3).
        raise NotFoundError(f"unknown partner {partner_id}")
    return partner


def _row(session: Session, partner: Partner, scope) -> dict[str, Any]:
    """A partner as the caller may see it: only its own owner links are disclosed."""
    owners = _scope_owners(scope)
    links = _partner_owner_ids(session, partner.id)
    if owners is not None:
        links = [owner_id for owner_id in links if owner_id in owners]
    roles = list(session.scalars(
        select(PartnerRole.role).where(PartnerRole.partner_id == partner.id)
        .order_by(PartnerRole.role)).all())
    codes = {}
    if links:
        codes = dict(session.execute(
            select(Owner.id, Owner.code).where(Owner.id.in_(links))).all())
    return {"id": partner.id, "code": partner.code, "name": partner.name,
            "active": partner.active, "version": partner.version, "roles": roles,
            "classification": partner.classification,
            "owner_ids": links,
            "owners": [{"id": owner_id, "code": codes.get(owner_id)}
                       for owner_id in links]}


def list_partners(session: Session, *, scope, search: str | None = None,
                  owner_id: int | None = None, active: bool | None = None,
                  roles: list[str] | None = None, offset: int = 0,
                  limit: int = DEFAULT_LIMIT) -> dict:
    if offset < 0 or limit < 1 or limit > 200:
        raise ValidationError("offset must be >= 0 and limit between 1 and 200")
    stmt = _filtered(scope, search, owner_id, active, roles)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(session.scalars(
        stmt.order_by(Partner.code, Partner.id).offset(offset).limit(limit)).all())
    return {"total": int(total), "offset": offset, "limit": limit,
            "rows": [_row(session, partner, scope) for partner in rows]}


def export_partners(session, *, scope):
    stmt = _filtered(scope, None, None, None, None).order_by(Partner.code, Partner.id)
    return [_row(session, partner, scope) for partner in session.scalars(stmt)]


def _filtered(scope, search, owner_id, active, roles):
    owners = _scope_owners(scope)
    if owners is not None and owner_id is not None and int(owner_id) not in owners:
        raise PermissionDenied("owner outside the authorised scope")

    stmt = select(Partner)
    if owners is None:
        if owner_id is not None:
            stmt = stmt.where(Partner.id.in_(
                select(PartnerOwner.partner_id).where(PartnerOwner.owner_id == int(owner_id), PartnerOwner.active.is_(True))))
    else:
        # Scope is a SQL predicate: filter and count before paging.
        scoped = select(PartnerOwner.partner_id).where(
            PartnerOwner.owner_id.in_(owners or [-1]), PartnerOwner.active.is_(True))
        if owner_id is not None:
            scoped = scoped.where(PartnerOwner.owner_id == int(owner_id))
        stmt = stmt.where(Partner.id.in_(scoped))
    if search:
        needle = f"%{search.strip()}%"
        stmt = stmt.where(or_(Partner.code.ilike(needle), Partner.name.ilike(needle)))
    if active is not None:
        stmt = stmt.where(Partner.active.is_(active))
    if roles:
        for role in roles:
            if role not in PARTNER_ROLES:
                raise ValidationError(f"unknown partner role {role!r}",
                                      details={"allowed": list(PARTNER_ROLES)})
        stmt = stmt.where(Partner.id.in_(
            select(PartnerRole.partner_id).where(PartnerRole.role.in_(roles))))
    return stmt


def describe_partner(session: Session, *, scope, partner_id: int | None = None,
                     code: str | None = None) -> dict:
    if partner_id is None and not code:
        raise ValidationError("partner_id or code is required")
    if partner_id is not None:
        partner = _load(session, scope, int(partner_id))
    else:
        partner = session.scalar(select(Partner).where(Partner.code == code))
        if partner is None or not _visible(session, scope, partner.id):
            raise NotFoundError(f"unknown partner {code!r}")
    row = _row(session, partner, scope)
    # The count is the visible count: a caller must not learn how many other owners hold a
    # shared partner (P0007 review §3).
    row["owner_count"] = len(row["owner_ids"])
    return row


def _clean_roles(roles: list[str] | None) -> list[str]:
    values = [str(role).strip().upper() for role in (roles or []) if str(role).strip()]
    unknown = sorted(set(values) - set(PARTNER_ROLES))
    if unknown:
        raise ValidationError(f"unknown partner role(s): {', '.join(unknown)}",
                              details={"allowed": list(PARTNER_ROLES)})
    return sorted(set(values))


def _assert_owner_readable(session: Session, scope, owner_id: int) -> None:
    if session.get(Owner, owner_id) is None:
        raise ValidationError(f"unknown owner {owner_id}")
    owners = _scope_owners(scope)
    if owners is not None and int(owner_id) not in owners:
        raise PermissionDenied("owner outside the authorised scope")


def _assert_covers_links(scope, links: list[int]) -> None:
    """Reducing a partner's owners must not orphan links the caller cannot see."""
    owners = _scope_owners(scope)
    if owners is None:
        return
    if set(links) - set(owners):
        # Deliberately no ids, no count: the refusal says *that* the partner is shared, never
        # which other owners hold it (review §5).
        raise PermissionDenied(
            "this partner is shared with owners outside your scope")


def create_partner(session: Session, *, code: str, name: str, roles: list[str],
                   owner_ids: list[int], actor: str, scope, classification=None) -> dict:
    code = str(code or "").strip()
    name = str(name or "").strip()
    if not code or len(code) > 64:
        raise ValidationError("code is required and must be at most 64 characters")
    if not name or len(name) > 200:
        raise ValidationError("name is required and must be at most 200 characters")
    role_values = _clean_roles(roles)
    if not role_values:
        raise ValidationError("a partner needs at least one role",
                              details={"allowed": list(PARTNER_ROLES)})
    owner_values = [int(owner) for owner in dict.fromkeys(owner_ids or [])]
    if not owner_values:
        raise ValidationError("a partner needs at least one owner link")
    for owner_id in owner_values:
        _assert_owner_readable(session, scope, owner_id)
    if session.scalar(select(Partner).where(Partner.code == code)) is not None:
        raise ConflictError(f"partner {code!r} already exists")
    partner = Partner(code=code, name=name, active=True, version=1, classification=classification)
    session.add(partner)
    try:
        session.flush()
    except IntegrityError as error:
        raise ConflictError(f"partner {code!r} already exists") from error
    for role in role_values:
        session.add(PartnerRole(partner_id=partner.id, role=role))
    for owner_id in owner_values:
        session.add(PartnerOwner(partner_id=partner.id, owner_id=owner_id, active=True))
    session.flush()
    audit_business(session, action="partner.created", entity="partner",
                   entity_id=partner.id, actor=actor,
                   metadata={"code": code, "roles": role_values, "classification": classification,
                             "owner_ids": owner_values})
    return _row(session, partner, scope)


def _assert_version(partner: Partner, expected_version: int | None) -> None:
    if expected_version is not None and int(expected_version) != partner.version:
        raise ConflictError(f"partner {partner.code!r} has changed since version "
                            f"{expected_version}", details={"current_version": partner.version})


def update_partner(session: Session, *, scope, partner_id: int, expected_version: int,
                   name: str | None = None, roles: list[str] | None = None,
                   actor: str, classification=...) -> dict:
    _assert_covers_links(scope, _partner_owner_ids(session, partner_id))
    partner = _load(session, scope, partner_id)
    _assert_version(partner, expected_version)
    before = {"name": partner.name, "classification": partner.classification}
    if classification is not ...:
        partner.classification = classification
    if name is not None:
        text = str(name).strip()
        if not text or len(text) > 200:
            raise ValidationError("name is required and must be at most 200 characters")
        partner.name = text
    if roles is not None:
        role_values = _clean_roles(roles)
        if not role_values:
            raise ValidationError("a partner needs at least one role")
        for row in session.scalars(select(PartnerRole).where(
                PartnerRole.partner_id == partner.id)).all():
            session.delete(row)
        session.flush()
        for role in role_values:
            session.add(PartnerRole(partner_id=partner.id, role=role))
    partner.version += 1
    session.flush()
    audit_business(session, action="partner.updated", entity="partner",
                   entity_id=partner.id, actor=actor,
                   metadata={"before": before, "after": {"name": partner.name,
                                                          "classification": partner.classification}})
    return _row(session, partner, scope)


def set_partner_active(session: Session, *, scope, partner_id: int, expected_version: int,
                       active: bool, actor: str) -> dict:
    _assert_covers_links(scope, _partner_owner_ids(session, partner_id))
    partner = _load(session, scope, partner_id)
    _assert_version(partner, expected_version)
    if partner.active is not active:
        partner.active = active
        partner.version += 1
        session.flush()
        audit_business(session, action=f"partner.{(active and 'enabled') or 'disabled'}",
                       entity="partner", entity_id=partner.id, actor=actor,
                       metadata={"before": {"active": not active},
                                 "after": {"active": active}})
    return _row(session, partner, scope)


def attach_owner(session: Session, *, scope, partner_id: int, owner_id: int,
                 expected_version: int, actor: str) -> dict:
    """Link an owner. Only an owner the caller already holds may be attached."""
    partner = _load(session, scope, partner_id)
    _assert_version(partner, expected_version)
    _assert_owner_readable(session, scope, owner_id)
    existing = session.scalar(select(PartnerOwner).where(
        PartnerOwner.partner_id == partner.id, PartnerOwner.owner_id == int(owner_id)))
    if existing is None or not existing.active:
        if existing is None:
            session.add(PartnerOwner(partner_id=partner.id, owner_id=int(owner_id), active=True))
        else:
            existing.active = True
        partner.version += 1
        session.flush()
        audit_business(session, action="partner.owner_attached", entity="partner",
                       entity_id=partner.id, actor=actor,
                       metadata={"owner_id": int(owner_id)})
    return _row(session, partner, scope)


def detach_owner(session: Session, *, scope, partner_id: int, owner_id: int,
                 expected_version: int, actor: str) -> dict:
    """Remove an owner link, never the last one and never one the caller cannot see."""
    links = _partner_owner_ids(session, partner_id)
    _assert_covers_links(scope, links)
    partner = _load(session, scope, partner_id)
    _assert_version(partner, expected_version)
    _assert_owner_readable(session, scope, owner_id)
    if int(owner_id) not in links:
        # No echo of which owners are linked: the refusal says the link does not exist.
        raise NotFoundError("owner link not found for this partner")
    if len(links) == 1:
        raise ValidationError(
            "a partner must keep at least one owner link; disable the partner instead")
    row = session.scalar(select(PartnerOwner).where(
        PartnerOwner.partner_id == partner.id, PartnerOwner.owner_id == int(owner_id)))
    session.delete(row)
    partner.version += 1
    session.flush()
    audit_business(session, action="partner.owner_detached", entity="partner",
                   entity_id=partner.id, actor=actor, metadata={"owner_id": int(owner_id)})
    return _row(session, partner, scope)


def lock_changes(session, context, rights):
    """All partner changes and new document bindings share the configuration boundary."""
    from factoryflow.services.locked_access import require_grants
    from factoryflow.services.locks import acquire_admin_lock, acquire_config_lock

    if context is not None:
        context.require_permissions(rights)
        acquire_admin_lock(session)
    acquire_config_lock(session)
    session.flush()
    session.expire_all()
    if context is not None:
        if context.global_scope:
            rights = rights | {"*.global"}
        require_grants(session, context, rights, set(context.warehouse_ids), set(context.owner_ids))


def classify(session, ref):
    if ref is None:
        return None
    from factoryflow.domain.definitions import DefinitionItem

    item = session.scalar(select(DefinitionItem).filter_by(
        group_code="partner.category", code=ref["code"]).with_for_update(read=True)
        .execution_options(populate_existing=True))
    if not item or not item.active or item.version != ref["version"]:
        raise ConflictError("伙伴分类已变更或停用，请在业务伙伴页重新选择或解除分类。")
    return dict(code=item.code, version=item.version, name=item.name)


def bind_order(session, context, payload, role):
    if "partner" not in payload:
        return {}
    if context is None:
        raise PermissionDenied("关联伙伴须使用已授权账号。")
    if role == "SUPPLIER" and payload.get("kind", "supplier") != "supplier":
        raise ValidationError("供应商仅适用于采购入库需求。")
    needed = "inbound.write" if role == "SUPPLIER" else "outbound.write"
    lock_changes(session, context, {needed, "masterdata.read"})
    ref = payload["partner"]
    partner = session.scalar(select(Partner).join(PartnerOwner).join(
        PartnerRole, PartnerRole.partner_id == Partner.id).where(
            Partner.id == ref["id"], Partner.active.is_(True),
            PartnerOwner.owner_id == payload["owner_id"], PartnerOwner.active.is_(True),
            PartnerRole.role == role,
        ).with_for_update(read=True).execution_options(populate_existing=True))
    if partner is None:
        raise NotFoundError("未找到该货主下具有相应角色的有效伙伴。")
    _assert_version(partner, ref["version"])
    category = classify(session, partner.classification)
    return dict(partner_id=partner.id, partner_snapshot=dict(
        code=partner.code, name=partner.name, version=partner.version, role=role,
        classification=category,
    ))
