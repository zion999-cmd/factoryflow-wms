"""Production identity: principals, roles, scopes and server-side sessions.

The database is the authority. A request becomes an :class:`AuthorizationContext` only
after :class:`DatabaseCredentialVerifier` has read the session row, the principal, its
roles and its persisted scopes.

Passwords use Argon2id (`argon2-cffi`, P0005.1 decision 1). Session tokens are opaque
random strings and only their SHA-256 digest is stored, so a database dump does not
hand out working credentials.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import Mapped, Session, mapped_column

from factoryflow.db import Base
from factoryflow.errors import ValidationError
from factoryflow.security import (
    AuthorizationContext,
    Delegation,
    PrincipalType,
    TrustedPrincipal,
    Unauthenticated,
)
from factoryflow.security import build_authorization_context

KINDS = ("user", "service", "device", "agent")
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
SESSION_HOURS = 12
_hasher = PasswordHasher()


class AuthError(Exception):
    """Identity administration / authentication failure (never leaks secrets)."""


class AppPrincipal(Base):
    __tablename__ = "app_principal"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="user")
    display_name: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    delegator_code: Mapped[str | None] = mapped_column(String(64))
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AppRole(Base):
    __tablename__ = "app_role"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    is_admin: Mapped[bool] = mapped_column(default=False)
    #: Bumped on every permission change; a replace must present the version it saw (P0007).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    #: A disabled role grants nothing. It is not deleted: history and audit stay readable.
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class AppRolePermission(Base):
    __tablename__ = "app_role_permission"
    __table_args__ = (UniqueConstraint("role_id", "permission", name="uq_app_role_permission"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("app_role.id", ondelete="CASCADE"))
    permission: Mapped[str] = mapped_column(String(64))


class AppPrincipalRole(Base):
    __tablename__ = "app_principal_role"
    __table_args__ = (UniqueConstraint("principal_id", "role_id", name="uq_app_principal_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    principal_id: Mapped[int] = mapped_column(
        ForeignKey("app_principal.id", ondelete="CASCADE")
    )
    role_id: Mapped[int] = mapped_column(ForeignKey("app_role.id", ondelete="CASCADE"))


class AppWarehouseScope(Base):
    __tablename__ = "app_warehouse_scope"
    __table_args__ = (UniqueConstraint("principal_id", "warehouse_id", name="uq_app_wh_scope"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    principal_id: Mapped[int] = mapped_column(
        ForeignKey("app_principal.id", ondelete="CASCADE")
    )
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouse.id"))


class AppOwnerScope(Base):
    __tablename__ = "app_owner_scope"
    __table_args__ = (UniqueConstraint("principal_id", "owner_id", name="uq_app_owner_scope"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    principal_id: Mapped[int] = mapped_column(
        ForeignKey("app_principal.id", ondelete="CASCADE")
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id"))


class AppDelegation(Base):
    """An agent may act for a user, inside a validity window, and never wider."""

    __tablename__ = "app_delegation"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_code: Mapped[str] = mapped_column(String(64), index=True)
    delegator_code: Mapped[str] = mapped_column(String(64), index=True)
    purpose: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(16), default="active")
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class UserSession(Base):
    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(String(36), unique=True)
    principal_id: Mapped[int] = mapped_column(
        ForeignKey("app_principal.id", ondelete="CASCADE"), index=True
    )
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delegated_by: Mapped[str | None] = mapped_column(String(64))


# --------------------------------------------------------------------------- hashing
def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValidationError("a password must be at least 8 characters")
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        return _hasher.verify(stored, password)
    except (VerifyMismatchError, VerificationError):
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------- audit
def _success(session, action, *, actor, entity, entity_id, reason_code=None, metadata=None):
    """Successful management actions must commit or roll back with the change."""
    from factoryflow.audit.service import record_audit

    record_audit(session, action=action, entity_type=entity, entity_id=entity_id,
                 actor_id=actor, reason_code=reason_code, metadata=metadata or {})


def _audit(action: str, *, actor: str, entity: str, entity_id: str,
           reason_code: str | None = None, metadata: dict | None = None) -> None:
    """Persist a security/management event in its own short transaction.

    A refused management action must leave evidence even though the request's own
    transaction rolls back, so this never rides on the caller's session.
    """
    from factoryflow.audit.service import record_audit
    from factoryflow.db import get_engine
    from sqlalchemy.orm import sessionmaker

    session = sessionmaker(bind=get_engine(), expire_on_commit=False)()
    try:
        record_audit(session, action=action, entity_type=entity, entity_id=entity_id,
                     actor_id=actor, reason_code=reason_code, metadata=metadata or {})
        session.commit()
    except Exception:  # never let audit failure mask the business answer
        session.rollback()
    finally:
        session.close()


# ------------------------------------------------------------------------- admin API
def create_principal(
    session: Session,
    *,
    code: str,
    kind: str = "user",
    display_name: str = "",
    password: str | None = None,
    delegator_code: str | None = None,
    actor: str = "admin",
) -> AppPrincipal:
    if kind not in KINDS:
        raise ValidationError(f"unknown principal kind {kind!r}")
    if session.scalar(select(AppPrincipal).where(AppPrincipal.code == code)):
        raise AuthError(f"principal {code!r} already exists")
    if kind == "user" and not password:
        raise ValidationError("a user principal needs an initial password")
    if kind == "agent" and not delegator_code:
        raise ValidationError("an agent principal must name the user it acts for")
    principal = AppPrincipal(
        code=code, kind=kind, display_name=display_name or code,
        status="active", password_hash=hash_password(password) if password else None,
        delegator_code=delegator_code,
    )
    session.add(principal)
    session.flush()
    _success(session, "identity.principal_created", actor=actor, entity="app_principal",
           entity_id=principal.code, metadata={"kind": kind})
    return principal


def create_service_principal(session: Session, *, code: str, display_name: str = ""
                             ) -> tuple[AppPrincipal, str]:
    """Service/device principals get an opaque secret, shown once and stored hashed."""
    secret = secrets.token_urlsafe(32)
    principal = create_principal(session, code=code, kind="service",
                                 display_name=display_name)
    principal.password_hash = hash_password(secret)
    session.flush()
    return principal, secret


def rotate_service_credential(session: Session, *, code: str) -> str:
    principal = _principal(session, code, lock=True)
    if principal.kind not in ("service", "device"):
        raise ValidationError("only service/device principals rotate credentials")
    secret = secrets.token_urlsafe(32)
    principal.password_hash = hash_password(secret)
    _end_access(session, principal)
    session.flush()
    return secret


def set_password(session: Session, *, code: str, password: str,
                 actor: str = "admin") -> AppPrincipal:
    principal = _principal(session, code, lock=True)
    principal.password_hash = hash_password(password)
    _end_access(session, principal)
    principal.failed_logins = 0
    principal.locked_until = None
    session.flush()
    _success(session, "identity.password_reset", actor=actor, entity="app_principal",
           entity_id=principal.code)
    return principal


def set_status(session: Session, *, code: str, status: str,
               actor: str = "admin") -> AppPrincipal:
    if status not in ("active", "disabled"):
        raise ValidationError(f"unknown status {status!r}")
    principal = _principal(session, code, lock=True)
    principal.status = status
    if status == "disabled":
        _end_access(session, principal)
    session.flush()
    _success(session, "identity.status_changed", actor=actor, entity="app_principal",
           entity_id=principal.code, metadata={"status": status})
    return principal


def grant_role(session: Session, *, code: str, role_code: str,
               actor: str = "admin") -> AppPrincipalRole:
    principal = _principal(session, code)
    role = session.scalar(select(AppRole).where(AppRole.code == role_code))
    if role is None:
        raise AuthError(f"unknown role {role_code!r}")
    existing = session.scalar(
        select(AppPrincipalRole).where(
            AppPrincipalRole.principal_id == principal.id,
            AppPrincipalRole.role_id == role.id,
        )
    )
    if existing is not None:
        return existing
    link = AppPrincipalRole(principal_id=principal.id, role_id=role.id)
    session.add(link)
    session.flush()
    _success(session, "identity.role_granted", actor=actor, entity="app_principal",
           entity_id=principal.code, metadata={"role": role_code})
    return link


def revoke_role(session: Session, *, code: str, role_code: str,
                actor: str = "admin") -> None:
    principal = _principal(session, code)
    role = session.scalar(select(AppRole).where(AppRole.code == role_code))
    if role is None:
        return
    link = session.scalar(
        select(AppPrincipalRole).where(
            AppPrincipalRole.principal_id == principal.id,
            AppPrincipalRole.role_id == role.id,
        )
    )
    if link is not None:
        session.delete(link)
        session.flush()
        _success(session, "identity.role_revoked", actor=actor, entity="app_principal",
               entity_id=principal.code, metadata={"role": role_code})


def set_scopes(
    session: Session,
    *,
    code: str,
    warehouse_ids: set[int] | None = None,
    owner_ids: set[int] | None = None,
    actor: str = "admin",
) -> None:
    principal = _principal(session, code)
    if warehouse_ids is not None:
        for row in session.scalars(
            select(AppWarehouseScope).where(AppWarehouseScope.principal_id == principal.id)
        ).all():
            session.delete(row)
        session.flush()
        for warehouse_id in sorted(warehouse_ids):
            session.add(AppWarehouseScope(principal_id=principal.id,
                                          warehouse_id=int(warehouse_id)))
    if owner_ids is not None:
        for row in session.scalars(
            select(AppOwnerScope).where(AppOwnerScope.principal_id == principal.id)
        ).all():
            session.delete(row)
        session.flush()
        for owner_id in sorted(owner_ids):
            session.add(AppOwnerScope(principal_id=principal.id, owner_id=int(owner_id)))
    session.flush()
    _success(session, "identity.scopes_changed", actor=actor, entity="app_principal",
           entity_id=principal.code,
           metadata={"warehouse_ids": sorted(warehouse_ids or []),
                     "owner_ids": sorted(owner_ids or [])})


def create_role(
    session: Session, *, code: str, name: str = "", permissions: set[str] | None = None,
    is_admin: bool = False,
) -> AppRole:
    role = session.scalar(select(AppRole).where(AppRole.code == code))
    if role is None:
        role = AppRole(code=code, name=name or code, is_admin=is_admin)
        session.add(role)
        session.flush()
    for permission in sorted(permissions or set()):
        exists = session.scalar(
            select(AppRolePermission).where(
                AppRolePermission.role_id == role.id,
                AppRolePermission.permission == permission,
            )
        )
        if exists is None:
            session.add(AppRolePermission(role_id=role.id, permission=permission))
    session.flush()
    return role


def role_permissions(session: Session, role: AppRole) -> list[str]:
    return list(session.scalars(
        select(AppRolePermission.permission)
        .where(AppRolePermission.role_id == role.id)
        .order_by(AppRolePermission.permission)).all())


def replace_role_permissions(
    session: Session, *, code: str, permissions: set[str], expected_version: int | None,
    name: str | None = None, actor: str = "admin",
) -> AppRole:
    """Replace (never merge) a role's permissions, guarded by the version the caller saw.

    `create_role` merges for historical callers; editing a role must be able to *remove* a
    permission, which merging cannot express (P0007 rules §2.1).
    """
    from factoryflow.errors import ConflictError, NotFoundError

    # `FOR UPDATE` turns the version check into part of the transaction: a concurrent editor
    # blocks here and then sees the committed version (P0007 review §4).
    role = session.scalar(
        select(AppRole).where(AppRole.code == code).with_for_update())
    if role is None:
        raise NotFoundError(f"unknown role {code!r}")
    if expected_version is not None and int(expected_version) != role.version:
        raise ConflictError(f"role {code!r} has changed since version {expected_version}",
                            details={"current_version": role.version})
    if name is not None:
        role.name = name.strip() or role.name
    for row in session.scalars(select(AppRolePermission).where(
            AppRolePermission.role_id == role.id)).all():
        session.delete(row)
    session.flush()
    for permission in sorted(permissions):
        session.add(AppRolePermission(role_id=role.id, permission=permission))
    role.version += 1
    session.flush()
    return role


def set_role_active(session: Session, *, code: str, active: bool,
                    expected_version: int | None, actor: str = "admin") -> AppRole:
    from factoryflow.errors import ConflictError, NotFoundError

    role = session.scalar(
        select(AppRole).where(AppRole.code == code).with_for_update())
    if role is None:
        raise NotFoundError(f"unknown role {code!r}")
    if expected_version is not None and int(expected_version) != role.version:
        raise ConflictError(f"role {code!r} has changed since version {expected_version}",
                            details={"current_version": role.version})
    if role.active is not active:
        role.active = active
        role.version += 1
        session.flush()
    return role


def principal_permissions(session: Session, principal: AppPrincipal) -> frozenset[str]:
    """Every permission the principal really holds right now.

    A disabled role stops granting immediately: the next request reads the current tables, so a
    revoked or disabled role cannot be used through an old session or a replay (P0007 rules §2.1).
    """
    rows = session.execute(
        select(AppRolePermission.permission)
        .join(AppPrincipalRole, AppPrincipalRole.role_id == AppRolePermission.role_id)
        .join(AppRole, AppRole.id == AppRolePermission.role_id)
        .where(AppPrincipalRole.principal_id == principal.id, AppRole.active.is_(True))
    ).all()
    return frozenset(row[0] for row in rows)


def principal_scopes(session: Session, principal: AppPrincipal) -> tuple[set[int], set[int]]:
    warehouses = {
        row[0]
        for row in session.execute(
            select(AppWarehouseScope.warehouse_id).where(
                AppWarehouseScope.principal_id == principal.id
            )
        ).all()
    }
    owners = {
        row[0]
        for row in session.execute(
            select(AppOwnerScope.owner_id).where(AppOwnerScope.principal_id == principal.id)
        ).all()
    }
    return warehouses, owners


# ------------------------------------------------------------------------ sessions
def login(session: Session, *, code: str, password: str) -> dict[str, Any]:
    # The failure counter and the lockout are a read-modify-write on one row: without the
    # row lock, concurrent wrong passwords lose updates and the lock never engages.
    principal = session.scalar(
        select(AppPrincipal).where(AppPrincipal.code == code).with_for_update()
    )
    now = _now()
    if principal is None:
        raise Unauthenticated("invalid credentials")
    if principal.locked_until is not None and principal.locked_until > now:
        raise Unauthenticated("invalid credentials")
    if principal.status != "active":
        raise Unauthenticated("invalid credentials")
    if not verify_password(password, principal.password_hash):
        principal.failed_logins = (principal.failed_logins or 0) + 1
        locked = principal.failed_logins >= MAX_FAILED_LOGINS
        if locked:
            principal.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            principal.failed_logins = 0
        session.flush()
        # The lock is a security event of its own: record it where the counter is
        # persisted, so it survives the 401 that follows.
        _audit("auth.account_locked" if locked else "auth.login_failed",
               actor=principal.code, entity="app_principal", entity_id=principal.code,
               reason_code="ACCOUNT_LOCKED" if locked else "LOGIN_FAILED",
               metadata={"locked_minutes": LOCK_MINUTES if locked else 0})
        raise Unauthenticated("invalid credentials")
    principal.failed_logins = 0
    principal.locked_until = None
    token = secrets.token_urlsafe(32)
    record = UserSession(
        session_id=str(uuid.uuid4()),
        principal_id=principal.id,
        token_sha256=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=now + timedelta(hours=SESSION_HOURS),
        delegated_by=principal.delegator_code,
    )
    session.add(record)
    session.flush()
    return {
        "access_token": token,
        "token_type": "bearer",
        "session_id": record.session_id,
        "expires_at": record.expires_at.isoformat(),
        "principal": principal.code,
        "principal_type": principal.kind,
    }


def logout(session: Session, *, session_id: str) -> bool:
    record = session.scalar(select(UserSession).where(UserSession.session_id == session_id))
    if record is None or record.revoked_at is not None:
        return False
    record.revoked_at = _now()
    session.flush()
    return True


def revoke_sessions(session: Session, *, code: str) -> int:
    principal = _principal(session, code)
    return _revoke_all(session, principal)


def _revoke_all(session: Session, principal: AppPrincipal) -> int:
    count = 0
    for record in session.scalars(
        select(UserSession).where(
            UserSession.principal_id == principal.id, UserSession.revoked_at.is_(None)
        )
    ).all():
        record.revoked_at = _now()
        count += 1
    session.flush()
    return count


def _end_access(session, principal):
    """Serialize with login and never resurrect delegations after reactivation."""
    count = _revoke_all(session, principal)
    for row in session.scalars(select(AppDelegation).where(
        AppDelegation.status == "active",
        (AppDelegation.delegator_code == principal.code) |
        (AppDelegation.agent_code == principal.code)
    ).order_by(AppDelegation.agent_code).with_for_update()).all():
        row.status = "revoked"
        row.revoked_at = _now()
        if row.agent_code != principal.code:
            count += _revoke_all(session, _principal(session, row.agent_code, lock=True))
    session.flush()
    return count


def _principal(session: Session, code: str, *, lock=False) -> AppPrincipal:
    stmt = select(AppPrincipal).where(AppPrincipal.code == code)
    if lock:
        from factoryflow.services.locks import acquire_admin_lock

        acquire_admin_lock(session)
        session.flush()
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    principal = session.scalar(stmt)
    if principal is None:
        raise AuthError(f"unknown principal {code!r}")
    return principal


# ---------------------------------------------------------------- credential verifier
def effective_grants(session, principal):
    """Use the same active roles and delegation bounds for verification and inspection."""
    if principal.status != "active":
        raise Unauthenticated("inactive account")
    permissions = principal_permissions(session, principal)
    warehouses, owners = principal_scopes(session, principal)
    delegation: Delegation | None = None
    active = active_delegation(session, agent_code=principal.code) \
        if principal.kind == "agent" else None
    if principal.kind == "agent" and active is None:
        raise Unauthenticated("no active delegation for this agent")
    if principal.delegator_code or active is not None:
        delegator_code = active.delegator_code if active else principal.delegator_code
        delegator = session.scalar(
            select(AppPrincipal).where(AppPrincipal.code == delegator_code)
        )
        if delegator is None or delegator.status != "active":
            raise Unauthenticated("delegation is no longer valid")
        permissions = permissions & principal_permissions(session, delegator)
        d_wh, d_owners = principal_scopes(session, delegator)
        warehouses = warehouses & d_wh
        owners = owners & d_owners
        delegation = Delegation(
            agent_id=principal.code, delegator_id=delegator.code,
            delegation_id=active.id if active is not None else None,
        )
    return permissions, warehouses, owners, delegation


class DatabaseCredentialVerifier:
    """Bearer token → verified context, from the database and nothing else.

    A revoked session, a disabled principal and an expired token are refused the same
    way (401, one generic message). Effective authority for a delegated principal is
    the **intersection** with the person it acts for, so delegation never widens.
    """

    def __init__(self, session_factory):
        self._session_factory = session_factory

    def verify(self, credential: str | None) -> AuthorizationContext:
        if not credential:
            raise Unauthenticated("missing credential")
        digest = hashlib.sha256(credential.encode()).hexdigest()
        now = _now()
        with self._session_factory() as session:
            record = session.scalar(
                select(UserSession).where(UserSession.token_sha256 == digest)
            )
            if record is None or record.revoked_at is not None:
                raise Unauthenticated("invalid session")
            if record.expires_at <= now:
                raise Unauthenticated("session expired")
            principal = session.get(AppPrincipal, record.principal_id)
            if principal is None or principal.status != "active":
                raise Unauthenticated("invalid session")
            permissions, warehouses, owners, delegation = effective_grants(session, principal)
            record.last_seen_at = now
            session.commit()
            session_id, principal_code = record.session_id, principal.code
            kind, display = principal.kind, principal.display_name
        return build_authorization_context(
            principal=TrustedPrincipal(
                principal_id=principal_code,
                principal_type=PrincipalType(kind),
                display_name=display,
                issuer="factoryflow-identity",
                authenticated_at=now,
            ),
            permissions=frozenset(permissions),
            warehouse_ids=frozenset(warehouses),
            owner_ids=frozenset(owners),
            session_id=session_id,
            delegation=delegation,
            # `*.global` is the documented global grant (see DataScope.unrestricted_for).
            # Without it an empty scope stays a refusal - the fail-closed rule is unchanged.
            global_scope="*.global" in permissions,
        )


# ------------------------------------------------------- sessions / delegation
def list_sessions(session: Session, *, code: str | None = None) -> list[dict[str, Any]]:
    stmt = select(UserSession).order_by(UserSession.id.desc())
    if code is not None:
        principal = _principal(session, code)
        stmt = stmt.where(UserSession.principal_id == principal.id)
    return [
        {
            "session_id": row.session_id,
            "principal_id": row.principal_id,
            "issued_at": row.issued_at.isoformat(),
            "expires_at": row.expires_at.isoformat(),
            "revoked_at": None if row.revoked_at is None else row.revoked_at.isoformat(),
            "delegated_by": row.delegated_by,
        }
        for row in session.scalars(stmt).all()
    ]


def revoke_session(session: Session, *, session_id: str, actor: str = "admin") -> bool:
    revoked = logout(session, session_id=session_id)
    if revoked:
        _success(session, "identity.session_revoked", actor=actor, entity="user_session",
               entity_id=session_id)
    return revoked


def create_delegation(
    session: Session,
    *,
    agent_code: str,
    delegator_code: str,
    purpose: str = "",
    valid_until: datetime | None = None,
    actor: str = "admin",
) -> AppDelegation:
    delegator = _principal(session, delegator_code, lock=True)
    agent = _principal(session, agent_code, lock=True)
    if agent.delegator_code != delegator.code:
        raise ValidationError("委托人与代理归属不一致")
    if agent.kind != "agent":
        raise ValidationError("only an agent principal may be delegated to")
    if delegator.kind != "user":
        raise ValidationError("the delegator must be a user principal")
    if delegator.status != "active" or agent.status != "active":
        raise ValidationError("both principals must be active")
    existing = session.scalar(
        select(AppDelegation).where(
            AppDelegation.agent_code == agent_code,
            AppDelegation.delegator_code == delegator_code,
            AppDelegation.status == "active",
        )
    )
    if existing is not None:
        return existing
    row = AppDelegation(agent_code=agent_code, delegator_code=delegator_code,
                        purpose=purpose, status="active", valid_until=valid_until)
    session.add(row)
    session.flush()
    _success(session, "identity.delegation_created", actor=actor, entity="app_delegation",
           entity_id=f"{agent_code}->{delegator_code}",
           metadata={"purpose": purpose})
    return row


def revoke_delegation(session: Session, *, agent_code: str,
                      delegator_code: str, actor: str = "admin") -> int:
    from factoryflow.services.locks import acquire_admin_lock

    acquire_admin_lock(session)
    rows = session.scalars(
        select(AppDelegation).where(
            AppDelegation.agent_code == agent_code,
            AppDelegation.delegator_code == delegator_code,
            AppDelegation.status == "active",
        )
    ).all()
    for row in rows:
        row.status = "revoked"
        row.revoked_at = _now()
    session.flush()
    if rows:
        _revoke_all(session, _principal(session, agent_code, lock=True))
        _success(session, "identity.delegation_revoked", actor=actor, entity="app_delegation",
               entity_id=f"{agent_code}->{delegator_code}")
    return len(rows)


def list_delegations(session: Session, *, agent_code: str | None = None) -> list[dict]:
    stmt = select(AppDelegation).order_by(AppDelegation.id.desc())
    if agent_code:
        stmt = stmt.where(AppDelegation.agent_code == agent_code)
    return [
        {
            "agent_code": row.agent_code,
            "delegator_code": row.delegator_code,
            "purpose": row.purpose,
            "status": row.status,
            "valid_until": None if row.valid_until is None else row.valid_until.isoformat(),
            "revoked_at": None if row.revoked_at is None else row.revoked_at.isoformat(),
        }
        for row in session.scalars(stmt).all()
    ]


def active_delegation(
    session: Session, *, agent_code: str
) -> AppDelegation | None:
    """The delegation that makes this agent usable right now (or None)."""
    now = _now()
    rows = session.scalars(
        select(AppDelegation).where(
            AppDelegation.agent_code == agent_code,
            AppDelegation.status == "active",
        )
    ).all()
    for row in rows:
        if row.valid_until is not None and row.valid_until <= now:
            row.status = "expired"
            session.flush()
            continue
        if row.valid_from is not None and row.valid_from > now:
            continue
        return row
    return None


def change_password(
    session: Session, *, code: str, current_password: str, new_password: str
) -> AppPrincipal:
    """Self-service password change; the current password must be proven first."""
    principal = _principal(session, code, lock=True)
    if principal.kind != "user":
        raise ValidationError("only user principals change their own password")
    if not verify_password(current_password, principal.password_hash):
        _audit("identity.password_change_refused", actor=code, entity="app_principal",
               entity_id=code, reason_code="BAD_CURRENT_PASSWORD")
        raise Unauthenticated("invalid credentials")
    if new_password == current_password:
        raise ValidationError("the new password must differ from the current one")
    principal.password_hash = hash_password(new_password)
    # Every existing session of this principal dies with the password change.
    revoked = _end_access(session, principal)
    session.flush()
    _success(session, "identity.password_changed", actor=code, entity="app_principal",
           entity_id=code, reason_code="SELF_SERVICE",
           metadata={"sessions_revoked": revoked})
    return principal


def bootstrap_admin(
    session: Session, *, code: str, password: str
) -> AppPrincipal:
    """Controlled first administrator (P0005.1 §3).

    Deliberately refuses to run twice: the initial administrator is created once, from an
    operator-provided credential, and never from a built-in default password.
    """
    from factoryflow.identity.permissions import TEMPLATE_BY_CODE
    from factoryflow.services.locks import acquire_admin_lock

    acquire_admin_lock(session)
    spec = TEMPLATE_BY_CODE["platform-admin"]
    role = session.scalar(select(AppRole).where(AppRole.code == spec.code))
    if role and (not role.active or set(role_permissions(session, role)) != set(spec.permissions)):
        raise AuthError("bootstrap refused: review the existing platform role")
    already = session.scalar(
        select(AppPrincipalRole.id)
        .join(AppRole, AppRole.id == AppPrincipalRole.role_id)
        .join(AppRolePermission, AppRolePermission.role_id == AppRole.id)
        .where(AppRolePermission.permission == "admin.identity")
    )
    if already is not None:
        raise AuthError("bootstrap refused: an administrator already exists")
    principal = create_principal(session, code=code, kind="user", password=password,
                                 actor="bootstrap")
    role = create_role(session, code=spec.code, name=spec.name, permissions=set(spec.permissions))
    grant_role(session, code=code, role_code=role.code, actor="bootstrap")
    session.flush()
    _success(session, "identity.bootstrap_admin", actor="bootstrap", entity="app_principal",
           entity_id=code)
    return principal
